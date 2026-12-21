# Peachclub Creator Login Portal — What Is Left

This folder (`creator-login-final/`) contains the finalized standalone **Creator Login & Sign Up** frontend (`index.html`, `styles.css`, `app.js`, `assets/`) paired with the wired OAuth & analytics backend (`peachclub-social-connect/`).

---

## Already Built & Wired
- **UI & Brand Parity:** Matches `peachclub-final/` (`Outfit` + `JetBrains Mono`, blush gradient, `pc-island` header, `.pc-seg` Log in / Sign up toggle, `peach.club/@handle` claim, `1–3` creator lane chips, hopping social orbs, interactive brand-deal toast, and live preview card).
- **Eligibility Messaging & Gates:**
  - Frontend strip requires **Min. 1,000 IG followers (Pro)** or **Min. 2,000 YT subscribers**.
  - `peachclub-social-connect/src/routes/connect.js` enforces `BUSINESS` / `MEDIA_CREATOR` / `CREATOR` + `1,000+` IG followers and public `2,000+` YT subscribers during OAuth callback.
- **Same-Origin Wiring:**
  - `peachclub-social-connect/src/server.js` serves this folder at `/creator-login/` and `peachclub-final/` at `/peachclub-final/` on `:3000` so `pc_oauth` and session cookies stay same-origin.
  - `app.js` checks `GET /api/connect/status`, runs debounced `GET /api/connect/handles/:handle/available` checks, maps all 15 `?error=<code>` redirect parameters, and starts OAuth via `GET /api/connect/:platform/start`.

---

## What Is Left Before Live Testing

### 1. Start PostgreSQL & Apply Schema
Postgres (`5432`) is not running and the database has not been created yet:
```bash
# Start Postgres (e.g. brew services start postgresql@16), then:
createdb peachclub
psql peachclub -f peachclub-social-connect/schema.sql
```

### 2. Install Backend Dependencies & Configure `.env`
`node_modules/` and `.env` do not exist in `peachclub-social-connect/` yet:
```bash
cd peachclub-social-connect
npm install
cp .env.example .env
```
Fill these values in `peachclub-social-connect/.env`:
- `DATABASE_URL` (`postgres://postgres:postgres@localhost:5432/peachclub`)
- `FRONTEND_URL` (`http://localhost:3000` for local dev, or your HTTPS tunnel URL)
- `SESSION_SECRET`, `COOKIE_SECRET`, and 32-byte base64 `TOKEN_ENC_KEY` (generate via `node -e "console.log(require('crypto').randomBytes(32).toString('base64'))"`)

### 3. Configure Instagram & YouTube OAuth Apps
- **Instagram (Meta App Dashboard → Business → Instagram API with Instagram login):**
  - Fill `IG_APP_ID` and `IG_APP_SECRET`.
  - Meta requires HTTPS for `IG_REDIRECT_URI` — run `cloudflared tunnel --url http://localhost:3000` and set `IG_REDIRECT_URI=https://<your-tunnel>/api/connect/instagram/callback`.
  - Add your test IG accounts under **App roles → Instagram testers** (and accept in IG Settings).
  - For public launch: complete **Business verification**, **App Review** (`instagram_business_basic`, `instagram_business_manage_insights`), and set Deauthorize / Data deletion callback URLs.
- **YouTube (Google Cloud Console):**
  - Enable **YouTube Data API v3** and **YouTube Analytics API**.
  - Add scopes `youtube.readonly` and `yt-analytics.readonly` on the OAuth consent screen.
  - Create a **Web application** OAuth client, fill `GOOGLE_CLIENT_ID` & `GOOGLE_CLIENT_SECRET`, and set `GOOGLE_REDIRECT_URI=http://localhost:3000/api/connect/youtube/callback`.
  - Add test users while in Testing, and submit Google app verification before public launch (testing refresh tokens expire after 7 days).

### 4. Build or Connect Post-Auth Pages
`peachclub-social-connect/src/routes/connect.js` currently redirects after OAuth success to:
- `/creator/onboarding` (after `signup`)
- `/creator/dashboard` (after `login` or `connect`)

These routes do not exist inside `creator-login-final/` yet (a separate Next.js prototype lives in `../creator-portal/` with `/onboarding` and `/dashboard`). Either:
- Build/serve `/creator/onboarding` and `/creator/dashboard` from `server.js` (plus API endpoints to read the synced `metric_snapshots` and `audience_demographics`), **or**
- Update `next` in `connect.js` and `FRONTEND_URL` to route into `creator-portal/`.

### 5. Wire the Landing Page `Sign In` Button
- `../peachclub-final/index.html` still has a static `<button type="button" class="pc-btn pc-btn--subtle">Sign In</button>` in the top pill navbar. Link it to `/creator-login/` (or your deployed portal URL) when ready to connect both pages.

### 6. Run End-to-End Live Verification on `:3000`
Not yet tested against a live server/DB:
- Run `npm run dev` in `peachclub-social-connect/` and test `http://localhost:3000/creator-login/` with real Instagram & YouTube OAuth logins, handle collision (`409` / `handle_taken`), below-threshold redirects (`below_ig_threshold`, `below_yt_threshold`, `ig_not_professional`), and background `syncAccount()` writes to Postgres.

---

## Optional Polish & Production Hardening
- **Mobile orb hop clearance (`390×844`):** In `styles.css` (`@media (max-width: 920px)`), `.pc-orb-1` (`top: 14px`) clips ~10–15% against the top edge of `.pc-stage-card` at the peak of its hop animation; increase `.pc-orb-1` / `.pc-orb-2` `top` to ~`24px` and `.pc-stage-card` top padding to `78px`.
- **Production backend checklist (from `peachclub-social-connect/README.md`):**
  - Replace in-memory `express-session` with Postgres (`connect-pg-simple`) or Redis.
  - Move `syncAccount()` into a retryable background job queue (BullMQ or `pg-boss`) with daily scheduled syncs.
  - Add rate limiting on `/api/connect/*` and `/api/connect/handles/:handle/available`.
  - Add post-signup recovery login (email or phone OTP) in case a social token is revoked.
