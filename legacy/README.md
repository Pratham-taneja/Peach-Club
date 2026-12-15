# legacy/ — DO NOT DEPLOY

`peachclub-social-connect/` is the original Node/Express prototype that came with the login page. It is kept
**read-only, for reference only**, while the Python backend in `backend/` replaces it (see `docs/PLAN.md`).

Do not run it against real Instagram/YouTube accounts and do not register its URLs with Meta or Google:
- It has **no Meta deauthorize or data-deletion handlers**, so creators' data would not be removed when Meta asks
  (Codex review finding R11).
- Sessions are in memory, syncs are fire-and-forget, and there is no rate limiting.

It will be deleted at milestone M7.
