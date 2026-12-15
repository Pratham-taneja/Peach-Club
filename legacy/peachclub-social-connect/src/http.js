// Small fetch wrapper shared by both platforms.
export class PlatformError extends Error {
  constructor(message, { status, body, authError = false } = {}) {
    super(message);
    this.status = status;
    this.body = body;
    this.authError = authError; // true = token revoked/expired -> creator must reconnect
  }
}

export async function callJson(url, init = {}) {
  const res = await fetch(url, init);
  const body = await res.json().catch(() => ({}));
  if (!res.ok || body.error) {
    const err = body.error || {};
    const message = (typeof err === 'string' ? err : err.message) || `HTTP ${res.status}`;
    const authError =
      res.status === 401 ||
      err.code === 190 ||                    // Meta: invalid/expired token
      err === 'invalid_grant' ||             // Google: refresh token revoked
      body.error_description?.includes?.('revoked');
    throw new PlatformError(message, { status: res.status, body, authError });
  }
  return body;
}

// Converts [{key, value}] counts into sorted rows with percentages.
export function withPercentages(rows) {
  const total = rows.reduce((s, r) => s + r.value, 0) || 1;
  return rows
    .map((r) => ({ ...r, pct: Math.round((r.value / total) * 1000) / 10 }))
    .sort((a, b) => b.value - a.value);
}

export const mean = (xs) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
export function median(xs) {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}
