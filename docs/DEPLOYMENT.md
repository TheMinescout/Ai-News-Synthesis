# Deployment

Two independent pieces:

```
GitHub Pages  ──▶  docs/ (static HTML, CSS, JS)  ──▶  FastAPI backend  ──▶  extraction + synthesis
```

The frontend is a plain static site with no build step and no dependencies. The
backend is Python. They are deployed separately, and either can be updated without
redeploying the other.

| Piece | Lives in | Hosted on | Runtime |
|---|---|---|---|
| Frontend | `docs/` | GitHub Pages | Browser only |
| Backend | `app/` | Any Python host (here: work-1, work-2) | Python 3.11+ |

Nothing in `app/` serves the site in production, and nothing in `docs/` executes
Python.

---

## Why `docs/`

GitHub Pages can publish straight from a folder on a branch, so `docs/` needs no CI
job, no build artifact and no secrets:

**Settings → Pages → Build and deployment → Source: Deploy from a branch →
Branch: `main` → Folder: `/docs` → Save**

The site appears at `https://<owner>.github.io/<repo>/`, for this repository:

```
https://theminescout.github.io/Ai-News-Synthesis/
```

`docs/.nojekyll` is included. Without it, Jekyll processing can drop files whose
names begin with an underscore and adds build time for nothing.

If you prefer a workflow instead of branch publishing, an Actions job that uploads
`docs/` with `actions/deploy-pages` works too; the frontend has no build step to
run, so the job is only an upload.

### Works under a project subpath

Every asset reference in `docs/index.html` is relative (`./styles.css`, `./app.js`),
never root-absolute (`/styles.css`). A root-absolute path would resolve to
`github.io/styles.css` and 404. This is also why the frontend must not use
`history.pushState` routing without a `404.html` shim; it is a single page, so it
does not need to.

---

## Configuring the backend URL

`docs/config.js` is the single place a backend URL is written down.

```js
window.APP_CONFIG = {
  remoteDefault: 'work-1',
  environments: {
    'work-1': { label: 'work-1 (port 12000)', apiBase: 'https://work-1-….all-hands.dev' },
    'work-2': { label: 'work-2 (port 12001)', apiBase: 'https://work-2-….all-hands.dev' },
    local:    { label: 'Local (localhost:12000)', apiBase: 'http://localhost:12000' },
    local2:   { label: 'Local (localhost:12001)', apiBase: 'http://localhost:12001' },
  },
  timeouts: { health: 8000, analyze: 120000 },
};
```

Adding a host means adding one entry. No other file changes.

### How the site chooses an environment

First match wins:

| Order | Source | Example |
|---|---|---|
| 1 | `?api=` query parameter | `…/Ai-News-Synthesis/?api=https://api.example.org` |
| 2 | `?env=` query parameter | `…/Ai-News-Synthesis/?env=work-2` |
| 3 | `localStorage` (last pick in the header) | — |
| 4 | `remoteDefault`, when served from a static host | GitHub Pages → `work-1` |
| 5 | Same origin | Backend serving the page itself |

Because a visitor on `github.io` has no API at their own origin, step 4 is what
makes the deployed site work out of the box. Locally, step 5 means `./run.sh` needs
no configuration at all.

The header has a dropdown listing every environment, so a visitor can compare
work-1 against work-2 without editing anything. The choice persists; `?env=` beats
it for a single visit, and `?api=` overrides both.

Nothing secret goes in `config.js` — it is a public file in a public repository.
These are public API hostnames, not credentials.

---

## Backend deployment

The backend needs an HTTPS origin. Two identical instances are expected, one per
port, sharing one SQLite file:

```bash
pip install -r requirements.txt

./run.sh 12000 work-1
./run.sh 12001 work-2
```

Point `environments` in `docs/config.js` at whatever hostnames those end up on.

### Search provider

Search is served by the backend, not the static site. A deployed backend needs a
usable provider or the frontend will honestly report search as unavailable:

- **Default** — the keyless news index. Nothing to configure, no key to leak.
- **Wider web** — `export TAVILY_API_KEY=...`, or `SYNTHESIS_SEARCH_PROVIDER=tavily`
  to require it.
- **Off** — `export SYNTHESIS_SEARCH_PROVIDER=none`. The UI disables the search field
  and keeps the URL workflow working.

Each instance answers the same configuration independently, which is useful for
comparing providers side by side through the environment picker:

```bash
curl -s https://api.example.com/api/search/sources | python3 -m json.tool | head -20
```

### CORS

The browser treats GitHub Pages and the backend as different origins, so the
backend must opt in. `app/main.py` installs `CORSMiddleware` and permits
cross-origin `GET`, `POST` and `OPTIONS` for `/api/*`.

Default is `*`, which is safe here because the API uses no cookies and no
credentials, so there is no session for another site to hijack. To restrict it:

```bash
export SYNTHESIS_CORS_ORIGINS="https://theminescout.github.io,http://localhost:12000"
```

A `*` policy and a specific one behave identically for this app; narrow it if you
add authenticated endpoints later.

### HTTPS and mixed content

GitHub Pages is HTTPS only. A browser will silently block every request from an
HTTPS page to an `http://` backend, and `fetch` reports this as a generic network
error. The frontend detects that combination before making a call and explains it
in the banner instead of failing mysteriously.

Consequences:

- The production backend must be HTTPS. `http://localhost` is fine for local work
  because the local page is also HTTP.
- Do not add an HTTP-only backend to `environments` and expect it to work from the
  deployed site.

### Reverse proxy

If the backend sits behind nginx or similar, forward `Host` and pass through the
path unchanged; the frontend calls `/api/analyze` relative to the configured base
and has no knowledge of proxy prefixes. Serve the backend on a dedicated host rather
than a subpath of the Pages site — Pages cannot proxy to Python.

---

## Local development

No configuration required:

```bash
./run.sh 12000 work-1
open http://localhost:12000/
```

The backend mounts `docs/` at `/`, so you are editing the exact files GitHub Pages
will serve. There is no second copy of the frontend to keep in sync.

To preview the GitHub Pages arrangement — static files on a separate origin from the
backend — serve `docs/` with anything:

```bash
mkdir -p /tmp/gh/Ai-News-Synthesis && cp -r docs/. /tmp/gh/Ai-News-Synthesis/
cd /tmp/gh && python3 -m http.server 8099
open "http://localhost:8099/Ai-News-Synthesis/?env=local"
```

That exercises the subpath, the cross-origin request and CORS at the same time.

---

## Verifying a deployment

```bash
# Frontend is published
curl -sI https://theminescout.github.io/Ai-News-Synthesis/ | head -1        # 200

# Backend is alive
curl -s https://work-1-….all-hands.dev/api/health

# CORS allows the Pages origin
curl -s -i -X OPTIONS https://work-1-….all-hands.dev/api/analyze \
  -H "Origin: https://theminescout.github.io" \
  -H "Access-Control-Request-Method: POST" | grep -i access-control
```

Then load the Pages URL and confirm the header badge names an instance. If it says
"backend unavailable", the banner names the exact URL it tried and why it failed.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Assets 404, unstyled page | Root-absolute path, or Pages pointing at `/` instead of `/docs` | Check the Pages folder setting; keep asset paths relative |
| "Could not reach the backend… (CORS)" | Backend not sending `Access-Control-Allow-Origin` | Check `CORSMiddleware` is installed and the request is not blocked by a proxy |
| "This page is HTTPS but the backend is HTTP" | Mixed content | Use an HTTPS backend URL |
| Badge shows the wrong instance | A stored `?env=` or dropdown pick | `/Ai-News-Synthesis/?env=work-1`, or clear site data |
| Requests hit `github.io/api/…` and 404 | Environment resolution fell through to same origin | Set `remoteDefault` in `config.js` |
| Works locally, fails on Pages | Backend host not in `environments`, or added as HTTP | Add it with an `https://` base |
