# CarbonStack website

Plain HTML pages, one stylesheet, and a small Python server. There is nothing to install or build.

## Run it

You need Python 3.10 or newer.

    python server.py

Then open http://localhost:8000.

You can also double-click `public/index.html` to look at the pages. Saving entries and the admin page only work through the server.

## Where things are

| Path | What it is |
|---|---|
| `public/index.html`, `about.html`, `calculator.html` | The pages |
| `public/admin.html` | The admin page, at `/admin`. No page links to it |
| `public/css/` | Styles |
| `public/js/` | Small browser scripts for motion, the calculator and the admin page |
| `server.py` | Serves the pages, saves calculator entries, guards the admin page |
| `data/entries.json` | Saved calculator entries, created with the first one |
| `.env` | The admin password, created on the first run |

`data/entries.json` holds people's names and `.env` holds the password. Both are left out of git. Keep it that way.

## Admin

Open `/admin` and sign in with the `ADMIN_PASSWORD` from `.env`. To change it, edit `.env` and restart the server. Everyone is then signed out.

## Put it online

Use a host that runs Python and keeps files between restarts, such as PythonAnywhere or a small server. Point it at `application` in `server.py`, as a single process. Hosts that only serve static files cannot save entries. Serve the site over HTTPS.

Set the admin password on the host as an environment variable named `ADMIN_PASSWORD`. It is used instead of `.env`, so the password never goes into git.

Settings, all optional: `PORT`, `HOST`, `DATA_DIR` (where `entries.json` lives) and `ADMIN_PASSWORD`.
