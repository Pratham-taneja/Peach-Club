# PeachClub launch checklist

Written 2026-12-21. Tick items as they're done. **You** marks steps only the owner can do (accounts, payments, DNS,
approvals); everything else Claude can do on request.

The critical path:

```
Site live on Hostinger ──► Google + Meta paperwork starts ──► Backend M4–M5 ──► API live on AWS
       (days)                    (weeks, in parallel)            (build)          (you + Claude)
                                                                     │
                                         record demo video ◄─────────┘──► submit for review ──► public sign-in
```

The slowest part is the Google and Meta reviews. Get the site live this week so they can start.

---

## Phase 0: Put the website live (target: this week)

### 0.1 Fix before publishing (Claude, about 1 hour)
- [x] Privacy policy: name the service behind the enquiry form (now **Google Forms**; FormSubmit was removed on 2026-12-21).
- [x] Privacy policy section 5: add the **7-day deletion** promise after revocation (only `data-deletion.html` has it now).
- [x] Privacy policy: describe the Meta deletion webhook as coming, not working (it is built in M6).
- [x] Add a `<meta name="description">` and share-preview tags (Open Graph) to `landing_page.html` and `creators.html`. Today a WhatsApp or LinkedIn share shows no preview.
- [x] Add `robots.txt` and `sitemap.xml` so Google indexes the right pages.
- [x] Also: share image `assets/og-share.jpg` (1200×630), clearer homepage title, and the creators page's leftover "Back to v4" button now reads "Back to home" (done 2026-12-21).
- [x] Commit the frontend as one clean commit (`5c5038e`, 2026-12-21; not pushed yet).

### 0.2 Your decisions before publishing (You)
- [x] **Permission for the creator photos and the 9 Instagram reels:** the owner confirmed all are verified and accepted by the people in them (2026-12-21).
- [ ] **The GitHub repo is public.** It holds those creator files and the full backend. Consider making it private (GitHub → Settings → Danger zone → Change visibility).
- [ ] Optional but recommended: an email at your own domain (e.g. `hello@peachclub.live`, often included with Hostinger). Google and Meta reviewers trust it more than a Gmail address.

### 0.3 Publish on Hostinger (You, or Claude with your OK)
- [x] Website created on the hosting plan (Mumbai data centre); `peachclub.live` and `www` point at it (2026-12-21).
- [x] HTTPS certificate active; `http://` and `www.` redirect to `https://peachclub.live`.
- [x] Published commit `5c5038e` (`frontend/` without `login/WHAT-IS-LEFT.md`) into `public_html/` on 2026-12-21. Target recorded in `.hostinger/site.json`.
- [x] **Google Form:** "Peach Club. - Let's talk" (owned by `peachclub.in@gmail.com`) is linked from Book a Demo, the Join popup's brand option and the "Let's talk" button (2026-12-21). Turn on email alerts in its Responses tab.
- [ ] Send yourself one test response through the live site and check it reaches the Sheet and your email.

### 0.4 Check the live site (Claude)
- [x] Every page and link returns 200 (6 pages, 91 internal links and files checked live).
- [x] `http://` and `www.` redirect to `https://peachclub.live`; security headers (CSP, HSTS, no framing) served live.
- [ ] Security headers grade (securityheaders.com) and speed (PageSpeed Insights, mobile).
- [x] Phone check (375 px): header buttons fit, the Join popup opens and stacks.

---

## Phase 1: Start the Google and Meta paperwork (right after the site is live)

These take weeks, so start them now. The final review step needs a working sign-in demo (Phase 2).

### Google (YouTube) (You, with Claude's help on the wording)
- [x] Google Search Console: `peachclub.live` verified with a DNS TXT record at Hostinger (2026-12-21). Keep that record; deleting it cancels ownership.
- [x] (owner, 2026-12-23) Google Cloud → OAuth consent screen: app name "peach club.", logo, homepage `https://peachclub.live`, privacy `https://peachclub.live/privacy`, terms `https://peachclub.live/terms`, authorized domain `peachclub.live`.
- [x] (owner, 2026-12-23) Scopes: YouTube read-only and YouTube Analytics read-only. These are "sensitive" and need verification.
- [x] Redirect URIs: `https://api.peachclub.live/api/v1/auth/youtube/callback` and the `localhost:8000` one. Checked 2026-12-23: Google accepts both and rejects an unregistered address.
- [x] (owner, 2026-12-23) Add yourself and a few creators as **test users**. Testing works now; tokens expire every 7 days until verified.
- [ ] Later (after Phase 2): record the demo video and submit for verification.

### Meta (Instagram) (You)
- [x] Meta domain verification: `peachclub.live` verified with a DNS TXT record at Hostinger (2026-12-23). Keep that record. This is separate from Business Verification below.
- [x] (owner, 2026-12-24) Meta for Developers: app "Peach Club" created, with the use case "Manage messaging & content on Instagram".
- [x] (owner, 2026-12-24) Login configuration "PeachClub Creator Login", ID `2659270551213860`: system-user access token, never expires, Instagram accounts only, `instagram_basic` + `instagram_manage_insights` only. Meta marks it "Instagram Login Compatible" and it is chosen under "API setup with Unified login".
- [x] (owner, 2026-12-24) `IG_APP_ID`, `IG_APP_SECRET` and `IG_CONFIG_ID` are in `backend/.env`, and Meta accepts the ID and secret. Never put the secret in chat or GitHub. `IG_REDIRECT_URI` there is still a placeholder: set it with the live API or a tunnel.
- [ ] App settings → Advanced: switch on "Require App Secret" (the backend already sends the proof).
- [x] (owner, 2026-12-28) Meta **Business Verification**.
- [ ] App settings: privacy URL, terms URL. Once the API is live, also: "Data deletion request URL" `https://api.peachclub.live/api/v1/webhooks/meta/data-deletion` and "Deauthorize callback URL" `https://api.peachclub.live/api/v1/webhooks/meta/deauthorize`. Until then use `https://peachclub.live/data-deletion` as the data deletion instructions URL.
- [x] (owner, 2026-12-24) Redirect URI `https://api.peachclub.live/api/v1/auth/instagram/callback`, also under Valid OAuth Redirect URIs.
- [ ] Add a tester: a person with a role on the app and full control of a business portfolio **other than** "Peach Club" that holds a Professional Instagram account.
- [ ] Become a Tech Provider (needed because we read other businesses' accounts).
- [ ] Later (after Phase 2): screencast + App Review (advanced access) for `instagram_basic`, `instagram_manage_insights` and `public_profile`.

---

## Phase 2: Build sign-in (Claude, one milestone at a time)

Done: M1 skeleton, M2 database, M3 security (sessions, CSRF, rate limits), split layout, M4 connectors (not yet tried
with a real creator account: needs the Instagram keys, and M5 for signing in).

| | Milestone | Needed for the review demo? |
|---|---|---|
| [x] | **M4** YouTube and Instagram connectors + metrics (with circuit breaker) | Yes |
| [x] | **M5** Sign-in flow + creator accounts + optional 2FA; `/login/` wired to the real API; `/welcome/` page. Built and tested with stand-ins for Google and Meta (2026-12-24); code review by Helium still owed | Yes |
| [x] | Real YouTube account (2026-12-24, on this Mac): sign-up, log-out, 2FA on, log-in with an authenticator code. Reading stats and renewing access work too, but that channel is empty | Yes |
| [ ] | Read the stats of a YouTube channel that has videos and viewers | Yes |
| [ ] | Try M5 with a real Instagram account; check whether Instagram lets creators untick a permission | Yes |
| [x] | **M6** Stats, background sync, disconnect, delete account, Meta's two callbacks, private media kit on `/welcome/`. Built and tested with stand-ins for Google and Meta (2026-12-25) | Deletion parts yes |
| [ ] | **Test Meta's two callbacks with the real app** (remove PeachClub in Meta's settings; ask for deletion): does the `user_id` they send match the account we store? **Instagram sign-in stays closed until this works** | Yes |
| [ ] | Publish the M6 versions of `privacy.html`, `data-deletion.html` and `welcome/` **together with the API**, not before: they describe buttons that need it | Yes |
| [x] | (owner, 2026-12-28) YouTube's "Analytics & Reporting" terms accepted and confirmed by Google; `YT_REPORTING_TERMS_ACCEPTED=true` is in the local `backend/.env` | Before public launch |
| [ ] | Set `YT_REPORTING_TERMS_ACCEPTED=true` for the live API as well. Without it YouTube shows no engagement rate or average views | Before public launch |
| [ ] | (lawyer) May we keep the platform's account id after access is withdrawn, so that the creator can still log in? | Before public launch |
| [ ] | **M7** Docs, load test, remove the old prototype | Before public launch |
| [ ] | **M8** Creator onboarding + dashboard pages | Before public launch |

---

## Phase 3: Put the API on AWS (You create the account; Claude writes the setup)

- [ ] AWS account: MFA on the root user, a **billing alarm** (e.g. ₹2,000/month), region **Mumbai (ap-south-1)**. The privacy policy promises data stays in India.
- [ ] Database (Aurora PostgreSQL 16): follow `docs/aws-checklist.md`.
- [ ] Redis (ElastiCache), the API and worker containers, a load balancer with an HTTPS certificate for `api.peachclub.live`, and a WAF rate limit.
- [ ] Secrets (YouTube and Instagram keys, encryption keys) in AWS Secrets Manager, **never** in GitHub.
- [ ] DNS at Hostinger: a `CNAME` for `api` pointing at the AWS load balancer.
- [ ] Run `backend/scripts/smoke_test.py` against `https://api.peachclub.live`.
- [ ] Tip: start small (one API container, the smallest database size) and scale up when traffic arrives.

---

## Phase 4: Before opening sign-in to everyone

- [ ] Google verification and Meta App Review approved.
- [ ] Reviews owed: M2, M3, split layout, public site. Gemini Helium reviews from M4 on; its weekly allowance fits about four.
- [ ] Have a lawyer read the privacy policy and terms. They are drafts written from what the code does.
- [ ] A legal entity name to replace "peach club." as the operator (Meta and Google ask for one).
- [ ] Monitoring: an uptime check on the site and the API, error alerts to your phone, one tested database restore.
- [ ] Change the "sign-in opens soon" message in `/login/app.js` to the "can't reach" one.
- [ ] Try logging in with Safari on an iPhone: it may cut our cookies to 7 days (we renew them daily, so weekly visitors stay logged in).
- [ ] If `terms.html` changes, set `TERMS_VERSION` to its new "Last updated" date.

---

## Ways to make it better (not blocking)

- **Speed:** the 9 reels add up to 7.9 MB but only load when shown (good). The landing page has 47 images; converting any big PNG or JPG to WebP and adding `loading="lazy"` below the fold keeps mobile fast on Indian 4G.
- **Trust:** testimonials from 2–3 real brands or creators, and a short "how it works" for creators, help both conversion and the reviewers.
- **Analytics:** the privacy policy says no analytics. If you want visitor numbers, pick a privacy-friendly tool and **update the policy first**.
- **One source of truth:** keep the site only in this repo's `frontend/` and publish from there, so GitHub, your laptop and Hostinger never drift apart.
