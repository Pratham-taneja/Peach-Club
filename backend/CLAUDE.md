# Working rules (from docs/PEACHCLUB_BACKEND_SPEC.md section 14, plus the agreed plan)

1. Follow the spec (`../docs/PEACHCLUB_BACKEND_SPEC.md`) and the plan (`../docs/PLAN.md`). The plan's decisions
   (section 9) and review responses (section 11) override the spec where they differ. If anything is ambiguous, ask.
2. One milestone at a time. Finish with `ruff check`, `ruff format --check`, `mypy`, `pytest` passing, then a
   Codex adversarial review of the milestone, then summarize and wait. (Codex is paused until 2027-01-13 by the
   owner: until then, log the skipped review in `../docs/PLAN.md` section 11.)
3. **Never** commit secrets, `.env`, real tokens, or real creator data. Test fixtures use fake data only.
4. Never log or return tokens, codes, cookies, emails or phone numbers. Log paths, never full URLs.
5. Every new endpoint needs Pydantic request/response models, `summary`, `tags`, documented error responses
   (`error_responses(...)`), auth/ownership checks, a rate limit if it's public, and tests.
6. Every schema change goes through an Alembic migration, **expand-only** (plan F6). Never edit an applied migration.
7. Business logic in `service.py`, pure calculations in `metrics.py`. Routers stay thin; services never touch
   `Request`/`Response`.
8. Ask before adding a dependency that isn't in spec section 2 or plan decision D7.
9. Prefer clarity over cleverness. Two people maintain this codebase.
