# Hosting requirements (for the owner, D4)

The backend and frontend work on any host that meets the items below. Items marked **MUST** are launch-blocking:
skipping one breaks login or leaks data. Everything else is strongly recommended for heavy traffic.

Background and reasoning: [`PLAN.md`](PLAN.md) sections 3–5. The AWS shape in PLAN section 3 is one way to meet
all of this.

## 1. Where the pages and the API live — MUST

Session and OAuth cookies are host-only and `SameSite=Lax`, so browsers only send them when the page and the API
are the **same site**. Two layouts meet that; the app refuses to start in production with any other
(`frontend_api_layout_problem` in `app/core/config.py`).

| Layout | Pages | API | Settings |
|---|---|---|---|
| **Split (chosen, 2026-12-20)** | `https://peachclub.live` (Hostinger web hosting, `frontend/.htaccess`) | `https://api.peachclub.live` (AWS) | `FRONTEND_URL=https://peachclub.live`, `API_BASE_URL=https://api.peachclub.live`, `CORS_ORIGINS=https://peachclub.live`, `ALLOWED_HOSTS=api.peachclub.live` |
| One domain | `https://peachclub.live` | `https://peachclub.live/api/...` (e.g. CloudFront routing `/api/*` to the API) | `FRONTEND_URL` = `API_BASE_URL`, `CORS_ORIGINS` empty |

Split layout rules:
- The API host must be the site's domain or a subdomain of it (`api.peachclub.live`, not `peachclub-api.com`).
- `CORS_ORIGINS` lists only the site's origin. Other subdomains (a future `blog.peachclub.live`) get no CORS access
  and fail the CSRF origin check, even though browsers treat them as the same site.
- The page's API address is fixed in `frontend/app.js` (`getApiBase`), never taken from the URL (plan G5).
- OAuth redirect URIs use the API host: `https://api.peachclub.live/api/v1/auth/{instagram,youtube}/callback`.

## 2. CDN / proxy rules — MUST

| Path | Cache | Must pass through to the API |
|---|---|---|
| `/api/*` | **Never cache.** Not redirects, not `Set-Cookie` responses, not errors. | All query strings, all cookies, and the headers `Origin`, `Referer`, `Sec-Fetch-Site`, `User-Agent`, `X-PeachClub-Client`, `Authorization`, plus the real client IP (`X-Forwarded-For` or the CDN's viewer-address header). |
| `/creator/assets/*` (dashboard build output; every file name contains a content hash) | 1 year, immutable | nothing |
| Everything else static: HTML pages, and the login page's `app.js`, `styles.css`, `assets/*` (stable names) | `no-cache` + ETag (revalidate; unchanged files return a cheap 304) | nothing |

Never put immutable/long caching on a file whose name doesn't change when its content does.

The API also sends `Cache-Control: no-store` on every response, but the CDN must not override it.

**`Host` header:** the API only answers requests whose `Host` is in `ALLOWED_HOSTS`. Either forward the
viewer's `Host` (e.g. `peach.club`) to the API (recommended; with AWS CloudFront use the `AllViewer`
origin-request policy, not `AllViewerExceptHostHeader`), **or**, if your CDN replaces it with an origin hostname,
add that hostname to `ALLOWED_HOSTS` too. Get this wrong and every request except health checks returns 400
while the instances still look healthy, so test it through the real CDN (section 8).

## 3. Dashboard deep links — MUST

Split layout: `frontend/.htaccess` already returns `index.html` for unknown paths without serving `/assets/*`,
`/api/*` or `/.well-known/*` that way. When the M8 dashboard ships under `/creator/`, point `/creator/...` at
`/creator/index.html` there.

Until M8, the browser lands on `/welcome/` after logging in (a plain folder with an `index.html`, no rewrite needed).
From M8 it lands on `/creator/onboarding` or `/creator/dashboard`. Any `/creator/...` path
**without a file extension** must return `/creator/index.html` (status 200). `/api/*` and assets must never be
rewritten.

## 4. Edge rate limiting — MUST

A per-IP rate limit at the edge that does **not** depend on our Redis (e.g. AWS WAF, Cloudflare rate limiting). In the split layout this sits in front of `api.peachclub.live` (e.g. AWS WAF on its load balancer):

| Path | Limit per IP |
|---|---|
| `/api/v1/auth/*/start` | 100 / minute (a mobile network or an event's Wi-Fi shares one address) |
| `/api/v1/creators/handles/*` | 60 / minute |
| `/api/*` overall | 600 / 5 minutes |

Plus the provider's managed rules for common attacks and bad-reputation IPs if available.

## 5. HTTPS — MUST

TLS everywhere, HTTP → HTTPS redirect, HSTS. Instagram rejects non-HTTPS OAuth redirect URIs.

## 6. Runtime for the backend

| Item | Requirement |
|---|---|
| API | Container (Dockerfile provided). At least **2 instances** in different zones. **Load balancer** health check (decides traffic) on `GET /api/v1/health/ready`; **container/orchestrator** health check (decides restarts) on `GET /api/v1/health`, which the image already does. Keep them separate: restarting every instance because the database blipped turns a blip into an outage. Rolling deploys that stop on failed health checks and roll back. |
| API settings your hosting must provide | `ALLOWED_HOSTS` = your public domain(s). `FORWARDED_ALLOW_IPS` = the load balancer's IPs or subnet CIDR (never `*`): only these may tell the app the real client IP. The app refuses to start in production without both. |
| Worker | Same image, command `python -m app.worker`. Runs as its **own service** so a sync backlog never slows logins. At least 1 instance; more are fine, they share the work. No inbound traffic. Container health check `python -m app.worker --check` (replaces the image's own, which asks the API). Stop timeout at least 30 s. Uses at most 5 database connections. Needs a writable `/tmp` (heartbeat file). |
| Alerts from the logs | `sync_too_many_refused` (a platform refuses many accounts at once), `meta_request_unmatched` (someone has to handle a deletion request, README), `purge_failed` twice in a row (we promise 7 days), `worker_tick_failed` for more than a few minutes. |
| Postgres | 16 (Aurora PostgreSQL in ap-south-1 per the spec). TLS with certificate verification. Private network only. Automated backups + point-in-time recovery + deletion protection. |
| Connection pooler | Recommended when the API autoscales past a few instances (e.g. RDS Proxy). If used, set `DB_STATEMENT_CACHE_SIZE=0`. Each API process holds up to 20 connections by default; sizing notes in [`aws-checklist.md`](aws-checklist.md). |
| Redis | 7, managed, **cluster mode disabled**, with replica + automatic failover, TLS (`rediss://`) and AUTH. Private network only. |
| Secrets | A secrets manager, not plain env files on disk. |
| Region | ap-south-1 (Mumbai) or as close to it as possible, for creator latency and data residency. |

## 7. Deploy order — MUST

1. Run the one-off **migrate** task (same image, command `alembic upgrade head`, with the migrator credentials
   `MIGRATION_DB_SECRET_ARN`). It takes a Postgres advisory lock, so overlapping deploys can't migrate at the same
   time. It must connect to the database **directly, not through a connection pooler**. If it fails, stop the
   deploy. `backend/docker-compose.yml` shows the same order locally.
2. Deploy the **worker**.
3. Deploy the **API** (rolling, health-checked).

New API instances report not-ready until the database schema matches the version they were built for, so they
never take traffic on an old schema. To roll back, deploy the previous image; never run a down-migration.

## 8. Checking it

Once staging is up, run the backend's host-agnostic check (M5):

```bash
uv run python scripts/smoke_test.py https://api.staging.your-domain https://staging.your-domain
```

It verifies that a normal API request through the CDN succeeds (the `Host` contract), the API is never cached,
cookies survive the OAuth start → callback round trip, sign-in can't be started from another site, and security
headers are present.
