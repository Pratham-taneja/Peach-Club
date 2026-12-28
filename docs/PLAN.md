# PeachClub Phase 1: Build Plan (v3)

Status: **v3 after Codex adversarial review rounds 1 and 2 (11 findings, all accepted, see section 11).
Decisions settled (section 9); owner owns hosting.** Progress: M1 done (commit `1f3232d`), M2 done (`ac3f04f`), M3 done (2026-12-15, built by the second maintainer, reviewed and integrated by Claude).

Source of truth for behaviour: [`PEACHCLUB_BACKEND_SPEC.md`](PEACHCLUB_BACKEND_SPEC.md) (the spec).
This plan covers how we get from what exists today to the spec, where the spec and the shipped frontend
disagree, and what we add for high traffic and failure handling.

Owner priorities, in order:
1. Fast and responsive, with correct answers.
2. Security.
3. Clean, modular, well documented.

---

## 1. What exists today

| Path | What it is | State |
|---|---|---|
| `frontend/index.html`, `styles.css`, `app.js`, `assets/` | Creator **Log in / Sign up** page. Plain HTML + vanilla JS (no build step, no framework), ~52 KB of HTML/CSS/JS, 7 self-hosted woff2 fonts with `font-display: swap`. | Finished visually. Talks to `/api/connect/*`. |
| `legacy/peachclub-social-connect/` | **Node/Express prototype** of the same OAuth + stats backend (express-session in memory, fire-and-forget sync, single AES key). | Never run against a live DB. Contradicts the spec's stack. |
| `docs/PEACHCLUB_BACKEND_SPEC.md` | Python/FastAPI spec, Phase 1 creator side. | Decided stack. |

Not present anywhere: `/creator/onboarding` and `/creator/dashboard` pages (the OAuth callback redirects there),
the landing page (`peachclub-final/`), any deployment setup.

## 2. Gaps between the frontend and the spec

These must be settled before building, because the spec says "stop and ask" on contradictions.

| # | Frontend / prototype does | Spec says | Proposed resolution |
|---|---|---|---|
| G1 | Calls `/api/connect/status`, `/api/connect/handles/:h/available`, `/api/connect/:platform/start` | `/api/v1/creators/handles/{h}/availability`, `/api/v1/auth/{platform}/start`, no status endpoint | Change the frontend to the spec paths. Add `GET /api/v1/auth/providers` (see failsafe F3) to replace `/status`. |
| G2 | **Eligibility gates**: IG must be Professional *and* ≥1,000 followers; YT must have ≥2,000 **public** subscribers. Error codes `ig_not_professional`, `below_ig_threshold`, `below_yt_threshold`, `yt_subscribers_hidden`. | No thresholds. One code `not_professional_account`. | **Decision D1.** Recommend: keep the gates (they are on the live page as a promise), make thresholds config values, add the four codes to the `ErrorCode` enum, and drop `not_professional_account` in favour of `ig_not_professional`. |
| G3 | Error redirect to `/creator-login/?error=` (trailing slash) | `/creator-login?error=` | Use one canonical path; serve the page at `/creator-login` and 301 the slash variant. |
| G4 | Frontend hard-codes 8 reserved handles | Spec has 21 | Frontend keeps the regex for instant feedback, but trusts the server's `reason` (`reserved`/`taken`/`invalid`) for everything else. Remove the frontend reserved list. |
| G5 | `getApiBase()` accepts `?api=https://anything` and then sends the browser to `<that origin>/…/start` | n/a | **Removed now (M0), not deferred.** It let a crafted link send creators to an attacker's "Sign up with Instagram" page from our domain. The API base is fixed per site, never read from the URL: `https://api.peachclub.live` on peachclub.live (split layout, 2026-12-20), a same-origin path elsewhere; dev uses a proxy. |
| G6 | Spec section 15 assumes a React/Vite app with a generated OpenAPI client | Frontend is vanilla JS | **Decision D2.** Recommend: keep the login page vanilla (it is small and fast), build the **dashboard/onboarding** in React + Vite + generated client. |
| G7 | Signup mode where the social account already exists: prototype treats it as login and silently drops the chosen handle | Same in spec 7.4 | Keep "treat as login", but redirect to `/creator/dashboard?notice=already_member` so the UI can say "You already have @x". |
| G8 | Thresholds checked on `signup` and `connect`, not on `login` | n/a | Keep: an existing member who drops below 1,000 still logs in. Re-evaluate eligibility in the sync job and flag, never lock out. |

## 3. Target architecture (production)

> **Hosting is owned by the project owner (D4).** The AWS shape below is the reference design the backend is
> built and tested for; any host that meets [`hosting-requirements.md`](hosting-requirements.md) works.

```
                    ┌────────────── CloudFront (ap-south-1 origin) ──────────────┐
  creator browser ─►│  /creator-login, /creator/*, assets  → S3 (static, cached) │
                    │  /api/*                               → ALB → ECS Fargate  │
                    └────────────────────────────────────────────────────────────┘
                                                   │
                     ┌─────────────────────────────┼─────────────────────────┐
                     ▼                             ▼                         ▼
              API tasks (FastAPI,          Worker tasks (ARQ)         ElastiCache Redis
              uvicorn, N≥2, autoscale)     separate service           (Multi-AZ, TLS, AUTH)
                     │                             │
                     └──────────► RDS Proxy ──► Aurora PostgreSQL (writer + 1 reader, Multi-AZ)
```

Why this shape:
- **One origin** (`peach.club`) for pages and `/api`, so session cookies are first-party and `SameSite=Lax` works.
  No CORS in production at all; CORS stays only for local dev ports.
- **Static frontend on S3 + CloudFront** keeps the login page up and fast even when the API is down.
- **API and worker are separate ECS services** so a backlog of syncs can never slow down logins.
- **RDS Proxy** in front of Aurora so autoscaled API tasks don't exhaust database connections
  (each task holds a `pool_size + max_overflow` asyncpg pool). Note: asyncpg prepared-statement caching must be
  disabled (`statement_cache_size=0`) or connections get pinned in the proxy. **Decision D3.**
- **Decision D4:** compute platform. Recommend AWS ECS Fargate because the database is already Aurora in Mumbai and
  latency from API to DB matters more than deploy convenience.

### 3.1 CDN contract (launch-blocking, tested in M1b)

CloudFront defaults would break auth (cookies/query strings dropped) or, worse, cache a logged-in response and serve
it to someone else. The distribution has exactly these behaviours, in this order:

| Path pattern | Origin | Cache | Forwarded to origin |
|---|---|---|---|
| `/api/*` | ALB | **`CachingDisabled` managed policy (TTL 0)**. Never cached, including redirects and `Set-Cookie` responses. | **All** query strings, **all** cookies, headers `Origin`, `Referer` (sign-up and connect are refused without it), `Sec-Fetch-Site`, `User-Agent`, `X-PeachClub-Client`, `Authorization`, `CloudFront-Viewer-Address` (for real client IP), and the viewer **`Host`** (`AllViewer` origin-request policy; the ALB serves a certificate for the public domain). The app allow-lists `Host` against `ALLOWED_HOSTS`, so stripping it would reject every request (Codex M1 recheck H1). |
| `/creator/assets/*` (Vite output: every file name contains a content hash) | S3 | 1 year, `immutable` | nothing |
| Everything else static: HTML, and the login page's stable-name files (`app.js`, `styles.css`, `assets/*`) | S3 | `no-cache` + ETag (browser revalidates, gets a cheap 304 when unchanged) | nothing |

Immutable caching is allowed **only** on fingerprinted paths. A stable name like `app.js` cached for a year would
keep an old (possibly vulnerable) login script in browsers after a fix. The staging smoke test checks that a
changed `app.js` is fetched right after deploy.

Plus: the API itself sends `Cache-Control: no-store` on every `/api` response (defence in depth), and an
automated **smoke test against staging** asserts: `/api/v1/me` is never served with `X-Cache: Hit`, the OAuth state
cookie survives `start → callback`, and `Set-Cookie` reaches the browser.

### 3.2 Frontend routing for OAuth landings

OAuth success is a full-page navigation to `/creator/onboarding` or `/creator/dashboard`. A Vite SPA has one
`index.html`, so S3 would return 403/404 for those deep links. Fix: a **CloudFront Function** on the
`/creator/*` behaviour rewrites any path without a file extension to `/creator/index.html`. `/api/*` and asset
paths are separate behaviours, so they are never rewritten. An end-to-end test (Playwright, against staging)
follows each OAuth success and error redirect and checks the right page renders.

## 4. Failsafes (designed for heavy traffic)

| ID | Failure | What the user sees | Mechanism |
|---|---|---|---|
| F1 | API completely down | Login page still loads (static on CDN). Buttons show "We're doing maintenance, try again in a few minutes." | Frontend calls `GET /api/v1/auth/providers` with an 8 s timeout; on failure it disables OAuth buttons with a friendly message instead of redirecting into an error. CloudFront custom error page for `/api/*` 5xx. |
| F2 | Instagram or Google API outage / quota exhaustion | Signup with that platform shows "Instagram sign-up is paused, try YouTube or come back soon." Dashboard keeps showing the **last good snapshot** with "Last updated X ago". | Per-provider **circuit breaker** in Redis (open after N consecutive 5xx/timeouts in a window, half-open probe). Sync jobs back off while open. Stats endpoints always read from our DB, never live from the platform. |
| F3 | We need to stop signups fast (abuse, a bug, Meta review issue) | Same paused message. | **Kill switches** `signups_enabled`, `instagram_enabled`, `youtube_enabled`, `sync_enabled` stored in a small **Postgres `feature_flags` table** (not Redis, so a Redis outage can't disable them). Each process caches them for 15 s. If the flags can't be read and there is no cached value (cold start during a DB outage), **new signups and OAuth starts fail closed**; logged-in reads keep working. Enforced server-side in `start` and `callback`, so calling the API directly bypasses nothing. Exposed read-only through `GET /api/v1/auth/providers`. Changing one needs no deploy. |
| F4 | Redis down | Logged-in creators see "please try again in a minute" (503) rather than a 500. Not "log in again": their session is still there, and logging in needs Redis too. Abuse control does **not** depend on Redis: see the two-layer limits below. Sync is not lost: see F8. | ElastiCache Multi-AZ with automatic failover; explicit handling in `core/redis.py`; a Redis-failover test in CI (stop the Redis container mid-test). |
| F8 | Sync enqueue lost (Redis blip right after signup, worker crash), or two schedulers racing | Dashboard shows "Syncing" for at most one cron period, never forever; never duplicate snapshots. | **Durable schedule + lease in Postgres** (D9): columns `next_sync_at` (not null, default `now()`), `sync_lease_until`, `sync_attempt_id`. The OAuth callback sets `next_sync_at = now()` in the same transaction that creates the account. **Claim** (one short statement, committed before any provider call): `UPDATE social_accounts SET sync_lease_until = now() + lease, sync_attempt_id = gen_random_uuid() WHERE id IN (SELECT id … WHERE status='active' AND next_sync_at <= now() AND (sync_lease_until IS NULL OR sync_lease_until < now()) ORDER BY next_sync_at LIMIT batch FOR UPDATE SKIP LOCKED) RETURNING id, sync_attempt_id`. Then enqueue `sync_account(id, attempt_id)`. The worker writes its snapshot **only if** `sync_attempt_id` still matches (same transaction), then sets `next_sync_at = now() + interval` and clears the lease. A dead worker's lease expires (15 min, longer than the ARQ job timeout of 10 min) and the row is reclaimed. Manual "Sync now" and post-signup syncs use the same claim. Tests: concurrent schedulers, worker death after claim, provider call longer than a cron period. |

**Rate limiting, two layers (replaces the old D5):**
1. **Edge, always on, Redis-independent:** AWS WAF rate-based rules on CloudFront, per client IP:
   `/api/v1/auth/*/start` 100 per minute, `/api/v1/creators/handles/*` 60 per minute, all `/api/*` 600 per 5 minutes.
   AWS managed rule groups (common, known bad inputs, IP reputation). This layer still holds when Redis is down.
2. **App, fine-grained, Redis:** the spec's limits (per creator, per account, `1 sync/hour`). On Redis failure this
   layer falls back to per-process in-memory limits; the WAF layer above caps the total, so autoscaling can't
   multiply the allowance without bound.
| F5 | DB writer failover (Aurora, ~30 s) | Reads may fail briefly; OAuth callback shows "try again". | `pool_pre_ping`, short statement timeout (5 s for request paths), retries only on idempotent reads. Readiness check fails so the ALB stops routing to a task that can't reach the DB. |
| F6 | Bad deploy or migration | Previous version keeps serving. | **Deploy order:** (1) one-off `migrate` task runs `alembic upgrade head` while holding a Postgres advisory lock, so two deploys can't migrate at once; (2) worker; (3) API. **Schema gate:** each image has its expected Alembic head baked in; `/health/ready` fails until the database is at that revision or newer, so a new task never takes traffic on an old schema. Migrations are **expand-only** in the release that needs them (add nullable/defaulted columns, new tables); dropping or renaming happens in a later release once no running code uses it. Rollback is therefore always "deploy the previous image", never "down-migrate". CI runs the previous release's test suite against the new schema. |
| F7 | Thundering herd of syncs (e.g. after a platform outage ends) | Nothing visible. | `sync_all_due` takes a bounded batch per run, spreads it with jitter, ARQ job id `sync:{account_id}` dedupes, worker concurrency capped per platform, and every job must pass the quota admission check (section 5.1). |

## 5. Performance plan (priority 1)

- **Login page:** already light. Add `<link rel="preload">` for the two above-the-fold fonts, serve the 720 px logo
  at its displayed size, long-cache hashed assets on CloudFront, `Cache-Control: no-cache` on `index.html`.
- **Handle availability check:** single indexed lookup on `creators.handle` (citext unique). Cache negative
  ("taken") answers in Redis for 60 s. Debounce on the client stays at 240 ms.
- **OAuth callback:** keep it to one token exchange + one profile call + one transaction. All stats fetching happens
  in the worker, never in the request.
- **`/me` and stats endpoints:** one query each (latest snapshot via the `(social_account_id, captured_at desc)` index,
  latest demographics via `DISTINCT ON (audience, dimension)`). Target p95 < 50 ms server time.
- **uvicorn** with `uvloop` and `httptools`, one process per vCPU, behind the ALB. Load test with `locust`
  (dev-only dependency, **needs approval**) before launch: target 500 req/s on handle checks per 2 tasks.
- **YouTube quota is the real ceiling.** Default 10,000 units/day for the whole app. Data API sync ≈ 3 units, so
  ~3,000 YouTube syncs/day maximum. Apply for a quota increase before launch. Analytics API quota is separate.

### 5.1 Provider quota admission (before a request is sent, not after it fails)

The circuit breaker (F2) only reacts once the platform is already failing. Admission control prevents us from
causing that failure:
- A **daily budget per provider in Postgres** (not Redis, so failover or eviction can't reset it): table
  `provider_quota_usage(provider, quota_day, units_used)`, where `quota_day` is the provider's day (Google resets
  at midnight Pacific). Workers reserve units **before** calling with one atomic statement:
  `UPDATE … SET units_used = units_used + :cost WHERE provider = :p AND quota_day = :d AND units_used + :cost <= :limit RETURNING units_used`.
  No row returned means no budget: the job is not run, its `next_sync_at` moves forward, and it is retried in a
  later batch. At ~3,000 syncs/day this single row sees about one update every 30 s, well within Postgres limits.
- **Reserved shares:** 30% of the daily budget is held for first syncs after signup/connect and manual
  "Sync now"; background daily syncs may only use the other 70%. Values in config.
- **Fair order:** `sync_all_due` picks the most overdue accounts first (`ORDER BY next_sync_at`), so staleness is
  spread evenly instead of hitting a random subset.
- **Honest UI:** stats responses include `last_synced_at` and `next_sync_at`, so the dashboard can say
  "Updated 26 h ago, next update within ~6 h" instead of silently showing old numbers.
- If Postgres is down, nothing syncs anyway; Redis outages don't affect the budget at all.
- Instagram uses the same mechanism with per-account call budgets (Meta limits per user token, not per app).

## 6. Security additions on top of the spec

- G5 above (remove `?api=` override).
- Spec 7.6 CSRF header check stays; add `Sec-Fetch-Site` check as a second signal where present.
- OAuth state cookie also binds a hash of the session id in `connect` mode, so a state from one session can't
  finish in another.
- `raw` platform responses: store an allow-listed subset only (not the full response), both for data minimisation
  and table size.
- Content-Security-Policy for the **static pages** too (the spec only covers JSON): `default-src 'self'`,
  `img-src 'self' data: https://*.cdninstagram.com https://yt3.ggpht.com`, no inline scripts (the page has none today).
- `pip-audit` + `ruff` security rules (`S`) in CI. Dependabot / Renovate for `uv.lock`.

## 7. Repository layout

```
Peach club/
├── backend/            # spec section 4 layout (peachclub-api)
├── frontend/
│   ├── login/          # today's vanilla page, moved, API paths updated
│   └── welcome/        # dashboard, plain JavaScript (D2)
├── legacy/peachclub-social-connect/   # Node prototype, kept read-only for reference, deleted after M5
└── docs/
```

## 8. Milestones and review gates

Each milestone follows the loop the owner asked for:
**Claude plans → Codex adversarial review → owner decides → Claude builds → Codex reviews the code → fix → next.**

| M | Scope | Codex review focus |
|---|---|---|
| M0 | This plan + decisions D1–D10. Remove `?api=` from the login page (done). | Design, assumptions, failure modes |
| M1 | Spec M1 skeleton + `/auth/providers` + `Cache-Control: no-store` on all API responses | Middleware order, config validation |
| M1b | **Hosting (owner, D4)** against [`hosting-requirements.md`](hosting-requirements.md). Backend side: `scripts/smoke_test.py` checks the CDN/cookie contract against any staging URL. Launch-blocking. | Owner's hosting config when shared |
| M2 | Spec M2 database (+ pooler-safe engine settings, D9 tables/columns, migration advisory lock, schema-version readiness gate) | Schema, roles, migration safety |
| M3 | Spec M3 crypto, sessions, CSRF, rate limiter (+ Redis failure handling) | Security |
| M4 | Spec M4 providers + metrics (+ circuit breaker) | Correctness of numbers, error mapping |
| M5 | Spec M5 auth + creators (+ eligibility gates, G7 notice) and **frontend login page rewired** | OAuth flow, every branch |
| M6 | Spec M6 social endpoints + workers + Meta webhooks (+ durable `next_sync_at` scheduling, quota admission) | Concurrency, idempotency, outage recovery |
| M7 | Docs, OpenAPI review, load test, delete `legacy/` | Completeness |
| M8 | Dashboard, "Complete your profile", follower growth ([`M8-DESIGN.md`](M8-DESIGN.md)); plain JavaScript (D2) | UX, performance |

Definition of done per milestone: spec section 12 checks **plus** Codex review findings resolved or explicitly
accepted by the owner.

## 9. Decisions (settled 2026-12-14)

The owner takes **hosting (D4)** and delegated the rest to the recommendations below.

| ID | Decision | Status |
|---|---|---|
| D1 | Keep the eligibility gates (IG Professional + 1,000 followers, YT 2,000 public subscribers) as config values. | Decided |
| D2 | Login page, sign-up and dashboard are plain HTML, CSS and JavaScript. Until 2026-12-28 the plan was React for the dashboard; what we built without it is small, fast and tested. | Changed by the owner 2026-12-28 |
| D3 | The app supports a connection pooler such as RDS Proxy (`DB_STATEMENT_CACHE_SIZE=0` setting). Whether to run one is part of hosting. | Decided (app side) |
| D4 | Compute platform, CDN, WAF, networking. | **Owner.** Must meet [`hosting-requirements.md`](hosting-requirements.md). **Chosen 2026-12-20:** split layout, site on Hostinger web hosting at `peachclub.live`, API on AWS at `api.peachclub.live` (section 11, "Split hosting layout"). |
| D5 | Two-layer abuse control: an edge rate limit that doesn't depend on Redis (owner's hosting) + Redis app limits with in-process fallback (backend). | Decided |
| D6 | Infrastructure as code: tool and timing follow the owner's hosting choice. The backend ships a host-agnostic smoke test (`scripts/smoke_test.py`) the owner can run against any staging URL. | Owner |
| D7 | Dev-only dependencies `locust`, `uvicorn[standard]` (uvloop + httptools), `playwright`. | Approved |
| D8 | OAuth state signed with stdlib `hmac` (no `itsdangerous`). | Decided |
| D9 | Schema additions: `social_accounts.next_sync_at`, `sync_lease_until`, `sync_attempt_id`; tables `feature_flags`, `provider_quota_usage`. | Approved |
| D10 | When provider quota is tight, the most overdue accounts sync first. | Decided |

## 10. Known risks

- **Meta App Review and Google verification** take weeks and gate public launch. Start now, in parallel with M1.
- **Local dev with Instagram** needs HTTPS. The `pc_oauth` cookie is set on the origin that served `/start`, so
  start *and* callback must go through the same tunnel host, or state checks fail with `session_expired`.
  Dev setup will route the whole app (static page + API) through one tunnel.
- **Google "Testing" mode** refresh tokens expire after 7 days: expect `needs_reconnect` in staging.
- **Instagram demographics** need 100+ followers/engagements and lag up to 48 h: the dashboard must show
  "not available yet" rather than zeros.

## 11. Review log

### Codex adversarial review, round 1 (2026-12-14): verdict "needs-attention", 6 findings

| # | Sev | Finding | Response |
|---|---|---|---|
| R1 | high | `?api=` override in `frontend/app.js` lets a crafted link redirect creators to an attacker's OAuth flow; deferring the fix to M5 is unsafe. | **Accepted.** Removed now (G5, M0). |
| R2 | high | CloudFront plan doesn't specify no-cache + cookie/query forwarding for `/api/*`; risk of broken OAuth or cross-user cached responses. IaC deferred too late to test it. | **Accepted.** Section 3.1 CDN contract, `no-store` on all API responses, IaC moved to M1b with staging smoke tests (D6 changed). |
| R3 | high | Redis outage disables the only shared abuse control (per-process fallback multiplies under autoscaling) and may disable kill switches. | **Accepted.** Two-layer limits with WAF at the edge (D5 changed); kill switches moved to Postgres with fail-closed signups (F3). |
| R4 | high | No SPA route fallback: S3 returns 403/404 on `/creator/onboarding` and `/creator/dashboard` deep links after OAuth. | **Accepted.** Section 3.2 CloudFront Function rewrite + Playwright redirect test. |
| R5 | medium | Hourly `sync_all_due` with `last_synced_at < cutoff` never recovers a never-synced account whose enqueue was lost. | **Accepted.** Durable `next_sync_at` schedule (F8, D9). |
| R6 | medium | YouTube quota has no admission control; the breaker only reacts after degradation. | **Accepted.** Section 5.1 budget with reserved share and fair ordering (D10). |

### Codex adversarial review, round 2 (2026-12-14): verdict "needs-attention", 5 findings

| # | Sev | Finding | Response |
|---|---|---|---|
| R7 | high | Immutable CDN rule matched every `*.js`/`*.css`, but the login page uses stable names, so a fix could stay uncached for a year. | **Accepted.** Immutable only on fingerprinted Vite paths; stable names get `no-cache` + ETag; smoke test checks a new `app.js` is fetched (3.1). |
| R8 | high | Quota budget held only in Redis resets after failover/eviction and overspends. | **Accepted.** Budget moved to a Postgres ledger with atomic reservations (5.1). |
| R9 | high | `FOR UPDATE SKIP LOCKED` alone is not a lease; rows get re-enqueued after the selector commits. | **Accepted.** Durable claim with `sync_lease_until` + `sync_attempt_id`; workers write only if they still own the attempt (F8). |
| R10 | high | Rolling deploy has no migration ordering or schema-version gate. | **Accepted.** Migrate task with advisory lock → worker → API; readiness requires the expected Alembic head; expand-only migrations; rollback = previous image (F6). Added to hosting requirements. |
| R11 | high | The Node prototype has no Meta deauthorize/data-deletion handlers, yet its README says to register those callbacks. | **Accepted.** Prototype moved to `legacy/` and marked do-not-deploy; the Python backend implements both webhooks with signature and retry tests in M6. |

### Codex adversarial review of M1 code (2026-12-14, security): verdict "needs-attention", 5 findings

| # | Sev | Finding | Response |
|---|---|---|---|
| C1 | high | Redaction only covered dict keys and URL query strings; tokens/codes/emails in free text or exception messages were logged verbatim. | **Accepted.** `scrub_text()` now removes `key=value` secrets (incl. JSON-style), Bearer/Basic credentials, cookie headers, JWTs, emails and phone numbers from every string and from rendered tracebacks. 13 regression tests. |
| C2 | high | Production could start with the localhost-only `ALLOWED_HOSTS` default and reject all real traffic while the container looked healthy. | **Accepted.** Production requires an explicit, non-local, non-wildcard `ALLOWED_HOSTS`. Health probes skip the host check (load balancers probe by IP), tested. |
| C3 | high | Container `HEALTHCHECK` used liveness, so readiness/schema gate was ignored. | **Accepted in part.** Changing the container check to readiness would make orchestrators *restart* every instance during a DB/Redis blip (a self-made outage). Kept liveness for restarts; readiness is the load balancer's traffic check, now spelled out in `hosting-requirements.md` and the Dockerfile. |
| C4 | medium | Proxy trust was an unvalidated Uvicorn default; an operator could set `*` and allow IP spoofing. | **Accepted.** New `FORWARDED_ALLOW_IPS` setting, required and non-wildcard in production, applied in-app (Uvicorn runs `--no-proxy-headers`). Trusted vs untrusted forwarding tested. |
| C5 | medium | Unhandled 500s bypassed request-id and CORS middleware. | **Accepted.** `UnhandledErrorMiddleware` sits innermost, so a 500 gets CORS, `X-Request-ID` and security headers; tested with an allowed Origin. |

### Codex recheck of M1 (2026-12-15, security): verdict "needs-attention", 3 findings + 1 found by Claude

| # | Sev | Finding | Response |
|---|---|---|---|
| H1 | high | Plan 3.1 told CloudFront to strip `Host` (`AllViewerExceptHostHeader`) while the app now requires `Host` in `ALLOWED_HOSTS`: every non-health request would 400 behind a healthy-looking deploy. | **Accepted.** Contract changed to forward the viewer `Host` (or allow-list the origin hostname if the CDN rewrites it); spelled out in `hosting-requirements.md`; the staging smoke test checks a normal request through the real CDN. |
| H2 | medium | Free-text redaction missed compound keys (`authorization_code=`, `oauth_code=`, `access-token:`, `X-Api-Key:`). | **Accepted.** Any key containing a sensitive word is redacted, with `status_code`/`error_code`/`exit_code` explicitly safe. 7 new regression cases. |
| H3 | medium | `FORWARDED_ALLOW_IPS=` (empty) or malformed entries passed production validation. | **Accepted.** Production requires a non-empty list of valid IPs/CIDRs. 6 new tests. |
| H4 | high | *(found by Claude while stress-testing C1)* The email pattern was quadratic: 100k characters without spaces took ~28 s to scrub, a log-line denial of service. | **Fixed.** All patterns bounded and start-anchored (worst case ~14 ms per 100k raw), strings capped at 8 KB before scrubbing (~1 ms), timing regression test. |

### M2 database (2026-12-15): Codex review skipped

Codex hit its usage limit on 2026-12-15 (resets 2027-01-13). The owner said to skip the Codex step until then, so
M2 was checked locally only: ruff, mypy, 136 tests against a real Postgres, and a live outage test on the
compose stack. **Run a Codex review of M2 once it's back** (focus: schema, roles, migration safety, flag cache).

Choices made while building M2 that the review should look at:

| # | Choice | Why |
|---|---|---|
| M2-1 | Credentials are fetched **per new connection** (cached 5 min) through SQLAlchemy's async creator, with one retry after an auth failure. The spec's `db/aws.py` lives in `app/db/credentials.py`. | A password read once at startup breaks every new connection after a Secrets Manager rotation. Startup also no longer depends on AWS being reachable. |
| M2-2 | `statement_timeout` (5 s) and `idle_in_transaction_session_timeout` (15 s) are set **on the app role** in `db_roles.sql`, not per connection. | Startup parameters can pin or be dropped behind RDS Proxy; role settings always apply. asyncpg `command_timeout` (10 s) is a client-side backstop. |
| M2-3 | `pool_timeout` 5 s, connect timeout 5 s. Database outages (connect failure, pool exhausted, statement timeout, failover) return **503 `service_unavailable` with `Retry-After: 5`**, never a 500. Logs show the error type and SQLSTATE only. | Priority 1: under load, fail fast instead of queueing. The exception text can contain SQL parameters (user data). |
| M2-4 | The app role is narrowed below plain DML: read-only on `feature_flags` and `alembic_version`, no `UPDATE` on the append-only `metric_snapshots` / `audience_demographics`. | Kill switches are operator-only; history is append-only per spec. Cascading deletes still work (they run as the table owner), tested. |
| M2-5 | Database `CHECK` constraints repeat the service rules that would corrupt data if a bug slipped through: lowercase handle format, at most 3 lanes, status values, E.164 phone. | Defence in depth; the service still validates first and returns friendly errors. |
| M2-6 | `audience_demographics` index is `(social_account_id, audience, dimension, captured_at DESC)` instead of the spec's `(social_account_id, captured_at DESC)`. | Serves the plan 5 "latest per (audience, dimension)" `DISTINCT ON` query directly, and still serves per-account newest-first reads. |
| M2-7 | `provider_quota_usage` has a `bucket` column in its key: `"app"` for YouTube's app-wide budget, an account id for Instagram's per-token budgets. | Plan 5.1 needs both kinds of budget; one table and one reservation statement cover them. The concurrent-reservation test races 10 connections. |
| M2-8 | Kill switch cache: one refresh per process at a time (others keep the previous value), 1 s read timeout, 5 s back-off after a failure, fail closed only with nothing cached. A flag with no row uses the `FLAG_*` setting. | No query burst when 15 s caches expire under load; a slow database can't slow `/auth/providers`. |
| M2-9 | Readiness = `database` (ping) + `schema` (gate). The schema gate is cached once it passes (schemas never move backwards). Deployed environments (staging, production) must configure a database; development may run without one. | Cheap probes; a misconfigured staging can't report ready. |
| M2-10 | Migrations set `lock_timeout = 5s` and use `transaction_per_migration`. Downgrades raise. | A DDL statement waiting on a lock blocks all traffic on that table; better to fail the migration and retry. Rollback is "deploy the previous image" (F6). |

### M3 handoff review (2026-12-15): built by the second maintainer, reviewed by Claude (Codex still paused)

The M3 zip had two parts: new modules to drop in (`crypto.py`, `redis.py`, `rate_limit.py`, `security.py`,
`auth/deps.py`, three test files) and "reference" versions of existing files to merge by hand. The new modules
are good: AES-256-GCM with the version and key id bound as associated data, hashed session tokens, atomic Lua
rate-limit windows, constant-time comparisons, connect-mode session binding, `Sec-Fetch-Site` as a second CSRF
signal. All adopted. Findings and what was done:

| # | Sev | Finding | Response |
|---|---|---|---|
| K1 | high | The reference `config.py`, `errors.py`, `main.py` and tests were written against a different M2. Copying them would have removed the M2 503 handling, rotation-safe credentials, schema gate and their tests. | **Not copied.** Only the M3 parts were merged: optional `REDIS_URL`, production URL checks, `AppError.headers`, wiring of Redis, sessions, rate limiter and cipher. |
| K2 | medium | During a Redis hang every request would wait the 2 s socket timeout (rate limiter, then session lookup), so a Redis problem would slow the whole API. | **Fixed.** A shared per-process `RedisCircuit`: after one failure, Redis is skipped for 5 s; rate limits use the in-memory fallback and session lookups fail at once with "please log in again". Readiness still probes Redis directly. Tested (20 requests in under 3 s with Redis unreachable). |
| K3 | medium | `verify_oauth_state` raised `UnicodeEncodeError` (a 500) for a tampered state cookie with non-ASCII characters. | **Fixed:** a clean 400 `state_mismatch`. Tested. |
| K4 | medium | The Redis connection pool was unbounded per process; autoscaling could exhaust Redis's client limit. | **Fixed:** `REDIS_MAX_CONNECTIONS` (default 50); a full pool fails fast and is handled like an outage. |
| K5 | medium | With `TOKEN_CIPHER=kms` but no `TOKEN_DATA_KEYS_ENCRYPTED`, production only failed at startup inside the container. | **Fixed:** configuration validation rejects it before startup. Staging and production also require `REDIS_URL`. Production requires explicit non-local `FRONTEND_URL` and `API_BASE_URL` (adopted from the handoff). |
| K6 | low | "Log out everywhere" uses a Lua script that touches keys it isn't given, which Redis Cluster rejects. | **Accepted, documented:** ElastiCache with cluster mode disabled (`aws-checklist.md`, `hosting-requirements.md`). |
| K7 | low | Tests referenced fixtures that don't exist here (`migrated_db`, `redis_url()`, `get_db_session`) and per-request cookies (deprecated in Starlette). | **Adapted** to `tests/db.py` and a new `tests/redis_support.py` (local-only, uses Redis DB 15, flushes only that). |
| K8 | low | Tests that build production apps would have tried KMS / Secrets Manager. | **Fixed:** every test runs with a stub `boto3` that refuses all AWS calls; production-app tests use a local test key. |

Dependencies added: `cryptography`, `redis` (both in spec section 2). 171 tests pass with real Postgres and Redis;
`pip-audit` clean; the compose stack's readiness covers `database`, `schema` and `redis`, and a live Redis outage
returned 503 in 0.03 s and recovered by itself. **Run a Codex review of M2 + M3 once it's back.**

**Known flaky test (2026-12-18):** `test_current_creator_csrf_sliding_cookie_and_rate_limiting` saw `/health/ready`
return 503 twice in about 70 full runs on a laptop that had just woken from idle (both runs were slow), then passed
55 runs in a row. Most likely a readiness check hit its 2 s timeout on a cold connection. The assertion now prints
which check failed; if it recurs, look there first.

### Split hosting layout (2026-12-20, owner decision D4; Codex still paused)

The owner hosts the site on Hostinger web hosting (`peachclub.live`, already paid for) and the API on AWS at
`api.peachclub.live`. Hostinger's shared hosting can't run the API (no long-running Python process, no Postgres,
no Redis, no Docker). This replaces the "one origin" requirement; the one-domain layout stays supported.

| # | Change | Why |
|---|---|---|
| S1 | Production validates the site/API layout: https everywhere, API host in `ALLOWED_HOSTS`, site origin in `CORS_ORIGINS`, API host equal to or a subdomain of the site's domain. | A wrong combination fails only in browsers (blocked requests, cookies not sent), which is hard to diagnose after a deploy. |
| S2 | CORS exposes `Retry-After`. | Cross-origin pages can't read it otherwise, so the site couldn't back off correctly on 429/503. |
| S3 | `frontend/app.js` uses a fixed per-host API address and sends cookies (`credentials: "include"`). | Same-site requests to `api.` carry the `SameSite=Lax` session cookie; G5 still holds (no address from the URL). |
| S4 | `frontend/.htaccess` for Hostinger: HTTPS and `www` → apex redirects, HSTS, a strict CSP (`connect-src` only the API), no framing, no dotfiles or notes served, deep links to `index.html`, `/api/*` and missing assets 404, `no-cache` on HTML/JS/CSS. | The static host is now the site's edge; tested in Apache 2.4 and in a browser (no CSP violations). |
| S5 | Other subdomains of peachclub.live get no CORS access and fail CSRF. | Same site is not same trust: a compromised `blog.` must not act for a creator. Tested. |

Still to do for this layout: the AWS side (account, API on `api.peachclub.live`, WAF), DNS records at Hostinger,
the Google and Meta redirect URIs on `api.peachclub.live`, and pointing `/creator/...` at the dashboard in M8.

### Public site for Google and Meta review (2026-12-20)

Google's OAuth verification and Meta's app settings need a live homepage with a privacy policy and terms on the
app's own domain. The static site goes live on Hostinger before the API. Homepage: the owner's landing page
(`landing_page.html`, set as `DirectoryIndex`), with Privacy, Terms and Delete-your-data links at the very end.
Creator sign-in moved to `/login/` (with a "sign-in opens soon" message while the API isn't reachable).
`privacy.html` and `terms.html` are written by the owner, plus the YouTube API Services statement and links;
`data-deletion.html`; `creators.html`. Contact `peachclub.in@gmail.com`, operator "peach club." until there is a
legal entity. `.htaccess` also serves `/privacy`, `/terms`, `/data-deletion`, `/creators`, and redirects unknown
addresses to `/`. Enquiries (Book a Demo, the Join popup's brand option, "Let's talk") go to a Google Form owned by
`peachclub.in@gmail.com`, named in the privacy policy (sections 1 and 4). FormSubmit was removed 2026-12-21, so the
site sends no visitor data to any third party itself.

| # | Commitment in the published pages | Where it must be built |
|---|---|---|
| P1 | When a creator disconnects an account or revokes our access at Google or Instagram, its tokens are deleted at once and the data collected from it **within 7 days** (YouTube API policy; stated on `data-deletion.html` and `privacy.html` section 5). This **overrides spec section 6** ("disconnect keeps history"). | M6: disconnect, Meta deauthorize webhook, and a worker step that erases after 6 days (built). YouTube revocations are detected on the next token refresh (`invalid_grant`). |
| P2 | Account deletion on request within 30 days. | Built in M6: "Delete my account" on `/welcome/`, erased within 7 days. |
| P3 | Data stored in India (AWS Mumbai). | Owner's AWS setup (ap-south-1). |
| P4 | Only essential cookies; no analytics or advertising. | Adding analytics later means updating the policy first. |
| P5 | Meta deauthorization webhook and Meta data-deletion flow with confirmation code and status URL (`privacy.html` section 5). | Built in M6. Instagram sign-in must not open before they are tested with the real app. |

The pages are drafts written from what the code does; they are not legal advice. Have them reviewed before
public launch.

### M4 providers and metrics (2026-12-23): reviewed by Gemini Helium

Built by Claude, tests first. Checked before the review: 36 deliberate one-line breaks (each made a test fail,
except one that a second guard covers), real Google and Meta servers with fake tokens, hung / dripping / dropped
connections, and stopping Redis mid-use. **Not verified:** a successful call with a real creator's token, on either
platform. That needs M5 (sign-in) and the Instagram keys.

Where the code deliberately differs from the spec:

| # | Spec section 10 says | The code does | Why |
|---|---|---|---|
| N1 | Google HTTP 401 means the creator must reconnect. | On Google's token endpoint only `invalid_grant` does; `invalid_client` and similar are `misconfigured`. | Google answers 401 `invalid_client` when *our* secret is wrong (seen live). It would have disconnected every YouTube account. |
| N2 | Demographic key = all `dimension_values` joined. | Leaves out the `timeframe` value. | Meta's sample response puts it first, giving `LAST_90_DAYS\|IN` instead of `IN`. |
| N3 | Exclude live and very new videos. | Also excludes private and unlisted ones (`part=status`), and reads 50 playlist entries instead of 30. | The creator's own token may list them. Same quota cost. |
| N4 | Skip an Instagram post whose insights fail. | Skips refused posts and at most 2 (and at most a quarter of the posts) that fail with server errors; more, or a timeout or rate limit, fails the sync. | During an outage the average would silently cover only the remaining posts. The last good snapshot stays visible. |
| N5 | City percentages are of the listed rows. | Of everyone whose country is known; no cities if that is unknown. | Meta lists only the top 45 cities. **YouTube countries are still shares of the top 25**, as in the spec. |
| N6 | Retry 5xx and 429 twice. | Never repeats an OAuth code exchange; a `Retry-After` over 5 s is reported, not waited for. | A code works once; waiting would hold a worker. |
| N7 | Instagram tokens travel in URLs. | Every call uses the `Authorization` header (Meta reads it: checked live). | Since Unified login (2026-12-24) no call needs a secret in the URL. |
| N8 | Interactions fall back to a sum. | Only when likes, comments, saves and shares are all known. | The sum would be too low. |

For M5: check `scopes` (`None` means the platform didn't say), map `NO_ACCOUNT` to `no_youtube_channel` (YouTube) or a new
`no_instagram_account` (Instagram), `transient`
to `platform_unavailable`, and an `AUTH` or `REJECTED` error during the code exchange to "please try again". For M6:
Instagram genders are `F`/`M`/`U`, YouTube's are `female`/`male`; the dashboard needs one label for both.

#### Gemini Helium review of M4 (2026-12-23): verdict "needs-attention", 20 findings

From this milestone on, Gemini Helium (Antigravity CLI, read-only, on a copy without secrets) reviews in place of
Codex (owner's decision). Its input was cut off, so it did **not** see `test_provider_http.py`,
`test_youtube_provider.py` or the end of `test_metrics.py`. Claude checked each point; "reproduced" means a script
showed it. **Status: the owner approved the proposals on 2026-12-23; everything marked "Fix" is fixed, tests first.**

| # | Claude's severity | Finding | Checked | Proposal |
|---|---|---|---|---|
| R4 | high | Two broken posts are tolerated even if the account has only two: an empty snapshot replaces good numbers. | Reproduced | Fix: fail when more than a quarter of the posts are broken |
| R3 | high | After a server error a post is retried without `views`, so a Reel can be saved with its views missing. | Reproduced | Fix: use the reduced metrics only when Meta refuses the full set |
| R10 | medium | City shares jump (Delhi 100%) when the country breakdown is missing. | Reproduced | Fix: skip cities then |
| R1, R2, R5 | medium | Circuit breaker: state can expire during the test call; a permit from memory can close the shared breaker; an old success resets the in-memory count. | Reproduced | Fix: probe tokens, report to the store that issued the permit |
| R6 | medium | Sign-in and data calls share a breaker, so a used-up data quota also blocks token refresh. | By reading | Fix: separate breakers |
| R7 | medium | Both platforms share 50 connections: a hanging Instagram can slow YouTube sign-in. | By reading | Fix: one client per platform |
| R13 | medium | A half-configured platform disappears without a message; redirect URIs may be http in production. | Reproduced | Fix **differently**: log it in development, refuse in production. The proposed "all or none" would stop the backend from starting today, because `IG_REDIRECT_URI` is set while the Instagram keys are pending |
| R12, R15, R16, R19, R20 | low | Missing shares counted as 0; `Infinity` accepted; empty scopes read as unknown; missing privacy status read as public; `Retry-After: 0` skips the wait and absurd durations crash. | Reproduced | Fix |
| R14 | low | Test gaps matching the above. | By reading | Fix with each item |
| R11 | low | Configuration errors in demographics "swallowed". | Partly wrong: `provider_call_failed` is logged | Log `misconfigured` as an error |
| R8 | low | A second cancellation can leave the test call locked. | By reading | Leave: it frees itself after 75 s |
| R9 | low | HTTP 429 never opens the breaker. | By design | Leave: per creator, and the M6 quota budget covers the app-wide limit |
| R17, R18 | low | Old `IGTV` posts; Meta's wording for a wrong secret. | Guesses, can't be checked yet | Check with the Instagram keys |
| R20b | low | `RedisCircuit` (M3) lets many callers try at once after its pause. | By reading | Leave for the M3 review |

#### Second look by Gemini Helium (2026-12-23): 12 findings on the fixes

This time it saw all the provider code and the test files it had missed. Verdict "needs-attention"; 11 points were
real and are fixed, tests first. It has not seen these last fixes (weekly allowance: 19% left, resets 2026-12-25).

| Finding | Outcome |
|---|---|
| Posts that Meta refuses made room for more broken ones, so an almost empty snapshot could still be saved. | Fixed: the quarter is counted over posts that aren't refused |
| A maintenance page (HTTP 200, HTML) counted as one broken post. | Fixed: it fails the sync |
| Calls went on after too many posts were broken. | Fixed: the rest are cancelled |
| Congestion on a retry hid the platform's own 503 from the circuit breaker. | Fixed |
| Endless `Retry-After` digits became infinity; report rows without a name gave a "None" group; an overflowing total gave 0% for all; `https://` without a host was accepted. | Fixed |
| Four tests could pass with wrong code. | Fixed |
| "A success should reset the failure count only if no failure happened since it started." | **Rejected.** Simulated at 100 calls a second with 2% ordinary errors, this opens the breaker for a healthy platform 12 times in 10 minutes, against 0 now. In a real outage successes stop, so the count isn't reset for long |

### Unified login for Instagram (2026-12-24, owner approved): not yet reviewed

Meta offers our new app only "API setup with Unified login"; "Instagram API with Instagram Login", which the spec was
written for, is closed to new apps. M4's sign-in half was rewritten, tests first. Posts, insights and audience code
stayed the same apart from the address. Spec section 10.1 describes the new login.

| # | Decision | Why |
|---|---|---|
| U1 | Ask only for `instagram_basic` and `instagram_manage_insights`. Meta's default configuration also asks for messages, so ours is made by hand. | The privacy policy promises read-only access and no DMs, and each permission has to be justified in App Review. |
| U2 | Tokens that never expire, and no renewal code. | Renewing needs `business_management` (control over the creator's whole portfolio). Reconnecting is the fallback. |
| U3 | `list_accounts` for both platforms; `fetch_profile` takes the account id. | One Instagram sign-in can share several accounts, so M5 needs a "which account?" step. A YouTube answer for a different channel is refused. |
| U4 | Every data call carries `appsecret_proof`. | With "Require App Secret" switched on in Meta's dashboard, a stolen token is useless without our secret. |
| U5 | The app secret is sent in the body of the code exchange, not in the address as in Meta's examples. | Addresses end up in logs. Checked live: Meta reads the body. |
| U6 | `prompt=login`. | Otherwise someone already logged in to Facebook never sees the Instagram option. |
| U7 | The "Professional account" gate (D1) needs no check of its own. | Personal accounts can't be shared. M5 must explain this when no account comes back. |

**Checked:** Meta's real servers with made-up values (login address, code exchange, error answers). **Not verified,
needs the keys and a configuration:** a real sign-in; that a configuration without the messages permission can be
used for Unified login; that `expires_in` is missing for a "Never" token; subcode `33` when access is withdrawn.

For M5: the "which account?" step; anyone with access to a creator's portfolio could sign in as that creator, which
makes the optional 2FA more valuable. For M6: Meta's deletion callback names a *person*, which may not match an
Instagram account: test it with the test app, and treat error 190 as withdrawn access as well.

## M5: sign-in, creator accounts, two-factor authentication

Design, review answers and what is still untested: [M5-DESIGN.md](M5-DESIGN.md).

## M6: background sync, stats, leaving, private media kit

Design, review answers and what only the real Meta app can answer: [M6-DESIGN.md](M6-DESIGN.md). It replaces spec section 11
and parts of F7 and F8 above:

| # | Instead of | Built | Why |
|---|---|---|---|
| W1 | ARQ and its Redis queue | Our own loop, `python -m app.worker`, on the schedule in Postgres | ARQ is in maintenance only and can't be installed beside our Redis client. The durable schedule did the hard part already |
| W2 | An hourly cron that queues accounts | Every worker claims due accounts every 5 seconds | New creators see numbers within seconds |
| W3 | At most 3 retries | 5 min, 15 min, 1 h, then every 4 h; access refused twice means `needs_reconnect` | Outages last longer than 3 tries; a single refusal can be the platform's mistake |
| W4 | `raw` platform answers in `metric_snapshots` | Left empty | Nothing reads them, and YouTube's 30-day rule would apply |
| W5 | Disconnecting keeps the history | Erased after 6 days, unless connected again | Privacy policy, YouTube's rules |

## Creator dashboard (first part of M8)

Shivam's design (`origin/dashboard-ui-prototype`) on `/welcome/`, with M6's functions and only real data. Decisions:

| Topic | Decision |
|---|---|
| Two platforms | One account at a time; the switch shows only with two or more accounts. Never added together: people overlap, and a "view" means something else on each platform. |
| Posts | Table `account_posts`: the last 15 YouTube videos and 12 Instagram posts that M6 reads anyway, replaced at each sync. The page says so; it is no all-time list. YouTube: "Most viewed videos" and "Top Shorts" (3 minutes or less, YouTube doesn't mark Shorts). Instagram: "Top Reels". |
| Views per month | Table `monthly_views`. YouTube gives past months at once. Instagram gives this month and the last, so it builds up. |
| Lifetime views | YouTube: the channel's total. Instagram has none, so "Views so far" since the first month we have. |
| Estimates | `app/modules/social/projection.py`: this month and the next at most, from at least 6 complete months in a row, always shown as an estimate with a range. Calculated when asked, never stored. For YouTube only with `YT_REPORTING_TERMS_ACCEPTED`. |
| Cities | Instagram: followers. YouTube: views, as a share of all views. **To check with a real channel.** |
| Not shown | Views by time of day (no platform tells us), public link (there is no public page yet), prices (the owner decides later how they are entered). |
| Pictures | Loaded from YouTube's and Instagram's own servers, so `.htaccess` allows those in `img-src`. Instagram's addresses expire; the page then shows an empty frame. |
| Release order | Migration 0004 and the API first, then the page. The old page works with the new API. |

Review by Gemini Helium (2026-12-28), 24 findings. Fixed: an unknown Instagram format broke the stats answer; city shares
were measured against only the top 25 countries; Instagram's months now start at midnight in California, like Meta's days;
NUL characters in names and titles; an Analytics API that isn't switched on is now logged; and in the page: late or
repeated answers, no accounts, filters carried over to another account, expired sessions, needless redrawing, keyboard
focus. Not changed: lock timeouts exist (`migrations/env.py`); the retention pages use the primary key; links are checked
by the API; reserving YouTube quota before the token refresh, a refused Analytics call counting as withdrawn access, and
emptying the page on `pagehide` are M6 decisions.
