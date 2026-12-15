// Pulls fresh stats for one connected account and stores a snapshot.
// Run once right after connecting, then daily from a scheduler/queue (e.g. BullMQ or pg-boss).
import { query, tx } from './db.js';
import { encrypt, decrypt } from './crypto.js';
import * as ig from './instagram.js';
import * as yt from './youtube.js';

const DAY = 86400 * 1000;

async function getValidAccessToken(acc) {
  const expiresAt = acc.token_expires_at ? new Date(acc.token_expires_at).getTime() : 0;

  if (acc.platform === 'instagram') {
    const age = Date.now() - new Date(acc.token_refreshed_at).getTime();
    // Refresh when <10 days left (IG only allows refreshing tokens older than 24h)
    if (expiresAt - Date.now() < 10 * DAY && age > DAY) {
      const t = await ig.refreshToken(decrypt(acc.access_token_enc));
      await query(
        `update social_accounts set access_token_enc=$2, token_expires_at=$3, token_refreshed_at=now() where id=$1`,
        [acc.id, encrypt(t.accessToken), t.expiresAt]
      );
      return t.accessToken;
    }
    return decrypt(acc.access_token_enc);
  }

  // YouTube access tokens last ~1h; refresh with the stored refresh token
  if (expiresAt - Date.now() < 2 * 60 * 1000) {
    const t = await yt.refreshToken(decrypt(acc.refresh_token_enc));
    await query(
      `update social_accounts set access_token_enc=$2, token_expires_at=$3, token_refreshed_at=now() where id=$1`,
      [acc.id, encrypt(t.accessToken), t.expiresAt]
    );
    return t.accessToken;
  }
  return decrypt(acc.access_token_enc);
}

export async function syncAccount(accountId) {
  const { rows } = await query('select * from social_accounts where id=$1', [accountId]);
  const acc = rows[0];
  if (!acc || acc.status !== 'active') return;

  try {
    const token = await getValidAccessToken(acc);
    const { profile, content, demographics } =
      acc.platform === 'instagram' ? await ig.fullSync(token) : await yt.fullSync(token);

    await tx(async (c) => {
      await c.query(
        `insert into metric_snapshots
           (social_account_id, followers, content_count, avg_views, median_views,
            er_by_followers, er_by_reach, sample_size, by_format, raw)
         values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)`,
        [acc.id, profile.followers, profile.contentCount, content.avgViews, content.medianViews,
         content.erByFollowers, content.erByReach, content.sampleSize,
         JSON.stringify(content.byFormat), JSON.stringify({ profile: profile.raw, content: content.raw })]
      );
      for (const d of demographics) {
        await c.query(
          `insert into audience_demographics (social_account_id, audience, dimension, data) values ($1,$2,$3,$4)`,
          [acc.id, d.audience, d.dimension, JSON.stringify(d.data)]
        );
      }
      await c.query(
        `update social_accounts set username=$2, display_name=$3, avatar_url=$4, last_synced_at=now() where id=$1`,
        [acc.id, profile.username, profile.displayName, profile.avatarUrl]
      );
    });
  } catch (e) {
    if (e.authError) {
      // Token revoked or expired: show "Reconnect Instagram/YouTube" in the dashboard
      await query(`update social_accounts set status='needs_reconnect' where id=$1`, [acc.id]);
    }
    throw e;
  }
}
