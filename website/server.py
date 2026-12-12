"""CarbonStack website server. Needs Python 3.10 or newer and nothing else.

    python server.py            opens the site on http://localhost:8000

It serves the HTML pages in public/, saves calculator entries to
data/entries.json, and protects the admin page with the password in .env.
Hosts that run WSGI apps (PythonAnywhere, gunicorn) can load `application`.
"""
import hashlib
import hmac
import json
import math
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from email.utils import formatdate
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / 'public'
DATA = Path(os.environ.get('DATA_DIR') or ROOT / 'data') / 'entries.json'
ENV = ROOT / '.env'
PAGES = {'/': 'index.html', '/about': 'about.html', '/calculator': 'calculator.html', '/admin': 'admin.html'}
MOVED = {'/project': '/about', '/services': '/about', '/contact': '/about',
         '/index.html': '/', '/about.html': '/about', '/calculator.html': '/calculator', '/admin.html': '/admin'}
MAX_BODY = 20_000
MAX_ENTRIES = 50_000
MAX_NEW_PER_HOUR = 1_000
SESSION = 12 * 3600
LOCK = threading.Lock()
LOGIN_LOCK = threading.Lock()
NEW_TIMES = []

mimetypes.add_type('text/javascript', '.js')
mimetypes.add_type('image/webp', '.webp')


# ---------- admin password ----------

def admin_password():
    """The password from the environment or .env. Made up once if there is none."""
    if os.environ.get('ADMIN_PASSWORD'):
        return os.environ['ADMIN_PASSWORD']
    if ENV.exists():
        for line in ENV.read_text(encoding='utf-8').splitlines():
            key, _, value = line.partition('=')
            if key.strip() == 'ADMIN_PASSWORD' and value.strip():
                return value.strip()
    value = secrets.token_urlsafe(12)
    with ENV.open('a', encoding='utf-8') as f:
        f.write(f'ADMIN_PASSWORD={value}\n')
    print(f'A new admin password was written to {ENV}')
    return value


PASSWORD = admin_password()
SIGN_KEY = hashlib.sha256(b'carbonstack-session:' + PASSWORD.encode()).digest()


def sign(expires):
    return f'{expires}.' + hmac.new(SIGN_KEY, str(expires).encode(), hashlib.sha256).hexdigest()


def is_admin(env):
    found = re.search(r'(?:^|;\s*)cs_admin=(\d{1,12})\.([0-9a-f]{64})', env.get('HTTP_COOKIE', ''))
    return bool(found and int(found[1]) > time.time() and hmac.compare_digest(sign(int(found[1])), f'{found[1]}.{found[2]}'))


# ---------- the JSON file ----------

def read_entries():
    if not DATA.exists():
        return []
    return json.loads(DATA.read_text(encoding='utf-8'))


def write_entries(entries):
    """Write to a side file first, so a crash can never leave half a file."""
    DATA.parent.mkdir(parents=True, exist_ok=True)
    side = DATA.with_suffix('.tmp')
    side.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(side, DATA)


class Bad(Exception):
    pass


def plain(value):
    """Accept only short text, sane numbers, true/false and empty."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value) and 0 <= value <= 1e7:
        return value
    if isinstance(value, str) and len(value) <= 40:
        return value
    raise Bad('That answer is not valid.')


def fields(data, limit=60):
    if not isinstance(data, dict) or len(data) > limit:
        raise Bad('The answers are not valid.')
    out = {}
    for key, value in data.items():
        if not re.fullmatch(r'[a-z0-9]{1,20}', key):
            raise Bad('The answers are not valid.')
        if key == 'flights':
            if not isinstance(value, list) or len(value) > 50:
                raise Bad('The flights are not valid.')
            out[key] = [{k: plain(v) for k, v in fields(f, 12).items() if k != 'flights'} for f in value]
        else:
            out[key] = plain(value)
    return out


def save_entry(body):
    if not isinstance(body, dict):
        raise Bad('The entry is not valid.')
    name = re.sub(r'[\x00-\x1f\x7f]+', ' ', str(body.get('name') or '')).strip()
    if not 1 <= len(name) <= 60:
        raise Bad('Please give a name of up to 60 letters.')
    kg = fields(body.get('kg_per_year') or {}, 5)
    if set(kg) - {'total', 'travel', 'home', 'food', 'shopping'} or not all(isinstance(v, (int, float)) for v in kg.values()):
        raise Bad('The totals are not valid.')
    done = body.get('sections_done')
    if done not in (0, 1, 2, 3, 4):
        raise Bad('The entry is not valid.')
    answers = fields(body.get('answers') or {})
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    new = {'name': name, 'updated': now, 'sections_done': int(done), 'finished': done == 4, 'kg_per_year': kg, 'answers': answers}
    with LOCK:
        entries = read_entries()
        if body.get('id'):
            for entry in entries:
                if entry['id'] == body['id']:
                    entry.update(new)
                    write_entries(entries)
                    return entry['id']
            return None
        hour_ago = time.time() - 3600
        NEW_TIMES[:] = [t for t in NEW_TIMES if t > hour_ago]
        if len(entries) >= MAX_ENTRIES or len(NEW_TIMES) >= MAX_NEW_PER_HOUR:
            raise Bad('Too many new entries right now. Please try again later.')
        NEW_TIMES.append(time.time())
        entry = {'id': secrets.token_hex(16), 'created': now, **new}
        entries.append(entry)
        write_entries(entries)
        return entry['id']


# ---------- answering requests ----------

STATUS = {200: 'OK', 206: 'Partial Content', 301: 'Moved Permanently', 304: 'Not Modified', 400: 'Bad Request', 401: 'Unauthorized',
          403: 'Forbidden', 404: 'Not Found', 405: 'Method Not Allowed', 413: 'Payload Too Large', 416: 'Range Not Satisfiable', 500: 'Server Error'}
SAFE = [
    ('X-Content-Type-Options', 'nosniff'),
    ('Referrer-Policy', 'same-origin'),
    ('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                "font-src https://fonts.gstatic.com; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
]


def send_json(code, data, extra=()):
    body = json.dumps(data, ensure_ascii=False, indent=2).encode()
    return code, [('Content-Type', 'application/json; charset=utf-8'), ('Cache-Control', 'no-store'), *extra], [body]


def read_json(env):
    # browsers cannot send this type from another site without asking first
    if not env.get('CONTENT_TYPE', '').startswith('application/json'):
        raise Bad('Send JSON.')
    try:
        size = int(env.get('CONTENT_LENGTH') or 0)
    except ValueError:
        raise Bad('Send JSON.') from None
    if not 0 < size <= MAX_BODY:
        raise Bad('That is too large.')
    try:
        return json.loads(env['wsgi.input'].read(size))
    except (ValueError, RecursionError):
        raise Bad('Send JSON.') from None


def send_api(env, method, path):
    if path == '/api/entries' and method == 'POST':
        saved = save_entry(read_json(env))
        return send_json(200, {'id': saved}) if saved else send_json(404, {'error': 'No such entry.'})

    https = env.get('wsgi.url_scheme') == 'https' or env.get('HTTP_X_FORWARDED_PROTO') == 'https'
    cookie = 'cs_admin={}; Path=/; HttpOnly; SameSite=Strict; Max-Age={}' + ('; Secure' if https else '')
    if path == '/api/admin/login' and method == 'POST':
        body = read_json(env)
        given = str(body.get('password') or '') if isinstance(body, dict) else ''
        with LOGIN_LOCK:  # one guess at a time, each wrong one costs a second
            if not hmac.compare_digest(given.encode(), PASSWORD.encode()):
                time.sleep(1)
                return send_json(401, {'error': 'That password is not right.'})
        return send_json(200, {'ok': True}, [('Set-Cookie', cookie.format(sign(int(time.time()) + SESSION), SESSION))])
    if path == '/api/admin/logout' and method == 'POST':
        return send_json(200, {'ok': True}, [('Set-Cookie', cookie.format('', 0))])

    if path.startswith('/api/admin/'):
        if not is_admin(env):
            return send_json(401, {'error': 'Please sign in.'})
        if path == '/api/admin/entries' and method == 'GET':
            with LOCK:
                return send_json(200, read_entries())
        if path == '/api/admin/entries.json' and method == 'GET':
            with LOCK:
                return send_json(200, read_entries(), [('Content-Disposition', 'attachment; filename="carbonstack-entries.json"')])
        one = re.fullmatch(r'/api/admin/entries/([0-9a-f]{32})', path)
        if one and method == 'DELETE':
            with LOCK:
                entries = read_entries()
                left = [e for e in entries if e['id'] != one[1]]
                if len(left) == len(entries):
                    return send_json(404, {'error': 'No such entry.'})
                write_entries(left)
            return send_json(200, {'ok': True})
    return send_json(404, {'error': 'Not found.'})


def send_file(env, path):
    if path in MOVED:
        return 301, [('Location', MOVED[path])], [b'']
    if path in PAGES:
        file = PUBLIC / PAGES[path]
    else:
        file = (PUBLIC / path.lstrip('/')).resolve()
        if not file.is_relative_to(PUBLIC) or not file.is_file() or file.suffix == '.html':
            return 404, [('Content-Type', 'text/html; charset=utf-8')], [(PUBLIC / '404.html').read_bytes()]
    stat = file.stat()
    size = stat.st_size
    kind = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
    if kind.startswith('text/'):
        kind += '; charset=utf-8'
    etag = f'"{stat.st_mtime_ns:x}-{size:x}"'
    heavy = file.parts[len(PUBLIC.parts)] in ('media', 'images')
    headers = [('Content-Type', kind), ('ETag', etag), ('Last-Modified', formatdate(stat.st_mtime, usegmt=True)),
               ('Cache-Control', 'public, max-age=86400' if heavy else 'no-cache'), ('Accept-Ranges', 'bytes')]
    if path == '/admin':
        headers.append(('X-Robots-Tag', 'noindex, nofollow'))
    if env.get('HTTP_IF_NONE_MATCH') == etag:
        return 304, headers, [b'']

    # phones ask for videos in pieces
    start, end, code = 0, size - 1, 200
    part = re.fullmatch(r'bytes=(\d*)-(\d*)', env.get('HTTP_RANGE', ''))
    if part and (part[1] or part[2]):
        if part[1]:
            start, end = int(part[1]), min(int(part[2] or size - 1), size - 1)
        else:
            start = max(0, size - int(part[2]))
        if start > end:
            return 416, [('Content-Range', f'bytes */{size}')], [b'']
        code = 206
        headers.append(('Content-Range', f'bytes {start}-{end}/{size}'))
    headers.append(('Content-Length', str(end - start + 1)))

    def chunks():
        with file.open('rb') as f:
            f.seek(start)
            left = end - start + 1
            while left > 0 and (piece := f.read(min(65536, left))):
                left -= len(piece)
                yield piece
    return code, headers, chunks()


def application(env, start_response):
    method = env['REQUEST_METHOD']
    try:
        path = env.get('PATH_INFO', '/').encode('latin-1').decode('utf-8', 'replace')
        path = path.rstrip('/') or '/'
        tidy = path in PAGES and env.get('PATH_INFO', '/') not in (path, '')
        if '\0' in path:
            raise Bad('Not found.')
        if tidy:  # /about/ would break the page's relative links
            code, headers, body = 301, [('Location', path)], [b'']
        elif path.startswith('/api/'):
            code, headers, body = send_api(env, method, path)
        elif method in ('GET', 'HEAD'):
            code, headers, body = send_file(env, path)
        else:
            code, headers, body = send_json(405, {'error': 'Not allowed.'})
    except Bad as e:
        code, headers, body = send_json(400, {'error': str(e)})
    except Exception as e:  # never show the visitor what went wrong inside
        print('Error:', repr(e), file=sys.stderr)
        code, headers, body = send_json(500, {'error': 'Something went wrong.'})
    if isinstance(body, list) and code != 304:
        headers.append(('Content-Length', str(len(body[0]))))
    start_response(f'{code} {STATUS[code]}', headers + SAFE)
    if method == 'HEAD' or code == 304:
        if not isinstance(body, list):
            body.close()
        return []
    return body


if __name__ == '__main__':
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

    class Server(ThreadingMixIn, WSGIServer):
        daemon_threads = True

    class Quiet(WSGIRequestHandler):
        def log_message(self, *args):
            pass

    port = int(os.environ.get('PORT', 8000))
    host = os.environ.get('HOST', '127.0.0.1')
    with make_server(host, port, application, Server, Quiet) as server:
        print(f'CarbonStack is running at http://localhost:{port}')
        print(f'Admin page: http://localhost:{port}/admin (password in {ENV})')
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
