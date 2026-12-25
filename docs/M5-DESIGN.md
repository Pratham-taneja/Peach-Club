# M5 design: sign-in, creator accounts and two-factor authentication

Approved by the owner on 2026-12-24, reviewed by Gemini Helium the same day (section 7). Overrides spec sections 7.4 to 7.6 where they differ. Differences are marked **≠ spec**.

## 1. Endpoints (all under `/api/v1`)

| Method and path | Needs | Purpose |
|---|---|---|
| GET `/creators/handles/{handle}/availability` | nothing; 30/min per IP | Is this handle free? |
| GET `/auth/{platform}/start` | nothing; 100/min per IP | `mode` = `signup`, `login` or `connect`. Redirects to Google or Meta |
| GET `/auth/{platform}/callback` | signed state cookie; 150/min per IP | Google or Meta sends the creator back here |
| GET `/auth/pending` | pending cookie | What is left to do: choose an account, or enter a code |
| DELETE `/auth/pending` | pending cookie, CSRF | Give up. Keeps the session of a creator who was connecting an account |
| POST `/auth/pending/account` | pending cookie, CSRF | Choose one of several shared Instagram accounts |
| POST `/auth/pending/two-factor` | pending cookie, CSRF | Enter the 6-digit or a recovery code |
| POST `/auth/logout` | CSRF | Deletes the session on the server and in the browser |
| GET, PATCH `/me` | session | Profile and connected accounts; change lanes. The handle can't change |
| POST `/me/two-factor/setup`, `/confirm`, `/disable`, `/recovery-codes` | session, CSRF | Turn 2FA on or off, replace recovery codes |

`/auth/pending*` allow 30/min per unfinished sign-in, and 300/min per IP. Limits per IP are high because a whole mobile
network, or everyone at an event, can share one address. Guessing codes has its own, much lower limit per creator (section 4).

`start` and `callback` are page visits, so every failure is a redirect to a page that explains it, never JSON:
`/login/?error=<code>`, or `/welcome/?error=<code>` for someone who was connecting an account. If the attempt itself can't be
read any more, the state cookie still says which, as long as our signature on it is valid.

## 2. Cookies

| Cookie | Holds | Lasts |
|---|---|---|
| `__Host-pc_session` | random token; Redis has only its SHA-256 | 30 days, renewed at most once a day while used; **90 days in total** |
| `__Host-pc_oauth` | signed state of one sign-in attempt | 10 minutes |
| `__Host-pc_pending` | random token for an unfinished sign-in; the rest is encrypted in Redis | 5 minutes |

- All are `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, no `Domain`. `__Host-` makes browsers refuse a cookie planted
  by another subdomain. Local development has no HTTPS, so names there have no prefix.
- **≠ spec:** renewed daily, not at half-life. Safari may cut a cookie to 7 days when the site and API are on
  different networks, as ours are. With daily renewal, a creator who visits weekly stays logged in.

## 3. Sign-in

1. `start` checks the kill switches. `signup` and `connect` must come from a click on our own site (`Sec-Fetch-Site`
   and the referrer, since `same-site` also covers other subdomains), so a link elsewhere can't pick a handle or accept the Terms for someone. For `signup` also the handle, 1 to 3 lanes and `accept_terms=1` ("I'm 18 or older and
   agree to the Terms and Privacy Policy"). It signs `{state, platform, mode, handle, lanes, terms, session hash}`
   into the cookie. YouTube also gets a PKCE challenge; the verifier is `HMAC(SECRET_KEY, state)`, so it is never stored.
2. `callback` always deletes the state cookie, verifies it, and checks the kill switches again. It then exchanges the code, checks
   granted scopes (if the platform reports them), and lists the accounts. All platform calls together get 20 s. **No
   database connection is held during them.**
3. Several Instagram accounts: in `login`, if all known ones belong to one creator, use that. Otherwise ask.
4. Find the social account and decide:

| | `login` | `signup` | `connect` |
|---|---|---|---|
| Known, active or needs reconnecting | log in | log in, "you already have @x" | own: refresh tokens; other's: `account_linked_elsewhere` |
| Known, but its owner disconnected it (`revoked`) | `no_account` | `account_linked_elsewhere` | own: reactivate; other's: `account_linked_elsewhere` |
| Unknown | `no_account` | check eligibility, then create creator + account in one transaction | check eligibility, then add it |

   A disconnected account can't log in (**≠ spec**): a creator may have disconnected it because it was stolen.
5. If the creator has 2FA on, nothing is saved and no session exists yet: the encrypted result waits in Redis for the code.
6. Delete any old session, create a new one. `connect` keeps the current session.

- **Connecting an account needs a log-in less than 15 minutes old**, since it adds a new way to log in. Otherwise a stolen
  session could be made permanent. Turning 2FA on needs the same, or a thief could lock the creator out.
- `connect` is bound to the session that started it, keeps that session, and asks for no 2FA code: the session is recent
  and was made after any code was entered.
- The second step (choosing an account, entering a code) looks everything up again: kill switches, account status, 2FA.
- 2FA turned on *during* a log-in: the log-in checks once more after creating its session, and deletes it if so.
- **Returning YouTube creators** choose their Google account but skip the consent page. Google then sends no refresh token, so the
  stored one is kept. If there is no working one, consent is asked once.
- The tokens of a refused creator are forgotten, not revoked: revoking ends *all* our access to that Google account,
  including another channel that is already connected.
- Logging out clears all three cookies, also while Redis is down, and forgets an unfinished sign-in.
- Two requests racing for one handle or account: the database's unique constraints decide.

## 4. Two-factor authentication (optional)

- TOTP (RFC 6238): SHA-1, 6 digits, 30 s, one step of clock drift either way. Standard library only.
- **Setup:** a 160-bit secret is encrypted in Redis for 10 minutes, bound to the session. Only a correct code saves it to
  the database (encrypted with the token cipher) and shows 10 recovery codes, once. All other sessions are logged out.
- **Each code works once:** the last used time step is stored, and moved forward in one conditional `UPDATE`.
- **Recovery codes:** 80 random bits each, stored as SHA-256 of creator id + code, removed when used by one conditional `UPDATE`.
- **Guess limits per creator:** 6-digit codes 5 per 15 minutes and 20 per day; recovery codes 10 per 15 minutes, separately, so
  a creator who used up the guesses can still get in.
- Turning 2FA off and replacing recovery codes need a code. M6 will ask for one to disconnect or delete an account.
- Lost phone *and* recovery codes: an operator removes it after checking who is asking (README).

## 5. Database (migration 0002, additions only)

- `creators.terms_accepted_at`, `creators.terms_version` (nullable). Accepting includes being 18 or older.
- Table `creator_two_factor`: `creator_id` (key), `secret_enc`, `last_used_step`, `recovery_code_hashes`, timestamps.

## 6. When something is down

| Down | Result |
|---|---|
| Redis | No new log-ins (`service_unavailable`); logged-in creators are asked to try again (503); never a 500. Sessions are still there afterwards |
| Postgres | `service_unavailable`; nothing half-saved, because sign-up is one transaction |
| Google or Meta | `platform_unavailable`; the other platform keeps working |
| API | The login page says so within 8 s (plan F1) and doesn't send anyone into a broken flow |

## 7. Design review (Gemini Helium, 2026-12-24)

Twelve findings on the design; the code itself still has to be reviewed.

| Finding | Answer |
|---|---|
| Sign-up could be started by a link on another site | **Accepted**: section 3, step 1 |
| A log-in racing with "turn 2FA on" could keep a session without a code | **Accepted**, with a second look instead of the proposed per-creator counter |
| The second step must check everything again | **Accepted**: kill switches added; the rest was already so |
| Revoking Google access can break another channel | **Accepted**: no revoking |
| Logging out must clear an unfinished sign-in | **Accepted** |
| `connect` and 2FA were ambiguous | **Accepted**: now stated |
| Overwriting 2FA; separate guess limits; revoked accounts; which codes `disable` takes | Already built the safe way, and tested |
| Instagram doesn't report which permissions were granted | **Open**: check with the real app whether a creator can untick them; if so, ask `debug_token` |
| Two log-ins from one waiting sign-in; a recovery code lost if Redis fails in that moment | **Declined**: each needs its own valid code; ten codes and an operator reset remain |
| Log out other devices when 2FA is turned off | **Declined**: turning it off needs a code already |

### Code review, first part (2026-12-24)

Helium read `oauth.py`, `two_factor.py` and `accounts.py` (all its weekly allowance had room for): one finding, no way
around the log-in or 2FA. The rest followed a day later, below.

| Finding | Answer |
|---|---|
| Helium: choosing between several YouTube channels can crash (`ConsentNeededError`) | **Can't happen**: Google returns the one channel the creator picked, and Instagram never needs that step. To be handled if a platform ever does both |
| Claude: with Redis down, JSON endpoints answered 500 | **Fixed**: 503 `service_unavailable` |
| Claude: "Start over" while connecting a second account logged the creator out | **Fixed**: `DELETE /auth/pending` |

### Code review, the rest (2026-12-25)

Helium read the router, cookies and sessions, creators module, migration, connectors and pages: 24 findings, none of high
severity. 17 were real and are fixed (some share a row); for the backend each with a test that failed first.

| Finding | Answer |
|---|---|
| Limits per IP lock out creators who share an address | **Fixed**: higher limits per IP, and one per unfinished sign-in |
| Another subdomain could start a sign-up or connect | **Fixed**: `same-site` also needs our referrer. The CDN has to pass `Referer` on |
| Redis down: 401 "log in again", which needs Redis too | **Fixed**: 503 (plan F4 changed) |
| An early failure while connecting led to the login page | **Fixed**, for sign-ups too: they get their form back |
| Ended sessions stayed listed per creator for ever | **Fixed**: each log-in removes them |
| Logging out: one failed deletion skipped the other | **Fixed** |
| Meta code 102 (session ended) and 1 (temporary) misread | **Fixed**, as in Meta's error table. A wrong app secret also has code 1 and still counts as our mistake |
| One post's temporary error, sent as HTTP 400, failed the whole sync | **Fixed**: counts as one broken post |
| Equal `Retry-After` made workers retry in step | **Fixed**: jitter on top |
| 3 s was short for the first request on a slow phone | **Fixed**: 8 s. "Opens soon" stays until the API is live (launch checklist) |
| Back button after logging out could show recovery codes | **Fixed**: the page is emptied when left |
| The setup key and codes stayed in the page after use | **Fixed**: removed when done, cancelled or closed |
| Buttons worked again too early after choosing an account | **Fixed** |
| Error pages that aren't JSON read as "you're offline" | **Fixed** where readable. Usually the browser hides them, so the text no longer blames the connection only |
| Sign-in buttons were usable while the second step loaded; `?step=` stayed | **Fixed** |
| Copy buttons: no clipboard in some in-app browsers; "Copied" could stay | **Fixed** |
| `confirm` reads the session cookie again | **No problem**: only the browser name and IP are taken from it |
| Migration 0002 has no `lock_timeout` | **Not so**: `migrations/env.py` sets 5 s for all |
| Instagram profile id isn't compared | **No problem**: we ask for that id, from Meta's own list |
| YouTube `insufficientPermissions` isn't "reconnect" | **No problem**: missing permissions are already refused at sign-in |
| YouTube audience asks for `channel==MINE` | **No problem**: a token covers one channel, and the profile check comes first |
| Instagram `expires_in: 0` read as "never" | **Intended**, and tested |
| "Wait 0 minutes" | **Can't happen**: our API always sends at least one second |

## 8. Not tried yet

- A real Meta sign-in: needs a public https address. A real YouTube sign-up worked on 2026-12-24, but its channel was empty,
  so real numbers are still unread. Creators outside our test users need Google's and Meta's approval first.
- Safari with the site and API on different networks: needs the live API.
- `welcome/` shows accounts, 2FA and log-out only. Stats come with M6 to M8. Sign-in stays closed to the public until M6's
  deletion exists.
