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
| `worker.js`, `wrangler.jsonc` | The same job as `server.py`, for free hosting on Cloudflare |
| `data/entries.json` | Saved calculator entries, created with the first one |
| `.env` | The admin password, created on the first run |

`data/entries.json` holds people's names and `.env` holds the password. Both are left out of git. Keep it that way.

## Admin

Open `/admin` and sign in with the `ADMIN_PASSWORD` from `.env`. To change it, edit `.env` and restart the server. Everyone is then signed out.

## Put it online for free (Cloudflare)

Online, `worker.js` does the job of `server.py`. Entries go into Cloudflare's free D1 database, and `/admin` still shows them and downloads them as JSON. If you change how one of the two files saves entries, change the other as well.

1. Make a free account at cloudflare.com.
2. Open **Workers & Pages**, create an application and import this GitHub repository.
3. Name the project `carbonstack`, set the root directory to `website`, leave the build command empty and keep `npx wrangler deploy` as the deploy command. Deploy. The database is created by itself.
4. In the project, open **Settings**, then **Variables and Secrets**. Add a secret named `ADMIN_PASSWORD` with at least 10 characters, and deploy.

Every push to the connected branch then updates the site. The password never goes into git.

## Put it on a Python host instead

Point the host at `application` in `server.py`, as a single process, over HTTPS. It must keep files between restarts. Settings, all optional: `PORT`, `HOST`, `DATA_DIR` (where `entries.json` lives) and `ADMIN_PASSWORD`, which is used instead of `.env`.
