// The two buttons:  GET /api/connect/instagram/start   and   GET /api/connect/youtube/start
// Three modes:
//   signup  - new creator: needs handle + lanes from the form
//   login   - returning creator who signed up with this platform
//   connect - logged-in creator adding a second platform from the dashboard
import { Router } from 'express';
import { query, tx } from '../db.js';
import { encrypt } from '../crypto.js';
import { beginOAuth, finishOAuth } from '../oauthState.js';
import { syncAccount } from '../sync.js';
import * as ig from '../instagram.js';
import * as yt from '../youtube.js';

const router = Router();
const PROVIDERS = { instagram: ig, youtube: yt };
const HANDLE_RE = /^[a-z0-9](?:[a-z0-9-]{1,28}[a-z0-9])$/; // 3-30 chars, no leading/trailing hyphen
const LANES = new Set(['beauty', 'fashion', 'lifestyle', 'food', 'tech', 'fitness', 'comedy', 'travel']);
const RESERVED = new Set(['admin', 'api', 'login', 'signup', 'support', 'peachclub', 'brands', 'creator']);

const front = (p) => `${(process.env.FRONTEND_URL || '').replace(/\/+$/, '')}${p}`;
const fail = (res, code) => res.redirect(front(`/creator-login/?error=${encodeURIComponent(code)}`));

const MIN_IG_FOLLOWERS = 1000;
const MIN_YT_SUBSCRIBERS = 2000;
const IG_PRO_TYPES = new Set(['BUSINESS', 'MEDIA_CREATOR', 'CREATOR']);

function checkEligibility(platform, profile) {
  if (platform === 'instagram') {
    const acct = String(profile.accountType || '').toUpperCase();
    if (!IG_PRO_TYPES.has(acct)) return 'ig_not_professional';
    if (typeof profile.followers !== 'number' || profile.followers < MIN_IG_FOLLOWERS) {
      return 'below_ig_threshold';
    }
    return null;
  }
  if (profile.followers === null || typeof profile.followers !== 'number') {
    return 'yt_subscribers_hidden';
  }
  if (profile.followers < MIN_YT_SUBSCRIBERS) {
    return 'below_yt_threshold';
  }
  return null;
}

// Tells the frontend which OAuth providers are configured in .env
router.get('/status', (_req, res) => {
  res.json({
    ok: true,
    instagram: Boolean(process.env.IG_APP_ID && process.env.IG_APP_SECRET && process.env.IG_REDIRECT_URI),
    youtube: Boolean(process.env.GOOGLE_CLIENT_ID && process.env.GOOGLE_CLIENT_SECRET && process.env.GOOGLE_REDIRECT_URI),
  });
});

// Live check for the "Claim your handle" field
router.get('/handles/:handle/available', async (req, res) => {
  const h = String(req.params.handle).toLowerCase();
  if (!HANDLE_RE.test(h) || RESERVED.has(h)) return res.json({ available: false, reason: 'invalid' });
  const { rowCount } = await query('select 1 from creators where handle=$1', [h]);
  res.json({ available: rowCount === 0 });
});

router.get('/:platform/start', async (req, res) => {
  const { platform } = req.params;
  const provider = PROVIDERS[platform];
  if (!provider) return res.status(404).end();

  const mode = ['signup', 'login', 'connect'].includes(req.query.mode) ? req.query.mode : 'login';
  const payload = { platform, mode };

  if (mode === 'signup') {
    const handle = String(req.query.handle || '').toLowerCase();
    const lanes = String(req.query.lanes || '').split(',').map((l) => l.trim().toLowerCase()).filter(Boolean);
    if (!HANDLE_RE.test(handle) || RESERVED.has(handle)) return fail(res, 'invalid_handle');
    if (!lanes.length || lanes.length > 3 || !lanes.every((l) => LANES.has(l))) return fail(res, 'invalid_lanes');
    const { rowCount } = await query('select 1 from creators where handle=$1', [handle]);
    if (rowCount) return fail(res, 'handle_taken');
    Object.assign(payload, { handle, lanes });
  }
  if (mode === 'connect' && !req.session.creatorId) return fail(res, 'not_logged_in');

  res.redirect(provider.authUrl(beginOAuth(res, payload)));
});

router.get('/:platform/callback', async (req, res) => {
  const { platform } = req.params;
  const provider = PROVIDERS[platform];
  if (!provider) return res.status(404).end();

  let flow;
  try {
    flow = finishOAuth(req, res, req.query.state, platform);
  } catch (e) {
    return fail(res, e.message);
  }
  if (req.query.error) return fail(res, 'access_denied'); // creator pressed Cancel

  try {
    const tokens = await provider.exchangeCode(String(req.query.code));
    const required = platform === 'instagram' ? ig.IG_SCOPES : yt.YT_SCOPES;
    // Creator unticked a permission on the consent screen (only checkable when the platform reports scopes)
    const missing = tokens.scopes.length ? required.filter((s) => !tokens.scopes.includes(s)) : [];
    if (missing.length) return fail(res, 'missing_permissions');

    const profile = await provider.fetchProfile(tokens.accessToken);
    if (flow.mode === 'signup' || flow.mode === 'connect') {
      const eligibilityErr = checkEligibility(platform, profile);
      if (eligibilityErr) return fail(res, eligibilityErr);
    }
    const tokenCols = [
      encrypt(tokens.accessToken),
      tokens.refreshToken ? encrypt(tokens.refreshToken) : null,
      tokens.expiresAt,
      tokens.scopes,
    ];

    const { rows: existing } = await query(
      'select id, creator_id from social_accounts where platform=$1 and platform_user_id=$2',
      [platform, profile.platformUserId]
    );

    let creatorId, accountId;

    if (existing.length) {
      // Account already on PeachClub: treat as login (or re-connect)
      ({ creator_id: creatorId, id: accountId } = existing[0]);
      if (flow.mode === 'connect' && req.session.creatorId !== creatorId) return fail(res, 'account_linked_elsewhere');
      await query(
        `update social_accounts set access_token_enc=$2, refresh_token_enc=coalesce($3, refresh_token_enc),
           token_expires_at=$4, scopes=$5, token_refreshed_at=now(), status='active' where id=$1`,
        [accountId, ...tokenCols]
      );
    } else if (flow.mode === 'login') {
      return fail(res, 'no_account'); // show "No PeachClub account for this profile. Sign up?"
    } else {
      ({ creatorId, accountId } = await tx(async (c) => {
        let cid = req.session.creatorId;
        if (flow.mode === 'signup') {
          const r = await c.query(
            'insert into creators (handle, lanes) values ($1,$2) returning id',
            [flow.handle, flow.lanes]
          );
          cid = r.rows[0].id;
        }
        const a = await c.query(
          `insert into social_accounts (creator_id, platform, platform_user_id, username, display_name, avatar_url,
             access_token_enc, refresh_token_enc, token_expires_at, scopes)
           values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) returning id`,
          [cid, platform, profile.platformUserId, profile.username, profile.displayName, profile.avatarUrl, ...tokenCols]
        );
        return { creatorId: cid, accountId: a.rows[0].id };
      }));
    }

    // New session id on login (prevents session fixation)
    await new Promise((ok, bad) => req.session.regenerate((e) => (e ? bad(e) : ok())));
    req.session.creatorId = creatorId;
    await new Promise((ok, bad) => req.session.save((e) => (e ? bad(e) : ok())));

    // Fetch posts, insights and demographics in the background; the dashboard shows "Syncing…"
    syncAccount(accountId).catch((e) => console.error(`[sync] ${platform} ${accountId}:`, e.message));

    const next = flow.mode === 'signup' ? '/creator/onboarding' : '/creator/dashboard';
    return res.redirect(front(next));
  } catch (e) {
    if (e.code === '23505') return fail(res, 'handle_taken'); // someone grabbed the handle mid-flow
    if (e.userFacing) return fail(res, e.message);           // e.g. no_youtube_channel
    console.error(`[connect] ${platform} callback failed:`, e.message); // never log tokens or full URLs
    return fail(res, 'connect_failed');
  }
});

export default router;
