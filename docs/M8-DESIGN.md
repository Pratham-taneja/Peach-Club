# M8 design: complete your profile, follower growth, last fixes

**Approved by the owner on 2026-12-28.** Checked by Claude against the code only: Gemini Helium's
allowance was used up, so the second opinion is still open (section 11). The first part of M8 (the dashboard) is done, see
`PLAN.md` "Creator dashboard". The owner's decisions are in section 9.

## 1. Goal

1. Collect what brands will search for and Instagram or YouTube can't tell us: city, languages, topics, style.
2. Show creators how their followers grow.
3. Finish the page: phone layout, a fair readiness score, a privacy policy that matches.

Not in M8: prices (section 8), anything brands see (M13), the public `/@handle` page, the AI agent and its vectors.

## 2. Where creators fill it in

| Option | Verdict |
|---|---|
| More fields in the sign-up form | No. Every field before the log-in costs sign-ups |
| A separate `/creator/onboarding` page (spec) | No. A second page to load and keep up, for one form |
| **A card at the top of the dashboard after sign-up, the same form under Account** | **Chosen.** The first numbers take about a minute anyway |

- The card shows after sign-up (`/welcome/?new=1`), with "Save" and "Skip for now". Skipping sends nothing.
- Later it is under Account, and "Complete your profile" is the readiness card's next step until it is filled in.
- Every field is optional. A creator can save some now and the rest later.

## 3. Fields

| Field | Rule | Stored as |
|---|---|---|
| City | Up to 60 characters, with suggestions while typing. Known other names become one: Bombay is saved as Mumbai, Bangalore as Bengaluru. Capitals and extra spaces don't matter. Two cities with one name carry the state: "Aurangabad, Bihar". Unknown places are kept as typed | text |
| Languages | Up to 5 from a list: English, the 22 languages of India's constitution, and Bhojpuri, Haryanvi and Rajasthani, which many creators work in. The first is the main one | codes, `hi` |
| Topics | Up to 8, each 2 to 30 characters, saved in lower case, no doubles: "sunglasses", "street food" | list of text |
| Style in one line | Up to 160 characters, one line | text |
| Past brand work | Up to 5 entries: brand (up to 60 characters), link to the Instagram or YouTube post, year. See section 4a | rows of its own table |

- Brands will read city, topics and style, so all three, and brand names, refuse links, email addresses, `@names` and phone numbers (also in
  Hindi digits), with a message that says why. It is a filter, not a guarantee. Brand names may look like
  a website, because some are: Booking.com.
- Text is tidied before it is checked: one Unicode form, single spaces, no control characters or marks that turn the reading
  direction. The joiners Hindi and other Indian scripts need are kept. It is always shown as text, never as HTML.
- The columns match the Excel template, and the import will use the same rules and city names.

## 4. "Let brands find me"

A switch with its own explanation: *"Brands on Peach Club can see your profile details and your numbers. You can turn this off
at any time."*

- **Off until the creator turns it on.** We save when, and which version of the explanation they saw, so we can show what they
  agreed to and find who has to be asked again. Saving "on" twice keeps the first date.
- Off means: never in a brand's search, once that exists. The search (M13) must also leave out creators who are suspended, are
  deleting their account, or have no active connected account.
- It earns no readiness points: agreeing has to be a free choice (DPDP Act).
- Nothing shows creators to brands in M8. Asking now means we don't have to ask everyone again later.
- If what brands can see grows, e.g. prices, creators are told, and asked again where the lawyer says so.

## 4a. Past brand work

Collected now, checked later (owner, 2026-12-28): by hand first, partly automatic in a later version.

- Every entry starts as "Not checked yet". Only the team can mark it as checked, for now directly in the database
  (`checked_at`; the statement is in `backend/README.md`). The API never accepts it from a creator.
- Changing an entry's brand, link or year makes it "Not checked yet" again. Unchanged entries keep their mark, also when the
  form is saved again or another entry is removed.
- The link must be a post, Reel, video or Short on instagram.com, youtube.com or youtu.be. It is cut down to its plain form,
  without tracking parts, so the same post can't be entered twice.
- The year is between 2005 and this year.
- It earns no readiness points: new creators without brand deals aren't worse for it.
- Brands see nothing of it in M8. The brand search (M13) either hides unchecked entries or labels them "Added by the creator".
- Later: a screen for the team, and an automatic check that the post is on the creator's own connected account. That doesn't
  prove that the brand paid, so some checking by hand stays.

## 5. Database and API

Migration 0005, additions only. Table `creator_profiles`, one row per creator, created at the first save:

| Column | |
|---|---|
| `creator_id` | primary key, foreign key to `creators`, deleted with it |
| `city`, `style` | text, null when empty |
| `languages`, `topics` | text arrays, `{}` when empty |
| `discoverable_since`, `discoverable_notice` | time and version of the explanation; both null when off, both set when on (database check) |
| `created_at`, `updated_at` | |

Table `brand_work`: `id`, `creator_id` (foreign key, deleted with the creator), `brand`, `url` (one creator can't enter the same
one twice), `year`, `checked_at` (null until checked), `position`, `created_at`, `updated_at`.

`creator_profiles` is a table of its own because `creators` is read at every request and this isn't needed there. Limits on counts and lengths are
also database checks.

| Endpoint | Change |
|---|---|
| `GET /me` | adds `profile`, with empty values if nothing was saved |
| `PATCH /me/profile` | new. Session and CSRF header, the usual limit of 120 a minute. Fields left out stay as they are; null or an empty list clears one. Answers with the profile |

`PATCH` because the browser rules (CORS) for `api.peachclub.live` allow it already. Saving is one `INSERT ... ON CONFLICT DO
UPDATE` that changes only the fields sent, so two tabs can't create two rows or undo each other's other fields. New error codes: `invalid_profile`, with the field and a plain message;
`contact_details` for links and numbers.

Deleting the account erases the row with the creator. Disconnecting one account doesn't touch it.

## 6. Follower growth

`GET /me/social-accounts/{id}/history` exists since M6. The page doesn't use it yet.

- A line chart for the account shown, with a choice of 30 days, 90 days (first) or 12 months, and the change in words:
  "+1,240 since 29 Sep". The date is that of the first number we have, so someone who joined last week doesn't read "in 90 days".
- A year is loaded once per account and set of numbers, when the dashboard shows that account. The page cuts the shorter times
  out of it, so choosing one needs no request.
- Starts with 2 days of numbers; before that: "Your growth shows here from tomorrow." We can't get the time before the creator
  joined.
- Days without numbers are a gap in time, not a zero. The scale doesn't start at zero, so its lowest and highest value are
  written next to it.
- YouTube rounds subscriber counts (48,234 is sent as 48,200), so its line moves in steps and its change says "about". The page
  explains it.
- A longer range is offered only when there are numbers older than the shorter one. Without YouTube's extra terms the API gives
  at most 30 days, so then there is nothing to choose.

## 7. The rest

**Readiness score.** Today someone with only YouTube can't pass 85. New points, 100 without a second platform:

| Handle | Lanes | First account | Profile details | Two-factor |
|---|---|---|---|---|
| 25 | 15 | 25 | 20 (5 per field) | 15 |

Someone with two platforms and no details goes from 85 to 65 until they fill them in. The second platform stays as a suggestion
without points.

**Phones.** In the media kit's and the dashboard's post lists, views move under the title, and the other columns are left out
below 640 px. The Content page keeps every column.

**Media kit.** Shows the profile details and past brand work with its state. Still only the creator sees the kit.

**Privacy policy.** Section 1 adds the four fields and the switch; section 4 says who sees what, and that nothing is shown to
brands unless the switch is on. Published together with the API, like M6's version.

**PLAN.md.** D2 changes: the dashboard stays plain HTML, CSS and JavaScript instead of React.

## 8. Prices, later

The owner decides later how prices are entered. They get a table of their own (creator, platform, kind of post, amount),
because only subscribed brands may see them. Kept apart, a query for the profile can't return them by mistake. The form has
room for a second part, and nothing in sections 3 to 5 has to change.

## 9. Decisions for the owner

| # | Question | Decided 2026-12-28 |
|---|---|---|
| 1 | "Let brands find me": off until the creator turns it on? | Yes |
| 2 | Readiness: 100 possible with one platform? | Yes |
| 3 | Past brand work: ask creators for it? It is in the Excel template | Yes, marked "Not checked yet" (section 4a) |
| 4 | Dashboard stays in plain JavaScript, not React? | Yes |

## 10. Build order

Each step with its tests first; the page is shown to the owner after step 2.

1. Migration 0005, rules, `GET /me`, `PATCH /me/profile`.
2. The form, the card after sign-up, the switch, the score.
3. Follower growth.
4. Phone layout, privacy policy, `PLAN.md`.
5. All checks, a run in the browser with made-up creators (one platform, both, none of the details), code review by Gemini
   Helium once its allowance is back, fixes.

Release: migration, then API and worker, then page. The old page works with the new API.

**Tests that matter most:** another creator's profile can't be read or changed; every limit in the API and in the database;
contact details refused, ordinary text such as "24/7 vlogs, 100% desi" accepted; two saves at once; fields left out stay;
deleting the account erases the rows; a creator can't mark brand work as checked, and changing an entry removes the mark; the page's language list equals the API's; gaps and hidden follower counts in the chart.

## 11. Review

Gemini Helium was asked on 2026-12-28 and didn't run: its weekly allowance was used up, back around 2027-01-01. Codex is back on
2027-01-13. Until then this design has had one reader, its author, who checked it against the code. Found and corrected:

| # | Problem in the first draft | Now |
|---|---|---|
| 1 | Only the time of agreeing was saved, not what the creator had agreed to | Version of the explanation saved too |
| 2 | Saving "on" again would have moved the date | First date stays |
| 3 | City is free text as well, but wasn't checked for contact details | Checked |
| 4 | "Stored as typed" contradicted lower-case topics, and invisible characters could break or disguise text | Tidied first |
| 5 | Two cities with the same name would have been mixed up | They carry the state |
| 6 | Two tabs saving different fields could undo each other | Only the fields sent change |
| 7 | "In 90 days" was wrong for new creators | Date of the first number |
| 8 | YouTube's rounded change looked exact | "About" |
| 9 | Longer ranges for YouTube could be empty | Offered only with data |
| 10 | The search rule forgot suspended, leaving and disconnected creators | Written down for M13 |

Checked and right: `PATCH` is allowed by the browser rules, the app may use new tables without extra rights, error answers never
repeat what was typed, numbers are saved about once a day, and the fields match the Excel template (there, past brand work is
names only, without links).

The code (built 2026-12-28) had the same single reader. **Still open: Gemini Helium reviews design and code before M8 goes
online.**
