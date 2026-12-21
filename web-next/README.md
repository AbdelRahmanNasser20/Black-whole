# web-next — Next.js admin, phase 1

Next.js (App Router, TypeScript) front for black-whole.com.
Phase 1 adds the CRM tabs under `/admin/*`. Every other path still goes to the Python site.

- One login: the site `ADMIN_PASSWORD` (+ TOTP once per device), the `bw_session` cookie from `automation/web/auth.py`.
- CRM calls go through `/api/crm/*` to the CRM API. The browser never talks to the CRM directly.

## What Next.js owns

| Path | What |
|---|---|
| `/admin/login` | Sign-in form. Posts to the Python `/api/auth/login`. |
| `/admin/today` | Today (CRM `TodayPage`) |
| `/admin/customers` | Customers (CRM `/respond`, `LeadsPage`) |
| `/admin/pipeline` | Pipeline |
| `/admin/ready` | Ready to Send (CRM `/sequencing`) |
| `/admin/sales` | Sales |
| `/admin/map` | Map (lot ↔ buyer map) |
| `/admin/crm-admin` | CRM Admin (poller / activity / log / queue tabs) |
| `/api/crm/*` | Proxy to `CRM_API_URL` + `/api/*` |

Everything else (`/`, `/admin` = the existing site admin, `/api/*`, `/deals`, `/platform`, static files) is a **fallback rewrite** to `PY_SITE_URL`, unchanged.
The rewrite waits up to 130 s (`experimental.proxyTimeout`; Next's default is 30 s).

## How a request is checked

1. `middleware.ts` gates `/admin` and `/admin/*` (not `/admin/login`).
   It asks Python `GET /api/auth/status` with only the `bw_session` cookie.
   The answer is cached for 30 s per cookie value.
   Python down = signed out (fail closed).
   If Python has no `ADMIN_PASSWORD`, Python says "authenticated", so the admin is open, the same as the Python admin, **but only when `CRM_INTERNAL_TOKEN` is not set**.
   With the token set, the site's sign-in must be ON (`auth_enabled: true` from `/api/auth/status`):
   - `/api/crm/*` answers 503 `site_auth_disabled` and never uses the token (any environment);
   - in production, `/admin/*` answers 503, and the server refuses to boot (`instrumentation.ts`).
   Post-login `next` is a strict allow-list (`safeNext`): `/admin...` only, no control/whitespace characters, no backslash.
2. `app/api/crm/[...path]/route.ts` → `server/proxy.ts`:
   - checks the session the same way (401 if not signed in, 503 if the token is set and site sign-in is off; the CRM is not called);
   - forwards method, query and body to `CRM_API_URL/api/<path>`;
   - sends `X-Internal-Token: $CRM_INTERNAL_TOKEN` when set (the CRM accepts it as an admin session, CRM PR `feat/internal-token-auth`);
   - never forwards the browser cookies; drops `Set-Cookie` from the CRM;
   - removes every `storage_note` key from JSON answers (defence in depth; it holds gate codes).
3. Redaction, send caps and send gating stay in the CRM (Python). With `CRM_CLOUD=1`, "Approve & Send" only queues; the laptop poller sends.

## Env vars

| Name | Where read | Default | Note |
|---|---|---|---|
| `PY_SITE_URL` | **build time** (rewrites) and run time (session check) | `http://127.0.0.1:8765` | Set it before `npm run build`. The rewrite target is baked into the build. |
| `CRM_API_URL` | run time | `http://127.0.0.1:8000` | CRM FastAPI base, no `/api`. |
| `CRM_INTERNAL_TOKEN` | run time | unset | Needed when the CRM API has auth on. Same value as the CRM's `CRM_INTERNAL_TOKEN`. Server-only; never `NEXT_PUBLIC_`. Requires site sign-in ON (see above). |
| `PY_PROXY_SECRET` | run time | unset | Sent to Python as `x-bw-proxy-secret` on every rewritten request. A browser-sent copy is always dropped. For the cut-over below. |
| `NEXT_PUBLIC_MAP_STYLE_URL`, `NEXT_PUBLIC_MAP_STYLE_DARK_URL` | build time | CRM defaults | Were `VITE_MAP_STYLE_*`. |
| `NEXT_PUBLIC_OSRM_URL` | build time | CRM default | Was `VITE_OSRM_URL`. |
| `NEXT_PUBLIC_POLLER_VNC_URL` | build time | CRM default | Was `VITE_POLLER_VNC_URL`. |

## Before a prod cut-over (DNS to Next)

Through Next, Python's direct peer is the Next server, not Cloudflare. Next forwards:

- `x-forwarded-host` = the public Host (Python receives `Host` = the `PY_SITE_URL` host);
- `x-forwarded-for` and `cf-connecting-ip` as they arrived;
- `x-bw-proxy-secret` = `PY_PROXY_SECRET`.

Warning: these headers can be forged by anyone who reaches Python directly. Python is **not** changed in this PR. Before the cut-over:

1. `automation/web/rate_limit.py::client_ip` must use `cf-connecting-ip` / `x-forwarded-for` from Next **only** when `x-bw-proxy-secret` equals a shared secret (constant-time compare). Otherwise every visitor shares the Next IP: one scrape-guard ban blocks everyone.
2. `automation/web/host_split.py` must read `x-forwarded-host` under the same secret check, or the platform host split sees the `PY_SITE_URL` host.
3. Set the same secret in both services. Keep Python reachable only through Next and Cloudflare if possible.

## Run locally

Three processes. Node 18.17+ (tested on Node 25).

Caution: the Python site and the CRM API read the real Supabase database from `.env`. Their background loops write to it and send alerts. Turn the loops off for local work, as below. The Python site's favorites and tracking loops have no switch.

1. Python site (in `listing_automation/`):

   ```sh
   AUCTION_SYNC_ENABLED=0 PLATFORM_ALERTS_ENABLED=0 CHANNEL_SYNC_SEC=0 \
     .venv/bin/python -m automation.web          # http://127.0.0.1:8765
   ```

2. CRM API (in the CRM repo, `facebook_scraper_Claude/`):

   ```sh
   LOT_MATCH_LOOP=0 venv/bin/uvicorn api.main:app --port 8000   # http://127.0.0.1:8000
   ```

   If the CRM has `ADMIN_PASSWORD` set, also set the same `CRM_INTERNAL_TOKEN` in the CRM shell and in step 3 (needs the CRM PR).

3. Next.js (in `listing_automation/web-next/`):

   ```sh
   npm install
   PY_SITE_URL=http://127.0.0.1:8765 CRM_API_URL=http://127.0.0.1:8000 npm run dev
   # open http://localhost:3000/admin/today
   ```

   Production build: `PY_SITE_URL=... npm run build && npm start`.

Sign-in: the Python cookie is `Secure`. Chrome and Firefox keep it on `http://localhost`; Safari does not. Use `localhost`, not `127.0.0.1`, in the browser.

## Checks

```sh
npm test            # vitest: login gate, proxy auth + prefix rewrite + token header, storage_note strip, path map
npm run typecheck   # tsc --noEmit
npm run build
```

## Layout

- `src/` — the CRM SPA source, copied from `facebook-scraper-crm` `origin/main` `web/src` (commit `7fb9bf0`). React Query, shadcn/Radix, maplibre kept.
  - `src/lib/router-shim.tsx` — `Link`, `NavLink`, `useNavigate`, `useSearchParams` on the App Router, so the ported files changed little. `src/lib/paths.ts` maps the old SPA paths (`/respond`, `/sequencing`, ...) to `/admin/*`.
  - `src/api/client.ts` — base URL `/api/crm`; a 401 goes to `/admin/login?next=...`.
- `app/` — App Router routes. Each tab page loads its CRM route component client-only (`ssr: false`).
- `server/` — session check, proxy, `storage_note` strip (unit-tested in `tests/`).

## Not ported (dropped on purpose)

Overview, Sandbox, Channels, Listings, the Claude agent chat + drawer, the CRM's own login page, the VA role (no role wall in this admin; the proxy is always admin).
