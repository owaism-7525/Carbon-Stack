// The online version of server.py, for Cloudflare's free plan.
// Cloudflare serves public/ by itself. This file only answers /api/ requests:
// it saves calculator entries in a D1 database and guards the admin page.
// Set the admin password in Cloudflare as a secret named ADMIN_PASSWORD.

const SESSION = 12 * 3600
const MAX_BODY = 20_000
const MAX_NEW_PER_HOUR = 1000
const MAX_WRONG = 10 // wrong passwords from one place in 15 minutes

class Bad extends Error {}

const send = (status, data, extra = {}) => new Response(JSON.stringify(data, null, 2), {
  status,
  headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', ...extra },
})

async function readJson(request) {
  // browsers cannot send this type from another site without asking first
  if (!request.headers.get('Content-Type')?.startsWith('application/json')) throw new Bad('Send JSON.')
  if (Number(request.headers.get('Content-Length')) > MAX_BODY) throw new Bad('That is too large.')
  const text = await request.text()
  if (text.length > MAX_BODY) throw new Bad('That is too large.')
  try { return JSON.parse(text) } catch { throw new Bad('Send JSON.') }
}

/* ---------- database ---------- */
let ready
const setUp = (db) => (ready ??= db.batch([
  db.prepare('CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, created INTEGER NOT NULL, entry TEXT NOT NULL)'),
  db.prepare('CREATE INDEX IF NOT EXISTS entries_created ON entries (created)'),
  db.prepare('CREATE TABLE IF NOT EXISTS wrong_passwords (who TEXT NOT NULL, at INTEGER NOT NULL)'),
]).catch((e) => { ready = null; throw e }))

const allEntries = async (db) => (await db.prepare('SELECT entry FROM entries ORDER BY created').all()).results.map((r) => JSON.parse(r.entry))

/* ---------- checking what people send ---------- */
const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)

function plain(v) {
  if (v === null || typeof v === 'boolean') return v
  if (typeof v === 'number' && v >= 0 && v <= 1e7) return v
  if (typeof v === 'string' && v.length <= 40) return v
  throw new Bad('That answer is not valid.')
}

function fields(data, limit = 60) {
  if (!isObject(data) || Object.keys(data).length > limit) throw new Bad('The answers are not valid.')
  const out = {}
  for (const [key, value] of Object.entries(data)) {
    if (!/^[a-z0-9]{1,20}$/.test(key)) throw new Bad('The answers are not valid.')
    if (key === 'flights') {
      if (!Array.isArray(value) || value.length > 50) throw new Bad('The flights are not valid.')
      out[key] = value.map((f) => {
        if (isObject(f) && 'flights' in f) throw new Bad('The flights are not valid.')
        return fields(f, 12)
      })
    } else out[key] = plain(value)
  }
  return out
}

async function saveEntry(db, body) {
  if (!isObject(body)) throw new Bad('The entry is not valid.')
  // eslint-disable-next-line no-control-regex
  const name = String(body.name || '').replace(/[\x00-\x1f\x7f]+/g, ' ').trim()
  if (!name || name.length > 60) throw new Bad('Please give a name of up to 60 letters.')
  const kg = fields(body.kg_per_year || {}, 5)
  if (Object.entries(kg).some(([k, v]) => !['total', 'travel', 'home', 'food', 'shopping'].includes(k) || typeof v !== 'number')) throw new Bad('The totals are not valid.')
  const done = body.sections_done
  if (![0, 1, 2, 3, 4].includes(done)) throw new Bad('The entry is not valid.')
  const answers = fields(body.answers || {})
  const at = Date.now()
  const now = new Date(at).toISOString()
  const fresh = { name, updated: now, sections_done: done, finished: done === 4, kg_per_year: kg, answers }

  if (body.id) {
    if (typeof body.id !== 'string') throw new Bad('The entry is not valid.')
    const row = await db.prepare('SELECT entry FROM entries WHERE id = ?').bind(body.id).first()
    if (!row) return null
    await db.prepare('UPDATE entries SET entry = ? WHERE id = ?').bind(JSON.stringify({ ...JSON.parse(row.entry), ...fresh }), body.id).run()
    return body.id
  }
  const id = crypto.randomUUID().replaceAll('-', '')
  const entry = JSON.stringify({ id, created: now, ...fresh })
  const { meta } = await db.prepare('INSERT INTO entries (id, created, entry) SELECT ?1, ?2, ?3 WHERE (SELECT COUNT(*) FROM entries WHERE created > ?4) < ?5')
    .bind(id, at, entry, at - 3600_000, MAX_NEW_PER_HOUR).run()
  if (!meta.changes) throw new Bad('Too many new entries right now. Please try again later.')
  return id
}

/* ---------- admin sign in ---------- */
async function hmac(password, text) {
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(`carbonstack-session:${password}`), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign'])
  const bytes = new Uint8Array(await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(text)))
  return [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('')
}

// takes the same time wherever the two differ
function same(a, b) {
  let diff = a.length ^ b.length
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i)
  return diff === 0
}

async function isAdmin(request, password) {
  const found = /(?:^|;\s*)cs_admin=(\d{1,12})\.([0-9a-f]{64})/.exec(request.headers.get('Cookie') || '')
  return !!found && Number(found[1]) > Date.now() / 1000 && same(await hmac(password, found[1]), found[2])
}

async function login(request, db, password, cookie) {
  const body = await readJson(request)
  const given = isObject(body) ? String(body.password || '') : ''
  // the address is stored scrambled, and only after a wrong password
  const who = await hmac(password, `from:${request.headers.get('CF-Connecting-IP') || ''}`)
  const since = Date.now() - 15 * 60_000
  await db.prepare('DELETE FROM wrong_passwords WHERE at < ?').bind(since).run()
  const tries = await db.prepare('SELECT COUNT(*) AS n FROM wrong_passwords WHERE who = ?').bind(who).first('n')
  if (tries >= MAX_WRONG) return send(429, { error: 'Too many wrong passwords. Please wait 15 minutes.' })
  if (!same(await hmac(password, `given:${given}`), await hmac(password, `given:${password}`))) {
    await db.prepare('INSERT INTO wrong_passwords (who, at) VALUES (?, ?)').bind(who, Date.now()).run()
    return send(401, { error: 'That password is not right.' })
  }
  const until = Math.floor(Date.now() / 1000) + SESSION
  return send(200, { ok: true }, { 'Set-Cookie': cookie(`${until}.${await hmac(password, String(until))}`, SESSION) })
}

async function answer(request, env) {
  const url = new URL(request.url)
  const path = url.pathname
  const method = request.method
  const db = env.DB
  if (!path.startsWith('/api/')) return env.ASSETS.fetch(request)

  if (path === '/api/entries' && method === 'POST') {
    const body = await readJson(request)
    await setUp(db)
    const id = await saveEntry(db, body)
    return id ? send(200, { id }) : send(404, { error: 'No such entry.' })
  }

  if (path.startsWith('/api/admin/')) {
    const password = env.ADMIN_PASSWORD || ''
    if (password.length < 10) return send(503, { error: 'Set ADMIN_PASSWORD in Cloudflare first, with at least 10 characters.' })
    const cookie = (value, age) => `cs_admin=${value}; Path=/; HttpOnly; SameSite=Strict; Max-Age=${age}${url.protocol === 'https:' ? '; Secure' : ''}`
    if (path === '/api/admin/login' && method === 'POST') { await setUp(db); return login(request, db, password, cookie) }
    if (path === '/api/admin/logout' && method === 'POST') return send(200, { ok: true }, { 'Set-Cookie': cookie('', 0) })
    if (!await isAdmin(request, password)) return send(401, { error: 'Please sign in.' })
    await setUp(db)
    if (path === '/api/admin/entries' && method === 'GET') return send(200, await allEntries(db))
    if (path === '/api/admin/entries.json' && method === 'GET') return send(200, await allEntries(db), { 'Content-Disposition': 'attachment; filename="carbonstack-entries.json"' })
    const one = /^\/api\/admin\/entries\/([0-9a-f]{32})$/.exec(path)
    if (one && method === 'DELETE') {
      const { meta } = await db.prepare('DELETE FROM entries WHERE id = ?').bind(one[1]).run()
      return meta.changes ? send(200, { ok: true }) : send(404, { error: 'No such entry.' })
    }
  }
  return send(404, { error: 'Not found.' })
}

export default {
  async fetch(request, env) {
    try {
      return await answer(request, env)
    } catch (e) {
      if (e instanceof Bad) return send(400, { error: e.message })
      console.error(e) // never show the visitor what went wrong inside
      return send(500, { error: 'Something went wrong.' })
    }
  },
}
