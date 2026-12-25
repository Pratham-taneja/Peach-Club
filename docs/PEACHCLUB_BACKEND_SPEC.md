# PeachClub Backend: Build Spec (Phase 1: Creator Side)

> **For Claude Code.** This document is the source of truth for building the PeachClub backend.
> Follow the decisions here. If something is missing or contradicts itself, **stop and ask** rather than guess.
> Build milestone by milestone (section 12). After each one, run the tests and the linter, then summarize what you built.

---

## 1. Product context

PeachClub is an influencer marketing platform for the **Indian market**. It's a two-sided marketplace:

- **Creators (influencers)** sign up, connect Instagram and/or YouTube, get a verified profile with real stats
  (followers, average views, engagement rate, audience demographics), and receive brand deals.
- **Brands** (later phase) subscribe, search creators by niche and audience, chat, and make deals.

Business model: **brands pay a subscription. Creators use a free tier plus an optional paid Pro plan.**

**Phase 1 (this spec) covers the creator side only:** sign-up and login through Instagram or YouTube, handle
claiming, category selection ("lanes"), connecting accounts, syncing stats, and the endpoints the creator
dashboard needs.

### Out of scope for Phase 1 (do not build)
Brands, search, chat, deals, payments, subscriptions/billing, AI matching, Snapchat, Kick, admin panel,
email/phone OTP (design for it, don't implement it; see section 13).

---

## 2. Tech stack (decided)

| Concern | Choice |
|---|---|
| Language | **Python 3.12** |
| Framework | **FastAPI** (async throughout) |
| Validation / schemas | **Pydantic v2**, settings with **pydantic-settings** |
| Database | **PostgreSQL 16** locally. Production: **Amazon Aurora PostgreSQL** (see section 9) |
| Database access | **SQLAlchemy 2.0 async** + **asyncpg** |
| Migrations | **Alembic** (async template) |
| HTTP client | **httpx** (async) |
| Background jobs | **ARQ** + **Redis 7** |
| Sessions | Server-side, stored in **Redis** |
| Token encryption | **cryptography** (AES-256-GCM); AWS KMS in production |
| AWS SDK | **boto3** (Secrets Manager, KMS). Import lazily, only when the AWS settings are present |
| Logging | **structlog**, JSON output, with redaction |
| Package manager | **uv** (`pyproject.toml` + `uv.lock`) |
| Lint / format / types | **ruff** (lint + format), **mypy** (strict on `app/`) |
| Tests | **pytest**, **pytest-asyncio**, **respx** (mock httpx), real Postgres + Redis via Docker Compose |
| Containers | **Docker** + **docker-compose** for local development |

Don't add dependencies beyond this list without asking first.

---

## 3. Architecture principles

1. **Modular monolith.** One deployable app, split into modules with clear boundaries. No microservices.
2. **REST API, versioned** under `/api/v1`. The same API will serve the mobile app (H2 next year).
3. **Contract-first.** FastAPI's OpenAPI output is the contract. Every endpoint has explicit Pydantic
   request/response models, a `summary`, `tags`, and documented error responses. The React frontend generates its
   client from `/api/v1/openapi.json`.
4. **Layers per module:** `router.py` (HTTP only) → `service.py` (business logic) → `models.py` (ORM) and
   `schemas.py` (Pydantic). Routers never touch the ORM directly. Services never touch `Request`/`Response`.
5. **Async everywhere.** No blocking I/O in request handlers. boto3 calls run in a thread pool
   (`anyio.to_thread.run_sync`) and only happen at startup or are cached.
6. **Configuration from the environment only.** Nothing environment-specific in code.
7. **Security by default** (section 8). When in doubt, choose the more secure option.

---

## 4. Project structure

```
peachclub-api/
├── app/
│   ├── main.py                    # create_app(): middleware, routers, exception handlers, lifespan
│   ├── core/
│   │   ├── config.py              # Settings (pydantic-settings)
│   │   ├── errors.py              # AppError + error codes + exception handlers
│   │   ├── security.py            # session tokens, CSRF check, signed OAuth state
│   │   ├── crypto.py              # TokenCipher interface, LocalKeyCipher, KmsEnvelopeCipher
│   │   ├── logging.py             # structlog setup + redaction processor
│   │   ├── rate_limit.py          # Redis rate-limit dependency
│   │   └── redis.py               # Redis connection pool
│   ├── db/
│   │   ├── base.py                # DeclarativeBase, naming conventions
│   │   ├── session.py             # async engine (TLS-aware), session dependency
│   │   └── aws.py                 # load DB credentials from Secrets Manager (optional)
│   ├── modules/
│   │   ├── auth/                  # OAuth start/callback, sessions, logout, Meta webhooks
│   │   │   ├── router.py  service.py  schemas.py  deps.py (current_creator)
│   │   ├── creators/              # handles, lanes, /me
│   │   │   ├── router.py  service.py  schemas.py  models.py
│   │   └── social/                # connected accounts, stats, syncing
│   │       ├── router.py  service.py  schemas.py  models.py
│   │       ├── providers/
│   │       │   ├── base.py        # SocialProvider protocol + shared dataclasses
│   │       │   ├── instagram.py
│   │       │   └── youtube.py
│   │       └── metrics.py         # pure functions: mean/median/ER/percentages
│   └── workers/
│       ├── main.py                # ARQ WorkerSettings, cron jobs
│       └── tasks.py               # sync_account, sync_all_due
├── migrations/                    # Alembic (env.py configured for async + app metadata)
├── tests/
│   ├── conftest.py
│   ├── fixtures/                  # recorded/fake JSON responses for Instagram and YouTube
│   ├── unit/                      # metrics, crypto, providers (respx-mocked)
│   └── integration/               # API flows against real Postgres/Redis
├── docker-compose.yml             # api, worker, postgres:16, redis:7
├── Dockerfile                     # multi-stage, non-root user, uv
├── .env.example
├── pyproject.toml
├── alembic.ini
├── CLAUDE.md                      # short working rules (copy section 14 here)
└── README.md                      # setup, run, test, deploy notes
```

---

## 5. Database schema

Use SQLAlchemy models plus an Alembic migration that produces exactly this. Postgres extensions: `pgcrypto`, `citext`.
All timestamps are `timestamptz` and stored in UTC.

### `creators`
| column | type | notes |
|---|---|---|
| id | uuid pk | `gen_random_uuid()` |
| handle | citext unique not null | public URL: `peach.club/@handle` |
| lanes | text[] not null default `{}` | 1–3 values from the allowed list (section 7.3) |
| email | citext unique null | recovery login (OTP comes later) |
| phone | text unique null | E.164 format |
| status | text not null default `'active'` | check in (`active`, `suspended`, `deleted`) |
| created_at / updated_at | timestamptz | |

### `social_accounts`
| column | type | notes |
|---|---|---|
| id | uuid pk | |
| creator_id | uuid fk → creators, on delete cascade | indexed |
| platform | text not null | check in (`instagram`, `youtube`) |
| platform_user_id | text not null | IG account id / YT channel id |
| username, display_name, avatar_url | text null | |
| access_token_enc | text not null | **always encrypted** (section 8.3) |
| refresh_token_enc | text null | YouTube only |
| token_expires_at | timestamptz null | |
| token_refreshed_at | timestamptz not null default now() | |
| scopes | text[] not null default `{}` | |
| status | text not null default `'active'` | check in (`active`, `needs_reconnect`, `revoked`) |
| last_synced_at | timestamptz null | |
| created_at / updated_at | timestamptz | |
| **unique** | (platform, platform_user_id) | the same account can't be claimed twice |

### `metric_snapshots` (append-only: one row per sync, which builds stats history)
| column | type | notes |
|---|---|---|
| id | bigserial pk | |
| social_account_id | uuid fk, on delete cascade | index on (social_account_id, captured_at desc) |
| captured_at | timestamptz not null default now() | |
| followers | integer null | null if hidden |
| content_count | integer null | |
| avg_views, median_views | numeric null | |
| er_by_followers | numeric null | fraction (0.05 = 5%) |
| er_by_reach | numeric null | Instagram only |
| er_by_views | numeric null | YouTube only |
| sample_size | integer not null | |
| by_format | jsonb not null default `{}` | IG: `REELS`/`FEED`. YT: `shorts`/`long` |
| raw | jsonb null | platform response, **with tokens stripped** |

### `audience_demographics` (append-only)
| column | type | notes |
|---|---|---|
| id | bigserial pk | |
| social_account_id | uuid fk, on delete cascade | index on (social_account_id, captured_at desc) |
| captured_at | timestamptz | |
| audience | text | check in (`followers`, `engaged`, `viewers`) |
| dimension | text | check in (`age`, `gender`, `country`, `city`, `age_gender`) |
| data | jsonb not null | `[{"key": "25-34", "value": 1234, "pct": 41.2}, ...]`, sorted by value desc |

---

## 6. API endpoints (Phase 1)

All endpoints are under `/api/v1`. JSON in and out. Errors use the format in section 7.1.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/health` | none | Liveness: `{"status":"ok"}` |
| GET | `/health/ready` | none | Readiness: checks DB + Redis |
| GET | `/creators/handles/{handle}/availability` | none, rate-limited | `{"handle": "...", "available": bool, "reason": null \| "invalid" \| "reserved" \| "taken"}` |
| GET | `/auth/{platform}/start` | optional | Starts OAuth. Query: `mode` (`signup` \| `login` \| `connect`); for `signup` also `handle` and `lanes` (comma-separated). Validates, then **302** to the platform |
| GET | `/auth/{platform}/callback` | none (state-checked) | OAuth return. **302** to the frontend (section 7.4) |
| POST | `/auth/logout` | session | Deletes the session, clears the cookie. 204 |
| GET | `/me` | session | Creator profile + connected accounts summary |
| PATCH | `/me` | session | Update `lanes` (1–3). The handle can't change in Phase 1 |
| GET | `/me/social-accounts` | session | List of connected accounts (no tokens, ever) |
| GET | `/me/social-accounts/{id}/stats` | session, must own it | Latest snapshot + latest demographics per (audience, dimension) + `last_synced_at` + `status` |
| GET | `/me/social-accounts/{id}/history` | session, must own it | Snapshots over time. Query: `days` (default 90, max 730) |
| POST | `/me/social-accounts/{id}/sync` | session, must own it | Queues a sync. **Rate limit: 1 per account per hour.** 202 |
| DELETE | `/me/social-accounts/{id}` | session, must own it | Disconnect: wipe the tokens, set `revoked`, keep history. Refuse if it's the creator's **only** account (`last_account`) |
| POST | `/webhooks/meta/deauthorize` | Meta `signed_request` | Mark the account `revoked`, wipe tokens |
| POST | `/webhooks/meta/data-deletion` | Meta `signed_request` | Delete that account's data; return `{"url": ".../deletion-status/{code}", "confirmation_code": code}` |
| GET | `/webhooks/meta/deletion-status/{code}` | none | Status page data for Meta's deletion flow |

`platform` is a path enum: `instagram` | `youtube`. Anything else returns 404.

**Meta `signed_request` verification:** the request is `base64url(sig).base64url(payload)`. Verify
`HMAC-SHA256(payload_part, IG_APP_SECRET)` against the signature using `hmac.compare_digest`. Reject on mismatch.

---

## 7. Behaviour details

### 7.1 Error format (every error, everywhere)
```json
{ "error": { "code": "handle_taken", "message": "That handle is already taken.", "details": null } }
```
- `AppError(code, message, status, details=None)` is raised from services and mapped to JSON by a handler.
- Pydantic validation errors are mapped to `code: "validation_error"` with field details.
- Unhandled exceptions become `500` with `code: "internal_error"`. Log the traceback; **never** send it to the client.
- Error codes are a `StrEnum` in `core/errors.py`, so the frontend gets them through OpenAPI.

Error codes needed: `validation_error`, `invalid_handle`, `handle_reserved`, `handle_taken`, `invalid_lanes`,
`not_authenticated`, `forbidden`, `not_found`, `rate_limited`, `access_denied`, `missing_permissions`,
`session_expired`, `state_mismatch`, `no_account`, `account_linked_elsewhere`, `no_youtube_channel`,
`not_professional_account`, `last_account`, `connect_failed`, `platform_unavailable`, `internal_error`.

### 7.2 Handle rules
- Regex: `^[a-z0-9](?:[a-z0-9-]{1,28}[a-z0-9])$` (3–30 characters, lowercase, digits and hyphens, no hyphen at either end).
  Lowercase the input before checking.
- Reserved list in config (at least): `admin, api, app, auth, login, signup, logout, support, help, peachclub,
  peach, brands, brand, creator, creators, settings, me, www, about, terms, privacy`.

### 7.3 Lanes
Allowed: `beauty, fashion, lifestyle, food, tech, fitness, comedy, travel`. 1–3 per creator, no duplicates.
Keep the list in config so it can grow without a migration.

### 7.4 OAuth flow (both platforms)

> **Built in M5 with changes:** cookies, redirects, 2FA and the "which account?" step are in
> [M5-DESIGN.md](M5-DESIGN.md), which overrides sections 7.4 to 7.6 where they differ.

**Start (`GET /auth/{platform}/start`)**
1. Validate `mode`.
   - `signup`: validate the handle (regex, reserved, not taken) and the lanes.
   - `connect`: requires a session.
   - `login`: needs nothing extra.
2. Generate `state = secrets.token_urlsafe(32)`. Store `{state, platform, mode, handle, lanes, creator_id?}` in a
   **signed, httpOnly cookie** `pc_oauth`: path `/api/v1/auth`, `SameSite=Lax`, `Secure` outside dev,
   10-minute max age. Sign it with `itsdangerous`-style HMAC using `SECRET_KEY`. Use the `hmac`/`hashlib` stdlib
   or `itsdangerous`; ask before adding `itsdangerous`.
3. 302 to the provider's authorize URL.

On a validation failure during `start`, **don't** return JSON. Redirect to
`{FRONTEND_URL}/creator-login?error=<code>` so the user sees a friendly message.

**Callback (`GET /auth/{platform}/callback`)**
1. Read the cookie and clear it. Constant-time compare `state` with the query `state`, and check the platform
   matches. Failure → `session_expired` / `state_mismatch`.
2. If the query has `error` (the user cancelled) → `access_denied`.
3. Exchange the code for tokens. Check the granted scopes include all required scopes (only when the platform
   reports scopes) → otherwise `missing_permissions`.
4. Fetch the profile (id, username, followers).
5. Look up `social_accounts` by (platform, platform_user_id):
   - **Exists:** that's a login. In `connect` mode, if it belongs to a different creator → `account_linked_elsewhere`.
     Update the tokens and set status to `active`.
   - **Doesn't exist + `login` mode** → `no_account`.
   - **Doesn't exist + `signup` mode:** in **one transaction**, insert the creator and the social account.
     A unique violation on the handle → `handle_taken`.
   - **Doesn't exist + `connect` mode:** insert the social account for the session's creator.
6. **Rotate the session** (delete the old one, create a new one; this prevents session fixation) and set the cookie.
7. Queue an ARQ `sync_account` job.
8. 302 to `{FRONTEND_URL}/creator/onboarding` (signup) or `{FRONTEND_URL}/creator/dashboard` (login/connect).
   On any error, 302 to `{FRONTEND_URL}/creator-login?error=<code>`.

### 7.5 Sessions
- Session token: `secrets.token_urlsafe(32)`. Redis stores **sha256(token)** → `{creator_id, created_at, user_agent, ip}`.
  The raw token only ever exists in the cookie (or, for mobile later, the `Authorization: Bearer` header).
- Cookie `pc_session`: httpOnly, `Secure` outside dev, `SameSite=Lax`, path `/`, 30-day sliding expiry
  (refresh the TTL when it's less than half used up).
- `current_creator` dependency: read the cookie **or** an `Authorization: Bearer` header (for the future mobile app),
  look it up in Redis, load the creator, and reject if the creator's `status != active`.
- Keep a Redis set of a creator's sessions so "log out everywhere" is possible later.

### 7.6 CSRF
Cookie sessions + `SameSite=Lax` protect cross-site POSTs only partly. For every **state-changing** method
(POST/PATCH/PUT/DELETE) authenticated by cookie, require the header `X-PeachClub-Client: web`, and reject if the
`Origin` header is present and not in `CORS_ORIGINS`. Bearer-token requests are exempt. Webhooks are exempt
(they're verified by signature).

---

## 8. Security requirements (non-negotiable)

### 8.1 General
- **Never log** tokens, auth codes, cookies, `Authorization` headers, email, phone, or full provider URLs
  (Instagram tokens travel in query strings). A structlog processor redacts keys matching
  `token|secret|password|authorization|cookie|code|email|phone` and strips query strings from logged URLs.
- **Never return** `access_token_enc`/`refresh_token_enc` in any response schema. Response models are explicit
  allow-lists.
- **Ownership checks:** every `/me/social-accounts/{id}` endpoint must load the account filtered by
  `creator_id = current_creator.id`. Return `not_found` (not `forbidden`) for accounts that belong to someone else,
  so nobody can probe which IDs exist.
- **Rate limits** (Redis fixed window, keyed by IP or creator):
  - handle availability: 30/min per IP
  - auth start: 100/min per IP (raised from 20 on 2026-12-25: one address can be a whole mobile network)
  - manual sync: 1/hour per account
  - default for authenticated endpoints: 120/min per creator
- **CORS:** explicit allow-list from `CORS_ORIGINS`, `allow_credentials=True`, never `*`.
- **Security headers middleware:** `Strict-Transport-Security` (outside dev), `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and a minimal
  `Content-Security-Policy` for JSON responses (`default-src 'none'; frame-ancestors 'none'`).
- **TrustedHostMiddleware** with `ALLOWED_HOSTS`.
- API docs (`/docs`, `/redoc`) are enabled only when `ENV != "production"`. `openapi.json` stays available in dev and staging.
- Dependencies pinned via `uv.lock`. Add `pip-audit` to CI.

### 8.2 Database
- The connection uses **TLS with certificate verification** whenever `DB_SSL_MODE=verify-full`. Build an
  `ssl.SSLContext` loaded with the AWS RDS CA bundle (`DB_SSL_ROOT_CERT` path) and pass it to asyncpg via
  `connect_args={"ssl": ctx}`.
- Credentials come from either `DATABASE_URL` (local dev) or **AWS Secrets Manager** (`DB_SECRET_ARN`), whose JSON
  holds `username, password, host, port, dbname`. Exactly one must be configured. Startup fails clearly otherwise.
- **Two database roles:**
  - `peachclub_migrator` (DDL) is used only by Alembic, via `MIGRATION_DATABASE_URL` / `MIGRATION_DB_SECRET_ARN`.
  - `peachclub_app` (DML only: SELECT/INSERT/UPDATE/DELETE) is used by the API and worker.
  - Include a SQL script `scripts/db_roles.sql` that creates both roles and grants these privileges.
- Pool settings in config (`pool_size`, `max_overflow`, `pool_pre_ping=True`, `pool_recycle=1800`).

### 8.3 Token encryption
- `TokenCipher` protocol: `encrypt(plaintext: str) -> str`, `decrypt(ciphertext: str) -> str`.
- Ciphertext format: `v1:<key_id>:<base64(nonce|tag|ciphertext)>` with AES-256-GCM. The version and key id are there
  so keys can be rotated: decrypt looks up the key by `key_id`.
- **LocalKeyCipher** (dev/test): keys from `TOKEN_ENC_KEYS` = JSON `{"k1": "<base64 32 bytes>"}` +
  `TOKEN_ENC_ACTIVE_KEY_ID`.
- **KmsEnvelopeCipher** (production): at startup, decrypt `TOKEN_DATA_KEYS_ENCRYPTED` (a JSON map of
  key_id → KMS-encrypted 32-byte data key) using KMS `Decrypt` once. Keep the plaintext data keys in memory only.
  Then it behaves exactly like LocalKeyCipher. Selected by `TOKEN_CIPHER=kms|local`.
- Startup refuses `TOKEN_CIPHER=local` when `ENV=production`.

### 8.4 Data minimisation
- Store only what the product uses. `raw` in snapshots must not contain tokens.
- Disconnecting an account wipes its tokens immediately.
- Meta deauthorize and data-deletion callbacks are implemented (required for Meta's App Review).

---

## 9. AWS / Aurora readiness (AWS setup is in progress: keep it pluggable)

The production database is **Amazon Aurora PostgreSQL** in **ap-south-1 (Mumbai)**. The AWS details aren't ready
yet, so:
- Develop and test against local Postgres 16 in Docker.
- Switching to Aurora must require **only environment changes**: `DB_SECRET_ARN` (or `DATABASE_URL`),
  `DB_SSL_MODE=verify-full`, `DB_SSL_ROOT_CERT=/app/certs/rds-global-bundle.pem`, and the migrator secret.
- The Dockerfile copies `certs/` if it exists. Document in the README how to download the RDS global CA bundle.
- Write a `docs/aws-checklist.md` for the human team with these items:
  - Aurora in **private subnets**, **publicly accessible = no**
  - Security group allows 5432 only from the API/worker security group
  - **Storage encryption with KMS** enabled at creation
  - `rds.force_ssl = 1` in the cluster parameter group
  - Automated backups (7+ days), point-in-time recovery, **deletion protection**
  - Secrets Manager with rotation for both DB roles
  - Separate dev/prod clusters
  - CloudTrail and database log exports on
  - Team access through SSM Session Manager / bastion, never a public port
  - Individual IAM users with MFA, no root usage
  - Redis via **ElastiCache** with in-transit encryption and AUTH enabled (`REDIS_URL` uses `rediss://`)

---

## 10. Social providers: exact API details

Put both providers behind a `SocialProvider` protocol:

```python
class SocialProvider(Protocol):
    platform: Platform
    required_scopes: list[str]
    def authorize_url(self, state: str) -> str: ...
    async def exchange_code(self, code: str) -> TokenSet: ...
    async def refresh(self, token_set: TokenSet) -> TokenSet: ...
    async def list_accounts(self, access_token: str) -> list[Account]: ...
    async def fetch_profile(self, access_token: str, account_id: str) -> Profile: ...
    async def fetch_content_stats(self, access_token: str, profile: Profile) -> ContentStats: ...
    async def fetch_demographics(self, access_token: str, profile: Profile) -> list[DemographicSet]: ...
```

Use one shared `httpx.AsyncClient` (timeout 15s, 2 retries with backoff on 5xx/429 only).
Map errors to a `ProviderError(auth_error: bool)`:
- Instagram: `auth_error=True` for HTTP 401 or Meta error code `190`, or when the account's profile is no longer visible
  to the token (code `100`, subcode `33`).
- Google: `auth_error=True` for HTTP 401 or `invalid_grant`.

### 10.1 Instagram: "Instagram API with Unified Login" (Professional accounts only)

> Changed 2026-12-24. Meta no longer lets new apps use "Instagram API with Instagram Login". Unified login is
> Facebook Login for Business with a saved **configuration** (`config_id`). Decisions: `PLAN.md` section 11,
> "Unified login".

- **Configuration** (Meta App Dashboard > Facebook Login for Business > Configurations): token type *System-user access
  token*, expiry *Never*, asset *Instagram accounts* only, permissions `instagram_basic` and
  `instagram_manage_insights` only. The creator needs a Meta business portfolio that holds the Instagram account.
- **App id and secret:** the *Meta* app's (App settings > Basic).
- **Authorize:** `https://www.facebook.com/{IG_GRAPH_VERSION}/dialog/oauth?client_id&config_id&redirect_uri&response_type=code&prompt=login&state`.
  No `scope`. `prompt=login` makes Meta always offer both Instagram and Facebook.
- **Exchange code:** `POST https://graph.facebook.com/{IG_GRAPH_VERSION}/oauth/access_token` (form: `client_id,
  client_secret, redirect_uri, code`), never repeated. Returns `access_token`; `expires_in` is missing when the token
  never expires, so `token_expires_at` is null. Granted permissions aren't listed.
- **No refresh.** Renewing would need `business_management`, which is far more access than we want. If a token expires
  or stops working, the creator reconnects.
- Base for data calls: `https://graph.facebook.com/{IG_GRAPH_VERSION}` (default `v27.0`, configurable). Send the token
  as `Authorization: Bearer`, plus `appsecret_proof = HMAC-SHA256(token, app secret)` in hex.
- **Accounts:** `GET /me/assigned_instagram_accounts?fields=id,username` (paged). `/me` is *not* the Instagram account.
  One sign-in can share several accounts with one token; the creator then picks one (M5). None → an error of its own.
- **Profile:** `GET /{user_id}?fields=id,username,name,profile_picture_url,followers_count,media_count`
  → `platform_user_id = id` (the same number the old login called `user_id`). There is no `account_type`: personal
  accounts can't be shared, so a shared account is a Professional one.
- **Content stats:**
  - `GET /{user_id}/media?fields=id,media_type,media_product_type,timestamp,like_count,comments_count,permalink&limit=30`
  - Skip posts newer than 24h. Take the latest 12.
  - Per post: `GET /{media_id}/insights?metric=views,reach,saved,shares,total_interactions`.
    **If that call fails (not an auth error), retry with `metric=reach,saved,total_interactions`.** If that also
    fails, skip the post (e.g. posts made before the account became Professional).
  - Insight values come as `values[0].value` **or** `total_value.value`; handle both.
  - Interactions = `total_interactions`, or if missing `like_count + comments_count + saved + shares`.
  - avg_views / median_views over posts that have `views`.
  - `er_by_followers = mean(interactions) / followers`
  - `er_by_reach = sum(interactions) / sum(reach)`
  - `by_format`: the same stats computed separately for `REELS` and `FEED`.
- **Demographics:** for `metric` in (`follower_demographics` → audience `followers`,
  `engaged_audience_demographics` → audience `engaged`) and `breakdown` in (`age`, `gender`, `country`, `city`):
  - `GET /{user_id}/insights?metric=<m>&period=lifetime&timeframe=this_month&breakdown=<b>&metric_type=total_value`
  - Parse `data[0].total_value.breakdowns[0].results[]`, where each result is `{dimension_values: [..], value}`.
    key = `"|".join(dimension_values)`.
  - Convert to percentages and sort descending.
  - **Non-auth errors are skipped**: accounts with fewer than 100 followers or engagements return nothing.
- Limits to respect: demographics show the top 45 entries per dimension and can lag up to 48h. Only organic data
  is included (ads aren't counted).

### 10.2 YouTube: Google OAuth + Data API v3 + Analytics API v2
- Scopes: `https://www.googleapis.com/auth/youtube.readonly`, `https://www.googleapis.com/auth/yt-analytics.readonly`.
- Authorize: `https://accounts.google.com/o/oauth2/v2/auth` with `client_id, redirect_uri, response_type=code,
  scope=<space-separated>, access_type=offline, prompt=consent, include_granted_scopes=true, state`.
- Token: `POST https://oauth2.googleapis.com/token` (`grant_type=authorization_code`). The response has
  `access_token`, `refresh_token`, `expires_in`, `scope` (space-separated).
- Refresh: same endpoint with `grant_type=refresh_token`, when **<2 minutes** remain.
- Send the token as `Authorization: Bearer` (never in a query string).
- **Profile:** `GET https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics,contentDetails&mine=true`
  - No items → `no_youtube_channel`.
  - `followers = subscriberCount`, or null if `hiddenSubscriberCount`.
  - `platform_user_id` = channel id. `username = snippet.customUrl`.
  - Keep `contentDetails.relatedPlaylists.uploads` for the next step.
- **Content stats:**
  - `GET /youtube/v3/playlistItems?part=contentDetails&playlistId=<uploads>&maxResults=30`
  - then `GET /youtube/v3/videos?part=snippet,statistics,contentDetails&id=<comma ids>`
  - Exclude live/upcoming videos (`liveBroadcastContent != "none"`) and videos newer than 3 days. Take the latest 15.
  - Parse the ISO-8601 duration. **Shorts heuristic: ≤180 seconds.** The API has no official flag, so document it
    as a heuristic.
  - `er_by_followers = mean(likes + comments) / subscribers`
  - `er_by_views = sum(likes + comments) / sum(views)`
  - `by_format`: `shorts`, `long`.
  - Quota cost is about 3 units per sync (the default daily quota is 10,000).
- **Demographics** (`https://youtubeanalytics.googleapis.com/v2/reports`, `ids=channel==MINE`, window = the 90 days
  ending 3 days ago):
  - `metrics=viewerPercentage&dimensions=ageGroup,gender` → rows `[ageGroup, gender, pct]`. Aggregate into
    `age` (strip the `age` prefix: `age18-24` → `18-24`), `gender`, and `age_gender`. Audience = `viewers`.
  - `metrics=views&dimensions=country&sort=-views&maxResults=25` → `country` with percentages.
  - Empty rows (a small channel) → store nothing for that dimension.

### 10.3 Metrics module
`app/modules/social/metrics.py` contains **pure functions only** (no I/O): `mean`, `median`,
`with_percentages(rows)`, `parse_iso8601_duration`, `summarize_instagram(posts, followers)`,
`summarize_youtube(videos, subscribers)`. These get thorough unit tests.

**Expected values for tests:**
- Instagram: followers = 10,000. Post A (Reel): views 20,000, reach 15,000, interactions 700. Post B (Feed): the views
  metric is unsupported, reach 5,000, interactions 300. A third post under 24h old is excluded.
  Result: avg_views = 20,000, sample_size = 2, er_by_followers = 0.05, er_by_reach = 0.05.
- YouTube: subscribers = 84,500. Video 1: 45s, 30,000 views, 900 likes, 100 comments. Video 2: 12m03s, 10,000 views,
  400 likes, 100 comments. Result: avg_views = 20,000. Shorts sample = 1. Shorts er_by_views = 1000/30000.

---

## 11. Background jobs (ARQ)

- `sync_account(account_id)`:
  1. Load the account (skip unless `active`). Get a valid access token, refreshing if needed (section 10).
  2. Fetch profile → content stats → demographics.
  3. In **one transaction**, insert the snapshot and demographics, and update username/avatar/`last_synced_at`.
  4. On `ProviderError(auth_error=True)`, set status to `needs_reconnect` and **don't** retry. Other errors are
     retried by ARQ (max 3, with backoff).
- `sync_all_due()` (cron, hourly): queue `sync_account` for active accounts whose `last_synced_at` is >24h ago.
  Spread them out (jitter) so we stay under the platforms' rate limits.
- ~~`refresh_expiring_tokens()`~~: not needed since Unified login (section 10.1). Instagram tokens don't expire, and Google's
  are refreshed when used.
- Use an ARQ job id like `sync:{account_id}` so the same account is never queued twice at once.

---

## 12. Milestones (build in this order)

1. **Skeleton:**
   - `pyproject.toml` (uv), `app/main.py` with `create_app()`, `core/config.py`, `core/errors.py`, `core/logging.py`,
     the security headers + CORS + TrustedHost middleware, and the health endpoints
   - Dockerfile, docker-compose (api, worker, postgres, redis), `.env.example`
   - ruff + mypy + pytest setup, plus a GitHub Actions CI workflow (lint, type-check, tests, pip-audit)
2. **Database:** `db/` (TLS-aware engine, Secrets Manager loader), models from section 5, the first Alembic
   migration, `scripts/db_roles.sql`, and `docs/aws-checklist.md`.
3. **Crypto + sessions + rate limiting:** `core/crypto.py` (both ciphers), Redis sessions, `current_creator`, the
   CSRF check, and the rate limiter. With tests.
4. **Providers:** `metrics.py` + the Instagram and YouTube providers, with respx-mocked tests using the fixtures
   and the expected values in section 10.3.
5. **Auth + creators module:** handle availability, OAuth start/callback (all three modes), logout, `GET/PATCH /me`.
   Integration tests for every branch in section 7.4.
6. **Social module + workers:** social-account endpoints, ARQ tasks and cron jobs, Meta webhooks.
7. **Docs:** the README (setup, environment variables, running, testing, generating the frontend client,
   Meta/Google app setup steps) and the OpenAPI review (every endpoint has a summary, tags, and error responses).

**Definition of done for each milestone:** `ruff check`, `ruff format --check`, `mypy app` and `pytest` all pass,
and `docker compose up` starts cleanly.

---

## 13. Environment variables (`.env.example`)

```
ENV=development                      # development | staging | production
APP_NAME=peachclub-api
SECRET_KEY=                          # 32+ random bytes, base64; signs the OAuth state cookie
FRONTEND_URL=http://localhost:5173
API_BASE_URL=http://localhost:8000
CORS_ORIGINS=http://localhost:5173,http://localhost:4173
ALLOWED_HOSTS=localhost,127.0.0.1

# Database: set DATABASE_URL (dev) OR DB_SECRET_ARN (AWS)
DATABASE_URL=postgresql+asyncpg://peachclub_app:dev@localhost:5432/peachclub
MIGRATION_DATABASE_URL=postgresql+asyncpg://peachclub_migrator:dev@localhost:5432/peachclub
DB_SECRET_ARN=
MIGRATION_DB_SECRET_ARN=
DB_SSL_MODE=disable                  # disable | verify-full
DB_SSL_ROOT_CERT=
AWS_REGION=ap-south-1

REDIS_URL=redis://localhost:6379/0

# Token encryption
TOKEN_CIPHER=local                   # local | kms
TOKEN_ENC_KEYS={"k1":"<base64-32-bytes>"}
TOKEN_ENC_ACTIVE_KEY_ID=k1
KMS_KEY_ID=
TOKEN_DATA_KEYS_ENCRYPTED=

# Instagram (Meta App Dashboard > Use cases > Instagram API > API setup with Unified login)
IG_APP_ID=                           # App settings > Basic > App ID (the Meta app's)
IG_APP_SECRET=                       # App settings > Basic > App secret
IG_CONFIG_ID=                        # Facebook Login for Business > Configurations. Not a secret
IG_REDIRECT_URI=https://<tunnel>/api/v1/auth/instagram/callback   # Meta requires HTTPS; use a tunnel in dev
IG_GRAPH_VERSION=v27.0

# YouTube (Google Cloud > OAuth client "Web application")
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
GOOGLE_REDIRECT_URI=http://localhost:8000/api/v1/auth/youtube/callback
```

### Open items (design for them; don't implement)
- **Recovery login with email/phone OTP** right after sign-up (provider not chosen yet). Keep the `email`/`phone`
  columns, and leave room in `auth/` for an `otp` sub-flow.
- **Snapchat** connector in Phase 2. The `SocialProvider` protocol must make adding it a new file, not a refactor.
- **Brands, deals, subscriptions, AI matching** in later phases. Don't create placeholder modules for them.

---

## 14. Working rules for Claude Code (also put these in `CLAUDE.md`)

1. Follow this spec. If anything is ambiguous, ask before building.
2. Work one milestone at a time. Finish with lint, types and tests passing, then summarize and wait.
3. **Never** commit secrets, `.env`, real tokens, or real creator data. Test fixtures use fake data only.
4. Never log or return tokens, codes, cookies, emails or phone numbers.
5. Every new endpoint needs Pydantic request/response models, error documentation, auth/ownership checks,
   a rate limit if it's public, and tests.
6. Every schema change goes through an Alembic migration. Never edit a migration that has already been applied.
7. Keep business logic in `service.py` and pure calculations in `metrics.py`. Routers stay thin.
8. Ask before adding a dependency that isn't listed in section 2.
9. Prefer clarity over cleverness. Two people maintain this codebase.

---

## 15. Frontend integration notes (for the React/Vite team)

- In development, proxy `/api` to the API so cookies are first-party:
  `server.proxy = { '/api': 'http://localhost:8000' }` (and the same for `preview`).
- Generate typed client code from `http://localhost:8000/api/v1/openapi.json` with `openapi-typescript` (or `orval`).
- Buttons: `window.location.assign('/api/v1/auth/instagram/start?mode=signup&handle=...&lanes=beauty,food')`.
  On the Log in tab use `mode=login`.
- All `fetch` calls use `credentials: 'include'` and send `X-PeachClub-Client: web` on POST/PATCH/DELETE.
- Errors come back to `/creator-login?error=<code>`. Map each code from section 7.1 to friendly text.
