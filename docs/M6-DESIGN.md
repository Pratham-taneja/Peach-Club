# M6 design: stats, background syncing, disconnecting and deletion

**Draft of 2026-12-25, reviewed by Gemini Helium the same day (section 12). Not approved yet; nothing here is built.** Overrides spec sections 6 and 11 where they differ.
Differences are marked **≠ spec**. Decisions for the owner are in section 9.

## 1. Endpoints (all under `/api/v1`)

| Method and path | Needs | Purpose |
|---|---|---|
| GET `/me/social-accounts` | session | Connected accounts, each with its latest headline numbers. One call fills the media kit's top part |
| GET `/me/social-accounts/{id}/stats` | session | Latest snapshot, latest audience breakdowns, sync state |
| GET `/me/social-accounts/{id}/history?days=90` | session | One point per day, oldest first. `days` 1 to 730 |
| POST `/me/social-accounts/{id}/sync` | session, CSRF | "Update now". Instagram once an hour, YouTube once in 6 hours, per account. 202 |
| POST `/me/social-accounts/{id}/disconnect` | session, CSRF, recent log-in, 2FA code if on | Stop using the account. **≠ spec:** POST, because a DELETE with a body (the code) isn't reliable |
| POST `/me/delete` | the same, plus the typed handle | Delete the whole creator account |
| POST `/webhooks/meta/deauthorize` | Meta's signature | Meta tells us someone removed PeachClub |
| POST `/webhooks/meta/data-deletion` | Meta's signature | Same, plus "delete the data". Answers `{url, confirmation_code}` |
| GET `/webhooks/meta/deletion-status/{code}` | the code; 30/min per IP | `received` or `done`, and the date. Nothing else |

Logged-in endpoints share the existing limit of 120/min per creator.

## 2. The worker

**≠ spec: no ARQ.** ARQ is in maintenance-only mode and needs `redis` below 6; we run 8.2.1. We also don't need it: the
queue is already in Postgres (plan F8), so ARQ would only pass on ids. The worker is a small loop of our own, a separate
process from the same image (`python -m app.worker`). No new dependency, and syncing keeps working while Redis is down.

| Option | Verdict |
|---|---|
| **Own loop on the Postgres schedule** | **Chosen.** One source of truth, one thing less to fail |
| ARQ with `redis` downgraded to 5.x | Old client for sessions too, and an unmaintained library |
| Another job library | New dependency, and still a second queue beside the schedule |

### Loop

Every 5 seconds, while it has free slots (YouTube 8, Instagram 4 at a time, per process):

1. Check the kill switches `sync_enabled` and the platform's own. Unreadable means: don't sync.
2. **Claim** due accounts in one short statement (`FOR UPDATE SKIP LOCKED`), which sets a 15-minute lease and a new
   `sync_attempt_id`. Several workers can run without ever taking the same account. Order: `sync_priority` (2 = first sync, 1 = "Update now" or connected again,
   0 = routine), then the longest overdue. Priorities 1 and 0 leave 2 slots per platform free for first syncs.
3. **Reserve quota** (YouTube): 3 units in one conditional `INSERT ... ON CONFLICT DO UPDATE` on `provider_quota_usage`, which also starts
   each new day's row. Daily budget 9,000 of Google's 10,000; the rest is for sign-ins and retries. 30% is kept for **first
   syncs only** (**≠ plan 5.1**), so pressing "Update now" can't use up what new creators need. Without budget, the lease ends and
   `next_sync_at` moves to the next Google day, so the same accounts aren't claimed again and again.
4. Decrypt the tokens, refresh them if needed and save them at once; fetch profile, content stats, audience. At most 5 minutes in all.
   **No database connection is held during platform calls.**
5. **Save in one transaction:** update the account, then insert the snapshot and audience rows. Next sync in 24 h ± 1 h, so syncs
   spread out over the day.

**One rule for every write of the worker** (refreshed tokens, numbers, failures, `needs_reconnect`): it goes through one function that adds
`WHERE id = :id AND sync_attempt_id = :attempt AND status = 'active'`. No row found means the account was disconnected, reconnected
or claimed again meanwhile, and the result is thrown away.

**One rule for every sign-in that saves tokens** (`save_tokens`): it also clears `sync_attempt_id`, the lease, `delete_after`, `sync_failures`
and `sync_problem`, and sets `connected_at`. So a running sync can't overwrite new tokens, and a purge can't hit a reconnected account.

A crashed worker's accounts are free again when the lease ends. While Redis is down, the circuit breaker keeps its state in
the worker's memory, as it does today.

### When a sync fails

| Problem | Next try | Creator sees |
|---|---|---|
| Platform down, breaker open, rate limit | what the platform asks, else 5 min, 15 min, 1 h, then every 4 h; daily if the answer won't change by itself (all ± 20%) | last good numbers and their date |
| YouTube quota used up | after midnight Pacific, spread over 3 h | same |
| Our configuration is wrong | 1 h, and an alert | same |
| Access refused (`AUTH`) | once more after 1 h (`sync_problem = 'auth'`); if refused again: `needs_reconnect` | "Connect again" |
| Audience report fails, the rest works | numbers are saved, old audience stays | audience with its own date |

After three failures an account becomes routine (priority 0), so broken accounts can't use up the reserved share. If our own database is
away, that isn't the account's failure: nothing is written, and the account is claimed again when its lease ends.

## 3. Response time

Target: **p95 below 50 ms** in the API for every `GET` here, with 50,000 accounts and a year of history.

- These endpoints read only our database. They never call Instagram or Google, so a slow platform can't slow a page.
- At most 2 statements after the log-in check. The list uses one statement with a `LATERAL` join for the latest snapshot;
  audience uses `DISTINCT ON`. Both are served by indexes that already exist.
- **Tried out** on Postgres 16 with 50,000 fake accounts and 1.3 million snapshots (2026-12-25), time in the database only: list 0.1 ms,
  audience 0.4 ms, a year of history 2.6 ms, claiming 8 accounts 0.7 ms.
- History returns one point per day (Indian time), so at most 730 small points however often someone pressed "Update now".
- The API and the worker are separate processes with separate connection pools (worker: 5). A backlog can't take the API's connections.
- **First numbers within about 30 seconds of signing up:** new accounts are due at once and go first. The page asks again after
  3, 6, 12 and then every 20 seconds, for 2 minutes at most.
- Checked by tests: the number of statements per request, and that each query plan uses its index. A timing script with 50,000
  accounts runs before the milestone closes; the full load test stays in M7.

Capacity: 9,000 units / 3 = 3,000 YouTube syncs a day, of which 900 are kept for first syncs. So up to about **2,100 YouTube
creators** get fresh numbers every day; beyond that, less often, until Google raises the quota (free, but needs an application).
Instagram's limits are per account.

## 4. Security

- **Ownership:** every query includes `creator_id`. Someone else's account and one that doesn't exist give the same 404.
- **Stolen session:** disconnecting and deleting need a log-in less than 15 minutes old, and a 2FA code when it is on
  (the same guess limits as M5). "Update now" is limited in the database, so it holds while Redis is down.
- **The last account can't be disconnected** (`last_account`): it is the only way to log in. The page offers deleting instead.
- **Meta's requests** are the only public writes. In order: at most 8 KB; HMAC-SHA256 over the raw payload compared in constant time, before
  anything in it is read; algorithm must be `HMAC-SHA256`; well-formed `user_id` and `issued_at`. A bad signature is 400 and
  counted per IP. **Replay:** a request is ignored for an account connected more than 60 seconds after its `issued_at`, so an old copy can't
  disconnect someone who has reconnected. `connected_at` changes only when the creator signs in, not on background
  refreshes. Repeating a request returns the same confirmation code, found by a keyed hash of person and `issued_at`.
- **Tokens** are decrypted only in the worker (and once at disconnect, to revoke), and never appear in logs, errors or responses. Logs carry our own
  account id, no usernames.
- **Less stored:** the `raw` column stays empty (**≠ spec**). Nothing reads it, and it would fall under YouTube's 30-day rule.
- Responses are `Cache-Control: no-store`. Text from the platforms (names, cities) is shown with `textContent`, never as HTML.
- Confirmation codes are 128 random bits; the status page says nothing about whose data it was.

## 5. Disconnecting and deleting

| What happened | At once | Later |
|---|---|---|
| Creator disconnects an account | tokens erased, `revoked`, no more syncs. Then Google is told to revoke (5 s limit, no database connection held) | after 6 days the whole row, stats and audience are erased; connecting it again before that undoes it |
| Access withdrawn at Google or Meta (found by a sync, or Meta tells us) | tokens erased, `needs_reconnect` | after 6 days stats, audience, username, name, picture and scopes are erased. **Only the platform's id stays**, so the creator can still log in |
| Meta asks for data deletion | the same as a disconnect, also for the only account | the same; if the creator then has no account left, the creator is erased too |
| Creator deletes their PeachClub account | in one transaction: status `deleted`, all accounts `revoked`, tokens erased. Then all sessions ended | everything erased after 6 days. We can undo it until then on request (README); the creator has to connect again |

- We promise 7 days for collected data and 30 for whole accounts. The purge runs hourly and also when syncing is switched off.
- **No two changes at once:** disconnect, connect, log-in, delete and the purge of a creator all lock the creator's row first, and check
  its status and the number of remaining accounts inside that transaction. So two disconnects can't remove both accounts, and a
  sign-in can't add an account to a creator who is being deleted.
- Every purge statement checks `delete_after` and the status again itself, and works in small steps: one account at a time, or the old rows of 200 accounts.
- **Connected again after asking Meta for deletion:** the old numbers, name and picture are erased at that moment, and the account starts as new.
- **Failsafe before anything is erased:** if syncs want to mark more than 20 accounts *and* more than 5% of the active ones as `needs_reconnect` within
  an hour, they stop doing so, keep the tokens, try again later and alert us. A mistake at Google, Meta or in our code must
  not disconnect everyone. Requests by creators and by Meta are not affected.
- Revoking at Google ends our access to that whole Google account, so any other channel of it needs connecting again. YouTube's
  rules require revoking; the page says so first. If Google doesn't answer, our copy is erased anyway and the page links to Google's own settings.
- Keeping: daily numbers 24 months; audience breakdowns 30 days (only the latest is ever shown). YouTube names and pictures that couldn't be
  refreshed for 30 days are erased, as YouTube requires.

## 6. YouTube's terms

Until the owner accepts YouTube's "Analytics & Reporting" terms, `YT_REPORTING_TERMS_ACCEPTED=false`: YouTube numbers are kept 30 days, and our
own calculated ones (engagement rate, average views, per format) are neither stored (`by_format` empty, `sample_size` 0) nor shown for YouTube.
Reading checks the setting too, so switching it back hides older ones. Turning it on needs no code change.
Our own calculations are labelled "Calculated by peach club."

## 7. Database (migration 0003, additions only)

- `social_accounts`: `sync_priority` (default 2), `sync_failures` (default 0), `sync_requested_at`, `sync_problem` (short code),
  `connected_at` (default now), `delete_after`; `access_token_enc` may be empty from now on.
- `creators.delete_after`.
- Table `deletion_requests`: code, kind, platform, keyed hash of the request, person id (erased when done), status, dates.
- Indexes: `(platform, sync_priority DESC, next_sync_at)` for active accounts. With the platform first, 40,000 waiting YouTube accounts don't slow
  Instagram (measured: 40,000 rows skipped without it, none with it). `delete_after` where set. Old rows are found per account
  through the indexes that already exist.

## 8. The media kit page

The media kit on the log-in page is a **sample** with made-up numbers, and `/welcome/` says "Your media kit isn't ready yet". No page
asks the API for stats, so these endpoints alone change nothing on screen. Proposal, as the last part of M6: `/welcome/` shows
the creator's **own, private** media kit in the look of the sample card: followers, engagement and views per platform, audience, date
of the numbers, "Update now", "Disconnect", "Delete my account". Hidden or missing numbers read "Not available yet", never 0. Plain JS, as today.

The **public** page `peachclub.live/@handle` is a later step. The privacy policy says creators choose what is
shown, so it needs that choice, a public endpoint with a cache, and an answer to who may use a deleted creator's handle.

## 9. Decisions for the owner (2026-12-25: yes to all three; the owner still has to accept 3 at Google)

| | Question | Recommendation |
|---|---|---|
| 1 | Private media kit on `/welcome/` as part of M6? | Yes: otherwise nobody sees what M6 collects |
| 2 | Self-service "Delete my account", instead of handling e-mails by hand? | Yes |
| 3 | Accept YouTube's "Analytics & Reporting" terms? | Yes, before launch; built to work either way |

## 10. Open: only the real Meta app can answer

- Which `user_id` does Meta send in its two requests, and does it match anything we store? It may be the person rather than the Instagram
  account; then we also store that id at sign-in. **Instagram sign-in doesn't open to the public until this is tested** (plan P5). A request we can't match
  is saved, alerts us, and is handled by hand; the creator still gets a working code. The next sync also notices withdrawn access.
- For the lawyer: may we keep the platform's id after access is withdrawn, so that the creator can still log in? The privacy policy has to say so.

## 11. Order of building (each step test-first)

1. Migration 0003 and the claim, lease and quota statements. 2. Worker loop and `sync_account`. 3. The `GET` endpoints and "Update now".
4. Disconnect, delete, purge. 5. Meta's requests. 6. `/welcome/`. 7. Timing check, Helium code review.

## 12. Design review (Gemini Helium, 2026-12-25)

Fourteen findings; each was checked against the code.

| # | Finding | Answer |
|---|---|---|
| 1 | Only the last write of a sync was protected against a disconnect or reconnect meanwhile | **Accepted**: one rule for every write (section 2) |
| 2 | Connecting again didn't cancel the planned erasing | **Accepted**: `save_tokens` clears it; purges check again |
| 3 | A sign-in could add an account to a creator who is being deleted | **Accepted**: true of today's code; creator row locked (section 5) |
| 4 | Comparing `issued_at` with the token time could ignore real requests; repeats got a new code | **Accepted**: `connected_at` with 60 s tolerance, keyed hash |
| 5 | Meta's `user_id` may not match what we store | **Accepted**: was open already; now also blocks opening Instagram sign-in |
| 6 | Two disconnects at once could remove both accounts | **Accepted**: creator row locked |
| 7 | A new quota day has no row yet; accounts without budget would be claimed again and again | **Accepted** |
| 8 | Wiped accounts stay due; old audience and names could pass 30 days | **Accepted** |
| 9 | Indexes for claiming and purging; batches | **Accepted**; the index problem also showed up in our own measurement |
| 10 | "Update now" could use up the share for new creators | **Accepted**: share for first syncs only, 6 hours for YouTube. That failing accounts starve is not so: routine accounts all have the same priority |
| 11 | Unclear what the circuit breaker does while Redis is down | **Already solved** in `circuit_breaker.py`: it uses memory. Now stated |
| 12 | No database connection during Google's revoke | **Accepted** |
| 13 | What is stored for YouTube without the extra terms | **Accepted** |
| 14 | `delete_row` is needless; the failsafe came after the tokens were gone | **Accepted**: column dropped, failsafe moved to the front |

## 13. Code review (Gemini Helium, 2026-12-25)

Two reviews (worker and data; security, webhooks and page), 21 findings. Each was checked against the code or the database.

| Finding | Answer |
|---|---|
| The creator lock doesn't block (reported twice, as the worst) | **Not so.** The code locks `FOR NO KEY UPDATE`, not `FOR KEY SHARE`. Tests with two disconnects and two purges at once fail when the lock is removed |
| Erasing an account breaks or blocks its deletion request | **Not so.** There is no foreign key between them |
| Database trouble was counted as the account's failure | **Fixed** |
| The claim for "requested or routine" could read every account | **Fixed**: one query per priority |
| Connecting again after a Meta deletion kept the old name, and showed "up to date" without numbers | **Fixed** |
| Connecting again used the quota kept for new creators | **Fixed** |
| Late answers could overwrite the page or draw on a deleted one; a failed audience looked like "Not available yet" | **Fixed** |
| README: the repair for unmatched requests erased the account for `deauthorize` too | **Fixed** |
| Two workers purging at once could block each other; one large update of old YouTube names | **Fixed**: old rows go in batches, one worker at a time |
| Stopping could take longer than 30 s when the database hangs | **Fixed**: 5 s limit |
| Extra indexes for the hourly purge | **Not now**: about 3 s an hour for 50,000 accounts (measured, 293,000 snapshots). Look again with real data |
| Many removals through Meta also trigger the failsafe | **Left**: it only delays disconnecting, and such a wave is worth an alert |
| Build the indexes of 0003 without locking the tables | **Left**: nothing is live, so the tables are empty |
| `save_tokens` doesn't roll back before returning False | **Not needed**: its callers close the session right after |
| Outdated requests stay "received" while an erasing is planned | **Left**: that is the truth until it is done |
| Unknown gender labels give an empty bar | **Can't happen**: labels are normalised when saved |
