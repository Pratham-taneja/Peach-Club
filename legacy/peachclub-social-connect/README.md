# PeachClub: Instagram + YouTube connect (backend)

> **DO NOT DEPLOY.** Reference only, superseded by `backend/`. See `../README.md`. Do not register the Deauthorize /
> Data deletion callback URLs below against this service: it does not implement them.

Backend for the **Sign up with Instagram** and **Sign up with YouTube** buttons. It gets each creator's
account ID, followers/subscribers, average views, engagement rate and audience demographics.

## How the flow works

```
[Sign up with Instagram]
   -> GET /api/connect/instagram/start?mode=signup&handle=priya&lanes=beauty,food
        validates handle + lanes, saves them with a random `state` in a signed cookie,
        redirects to instagram.com
   -> creator logs in and approves the permissions on Instagram
   -> GET /api/connect/instagram/callback?code=...&state=...
        checks state (stops forged requests), swaps code for a 60-day token,
        reads profile (id, username, followers), creates the creator + social account,
        encrypts the token, starts the session, redirects to /creator/onboarding
   -> background sync: last 12 posts + insights -> avg views, ER; demographics
```
YouTube is the same, using Google OAuth. Modes: `signup`, `login`, `connect` (adding a second platform from the dashboard).

## What you get per platform

| Data | Instagram | YouTube |
|---|---|---|
| Account ID | `user_id` | channel `id` |
| Followers | `followers_count` | `subscriberCount` (null if the creator hides it) |
| Avg / median views | `views` insight on the last 12 posts older than 24h | `viewCount` on the last 15 uploads older than 3 days |
| Engagement rate | interactions / followers, and interactions / reach | (likes + comments) / subscribers, and / views |
| Split by format | Reels vs Feed | Shorts vs long (<=180s heuristic; the API has no "is Short" flag) |
| Demographics | age, gender, country, city for **followers** and **engaged audience** (needs 100+ followers / engagements) | age, gender, age×gender, country for **viewers** (signed-in viewers, last 90 days) |

## Setup

### 1. Database
```
createdb peachclub && psql peachclub -f schema.sql
cp .env.example .env   # fill in the values
npm install && npm run dev
```

### 2. Instagram (Meta)
1. developers.facebook.com → Create app → type **Business** → add the **Instagram** product →
   "API setup with Instagram login".
2. Copy the **Instagram app ID / secret** (not the Facebook app ID) into `IG_APP_ID` / `IG_APP_SECRET`.
3. Business login settings → **OAuth redirect URI** = your `IG_REDIRECT_URI`. Meta only accepts HTTPS, so for local
   dev run a tunnel: `cloudflared tunnel --url http://localhost:3000` and use that URL.
4. While the app is in development, only Instagram accounts added under **App roles → Instagram testers**
   (and accepted in Instagram settings) can connect.
5. To go live: **Business verification** + **App Review** for Advanced Access to `instagram_business_basic` and
   `instagram_business_manage_insights`. Also set the **Deauthorize** and **Data deletion request** callback URLs
   (required for review). Start this early: it can take weeks.

### 3. YouTube (Google)
1. console.cloud.google.com → new project → enable **YouTube Data API v3** and **YouTube Analytics API**.
2. OAuth consent screen → External → add the scopes `youtube.readonly` and `yt-analytics.readonly`.
3. Credentials → OAuth client ID → **Web application** → authorized redirect URI = `GOOGLE_REDIRECT_URI`
   (Google allows `http://localhost` for dev).
4. Gotchas while the consent screen is in **Testing**: only listed test users can sign in, and **refresh tokens expire
   after 7 days**. Publish the app and complete Google's verification (these are sensitive scopes) before launch.
5. Quota: 10,000 units/day by default. One full sync costs about 3 units, so this is fine at launch.

### 4. Frontend (your Vite app)
Proxy `/api` to the backend so cookies stay on one origin:
```js
// vite.config.js
export default { server: { proxy: { '/api': 'http://localhost:3000' } },
                 preview: { proxy: { '/api': 'http://localhost:3000' } } };
```
Wire the buttons:
```js
// Live handle check while typing
const { available } = await fetch(`/api/connect/handles/${handle}/available`).then(r => r.json());

// "Sign up with Instagram" / "Sign up with YouTube"
function connect(platform) {
  const p = new URLSearchParams({ mode: 'signup', handle, lanes: selectedLanes.join(',') });
  window.location.assign(`/api/connect/${platform}/start?${p}`);
}
// On the Log in tab use mode=login (no handle/lanes needed)
```
Errors come back as `/creator-login?error=<code>`. Show friendly text for:
`access_denied`, `missing_permissions`, `handle_taken`, `invalid_handle`, `invalid_lanes`, `no_account`,
`account_linked_elsewhere`, `no_youtube_channel`, `session_expired`, `connect_failed`.

## Before production
- **Session store:** swap express-session's memory store for Postgres (`connect-pg-simple`) or Redis.
- **Background jobs:** replace the fire-and-forget `syncAccount()` with a queue (BullMQ or pg-boss) and a daily
  scheduled sync per account, with retries and backoff.
- **Secrets:** keep `TOKEN_ENC_KEY` in a secrets manager. Never log tokens or full API URLs (tokens are in query strings).
- **Rate limiting** on `/api/connect/*` and the handle checker.
- **Recovery login:** right after sign-up, ask for email or phone (OTP). If a creator's Instagram token is revoked
  or the account is lost, that's how they get back into PeachClub.
