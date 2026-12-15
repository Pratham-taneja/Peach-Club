// Instagram API with Instagram Login (Business Login for Instagram).
// Works only for Professional (Business or Creator) accounts.
import { callJson, withPercentages, mean, median } from './http.js';

const { IG_APP_ID, IG_APP_SECRET, IG_REDIRECT_URI } = process.env;
const V = process.env.IG_GRAPH_VERSION || 'v25.0';
const GRAPH = 'https://graph.instagram.com';

export const IG_SCOPES = ['instagram_business_basic', 'instagram_business_manage_insights'];

const igGet = (path, params, token) =>
  callJson(`${GRAPH}/${V}${path}?${new URLSearchParams({ ...params, access_token: token })}`);

// 1. Where the "Sign up with Instagram" button sends the creator
export function authUrl(state) {
  const p = new URLSearchParams({
    client_id: IG_APP_ID,
    redirect_uri: IG_REDIRECT_URI,
    response_type: 'code',
    scope: IG_SCOPES.join(','),
    state,
  });
  return `https://www.instagram.com/oauth/authorize?${p}`;
}

// 2. Code -> short-lived token (1 hour) -> long-lived token (60 days)
export async function exchangeCode(code) {
  const body = new URLSearchParams({
    client_id: IG_APP_ID,
    client_secret: IG_APP_SECRET,
    grant_type: 'authorization_code',
    redirect_uri: IG_REDIRECT_URI,
    code: code.replace(/#_$/, ''), // Meta appends "#_" to the code
  });
  const shortRes = await callJson('https://api.instagram.com/oauth/access_token', { method: 'POST', body });
  const short = shortRes.data?.[0] ?? shortRes; // response is sometimes wrapped in data[]

  const long = await callJson(
    `${GRAPH}/access_token?${new URLSearchParams({
      grant_type: 'ig_exchange_token',
      client_secret: IG_APP_SECRET,
      access_token: short.access_token,
    })}`
  );
  return {
    accessToken: long.access_token,
    expiresAt: new Date(Date.now() + long.expires_in * 1000),
    scopes: String(short.permissions || '').split(',').filter(Boolean),
  };
}

// Long-lived tokens can be refreshed once they are >24h old and not yet expired.
export async function refreshToken(accessToken) {
  const r = await callJson(
    `${GRAPH}/refresh_access_token?${new URLSearchParams({ grant_type: 'ig_refresh_token', access_token: accessToken })}`
  );
  return { accessToken: r.access_token, expiresAt: new Date(Date.now() + r.expires_in * 1000) };
}

// 3. Basic profile: id, username, followers
export async function fetchProfile(token) {
  const p = await igGet('/me', {
    fields: 'user_id,username,name,account_type,profile_picture_url,followers_count,follows_count,media_count',
  }, token);
  return {
    platformUserId: String(p.user_id),
    username: p.username,
    displayName: p.name || p.username,
    avatarUrl: p.profile_picture_url || null,
    accountType: p.account_type, // BUSINESS or MEDIA_CREATOR
    followers: p.followers_count ?? null,
    contentCount: p.media_count ?? null,
    raw: p,
  };
}

function insightValue(metric) {
  return metric?.values?.[0]?.value ?? metric?.total_value?.value ?? null;
}

// 4. Recent posts + per-post insights -> avg views and engagement rate
export async function fetchContentStats(token, followers, sample = 12) {
  const list = await igGet('/me/media', {
    fields: 'id,media_type,media_product_type,timestamp,like_count,comments_count,permalink',
    limit: '30',
  }, token);

  const dayAgo = Date.now() - 24 * 3600 * 1000; // skip posts still collecting views
  const posts = (list.data || []).filter((m) => new Date(m.timestamp).getTime() < dayAgo).slice(0, sample);

  // If one metric isn't supported for a media type, Meta fails the whole call -> retry with a smaller set
  const mediaInsights = (id) =>
    igGet(`/${id}/insights`, { metric: 'views,reach,saved,shares,total_interactions' }, token).catch((e) => {
      if (e.authError) throw e;
      return igGet(`/${id}/insights`, { metric: 'reach,saved,total_interactions' }, token);
    });
  const results = await Promise.allSettled(posts.map((m) => mediaInsights(m.id)));

  const rows = posts.map((m, i) => {
    const r = results[i];
    if (r.status !== 'fulfilled') return { ...m, insights: null }; // e.g. posted before switching to Professional
    const by = Object.fromEntries(r.value.data.map((x) => [x.name, insightValue(x)]));
    const interactions =
      by.total_interactions ?? (m.like_count || 0) + (m.comments_count || 0) + (by.saved || 0) + (by.shares || 0);
    return { ...m, insights: { ...by, interactions } };
  });

  const summarize = (items) => {
    const ok = items.filter((p) => p.insights);
    const views = ok.map((p) => p.insights.views).filter((v) => v != null);
    const reach = ok.reduce((s, p) => s + (p.insights.reach || 0), 0);
    const inter = ok.map((p) => p.insights.interactions);
    return {
      sampleSize: ok.length,
      avgViews: mean(views),
      medianViews: median(views),
      erByFollowers: followers && inter.length ? mean(inter) / followers : null,
      erByReach: reach ? inter.reduce((a, b) => a + b, 0) / reach : null,
    };
  };

  return {
    ...summarize(rows),
    byFormat: {
      REELS: summarize(rows.filter((p) => p.media_product_type === 'REELS')),
      FEED: summarize(rows.filter((p) => p.media_product_type === 'FEED')),
    },
    raw: rows,
  };
}

// 5. Demographics: age, gender, country, city (needs 100+ followers; top 45 rows each)
export async function fetchDemographics(token, userId) {
  const out = [];
  for (const metric of ['follower_demographics', 'engaged_audience_demographics']) {
    for (const breakdown of ['age', 'gender', 'country', 'city']) {
      try {
        const j = await igGet(`/${userId}/insights`, {
          metric, period: 'lifetime', timeframe: 'this_month', breakdown, metric_type: 'total_value',
        }, token);
        const results = j.data?.[0]?.total_value?.breakdowns?.[0]?.results ?? [];
        if (!results.length) continue;
        out.push({
          audience: metric === 'follower_demographics' ? 'followers' : 'engaged',
          dimension: breakdown,
          data: withPercentages(results.map((r) => ({ key: r.dimension_values.join('|'), value: r.value }))),
        });
      } catch (e) {
        if (e.authError) throw e; // anything else = not enough followers/engagement yet; skip
      }
    }
  }
  return out;
}

export async function fullSync(token) {
  const profile = await fetchProfile(token);
  const content = await fetchContentStats(token, profile.followers);
  const demographics = await fetchDemographics(token, profile.platformUserId);
  return { profile, content, demographics };
}
