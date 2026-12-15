// CSRF protection for the OAuth round trip, plus carrying the sign-up form
// (handle + lanes) across the redirect to Instagram/Google and back.
import crypto from 'node:crypto';

const COOKIE = 'pc_oauth';
const cookieOpts = () => ({
  signed: true,
  httpOnly: true,
  sameSite: 'lax', // must be lax: the callback is a top-level redirect from instagram.com / google.com
  secure: process.env.NODE_ENV === 'production',
  maxAge: 10 * 60 * 1000,
  path: '/api/connect',
});

export function beginOAuth(res, payload) {
  const state = crypto.randomBytes(24).toString('base64url');
  res.cookie(COOKIE, JSON.stringify({ state, ...payload }), cookieOpts());
  return state;
}

export function finishOAuth(req, res, returnedState, platform) {
  const raw = req.signedCookies?.[COOKIE];
  res.clearCookie(COOKIE, { path: '/api/connect' });
  if (!raw) throw Object.assign(new Error('session_expired'), { userFacing: true });

  const data = JSON.parse(raw);
  const a = Buffer.from(data.state);
  const b = Buffer.from(String(returnedState || ''));
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b) || data.platform !== platform) {
    throw Object.assign(new Error('state_mismatch'), { userFacing: true });
  }
  return data; // { state, platform, mode, handle?, lanes? }
}
