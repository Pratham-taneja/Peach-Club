// YouTube via Google OAuth: Data API (channel + videos) and Analytics API (demographics).
import { callJson, withPercentages, mean, median } from './http.js';

const { GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI } = process.env;
const DATA = 'https://www.googleapis.com/youtube/v3';
const ANALYTICS = 'https://youtubeanalytics.googleapis.com/v2/reports';

export const YT_SCOPES = [
  'https://www.googleapis.com/auth/youtube.readonly',
  'https://www.googleapis.com/auth/yt-analytics.readonly',
];

const ytGet = (url, params, token) =>
  callJson(`${url}?${new URLSearchParams(params)}`, { headers: { Authorization: `Bearer ${token}` } });

// 1. Where the "Sign up with YouTube" button sends the creator
export function authUrl(state) {
  const p = new URLSearchParams({
    client_id: GOOGLE_CLIENT_ID,
    redirect_uri: GOOGLE_REDIRECT_URI,
    response_type: 'code',
    scope: YT_SCOPES.join(' '),
    access_type: 'offline',   // we need a refresh token for background syncs
    prompt: 'consent',        // forces Google to return the refresh token every time
    include_granted_scopes: 'true',
    state,
  });
  return `https://accounts.google.com/o/oauth2/v2/auth?${p}`;
}

// 2. Code -> access token (1 hour) + refresh token
export async function exchangeCode(code) {
  const t = await callJson('https://oauth2.googleapis.com/token', {
    method: 'POST',
    body: new URLSearchParams({
      code,
      client_id: GOOGLE_CLIENT_ID,
      client_secret: GOOGLE_CLIENT_SECRET,
      redirect_uri: GOOGLE_REDIRECT_URI,
      grant_type: 'authorization_code',
    }),
  });
  return {
    accessToken: t.access_token,
    refreshToken: t.refresh_token,
    expiresAt: new Date(Date.now() + t.expires_in * 1000),
    scopes: String(t.scope || '').split(' ').filter(Boolean),
  };
}

export async function refreshToken(refreshTokenValue) {
  const t = await callJson('https://oauth2.googleapis.com/token', {
    method: 'POST',
    body: new URLSearchParams({
      refresh_token: refreshTokenValue,
      client_id: GOOGLE_CLIENT_ID,
      client_secret: GOOGLE_CLIENT_SECRET,
      grant_type: 'refresh_token',
    }),
  });
  return { accessToken: t.access_token, expiresAt: new Date(Date.now() + t.expires_in * 1000) };
}

// 3. Channel: id, name, subscribers, uploads playlist  (quota: 1 unit)
export async function fetchProfile(token) {
  const j = await ytGet(`${DATA}/channels`, { part: 'snippet,statistics,contentDetails', mine: 'true' }, token);
  const ch = j.items?.[0];
  if (!ch) {
    const e = new Error('no_youtube_channel'); // Google account without a channel
    e.userFacing = true;
    throw e;
  }
  const s = ch.statistics;
  return {
    platformUserId: ch.id,
    username: ch.snippet.customUrl || null, // e.g. "@priyacooks"
    displayName: ch.snippet.title,
    avatarUrl: ch.snippet.thumbnails?.high?.url || ch.snippet.thumbnails?.default?.url || null,
    followers: s.hiddenSubscriberCount ? null : Number(s.subscriberCount),
    contentCount: Number(s.videoCount),
    uploadsPlaylistId: ch.contentDetails.relatedPlaylists.uploads,
    raw: ch,
  };
}

function isoDurationToSeconds(d = '') {
  const m = /P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?/.exec(d) || [];
  return (+m[1] || 0) * 86400 + (+m[2] || 0) * 3600 + (+m[3] || 0) * 60 + (+m[4] || 0);
}

// 4. Recent uploads -> avg views + engagement  (quota: 2 units)
export async function fetchContentStats(token, uploadsPlaylistId, followers, sample = 15) {
  const pl = await ytGet(`${DATA}/playlistItems`, {
    part: 'contentDetails', playlistId: uploadsPlaylistId, maxResults: '30',
  }, token);
  const ids = (pl.items || []).map((i) => i.contentDetails.videoId);
  if (!ids.length) return { sampleSize: 0, avgViews: null, medianViews: null, erByFollowers: null, erByReach: null, byFormat: {}, raw: [] };

  const v = await ytGet(`${DATA}/videos`, { part: 'snippet,statistics,contentDetails', id: ids.join(',') }, token);
  const threeDaysAgo = Date.now() - 3 * 86400 * 1000; // new videos are still collecting views

  const videos = (v.items || [])
    .filter((x) => x.snippet.liveBroadcastContent === 'none')
    .filter((x) => new Date(x.snippet.publishedAt).getTime() < threeDaysAgo)
    .slice(0, sample)
    .map((x) => {
      const seconds = isoDurationToSeconds(x.contentDetails.duration);
      return {
        id: x.id,
        title: x.snippet.title,
        publishedAt: x.snippet.publishedAt,
        seconds,
        // No official "is Short" flag in the API. <=180s is a heuristic and can misclassify.
        format: seconds <= 180 ? 'shorts' : 'long',
        views: Number(x.statistics.viewCount || 0),
        likes: Number(x.statistics.likeCount || 0),       // hidden likes -> 0
        comments: Number(x.statistics.commentCount || 0),
      };
    });

  const summarize = (items) => {
    const views = items.map((x) => x.views);
    const totalViews = views.reduce((a, b) => a + b, 0);
    const totalInter = items.reduce((s, x) => s + x.likes + x.comments, 0);
    return {
      sampleSize: items.length,
      avgViews: mean(views),
      medianViews: median(views),
      erByFollowers: followers && items.length ? totalInter / items.length / followers : null,
      erByViews: totalViews ? totalInter / totalViews : null, // YouTube's usual ER definition
    };
  };

  const all = summarize(videos);
  return {
    sampleSize: all.sampleSize,
    avgViews: all.avgViews,
    medianViews: all.medianViews,
    erByFollowers: all.erByFollowers,
    erByReach: null,
    byFormat: {
      shorts: summarize(videos.filter((x) => x.format === 'shorts')),
      long: summarize(videos.filter((x) => x.format === 'long')),
      overall: all,
    },
    raw: videos,
  };
}

const ymd = (d) => d.toISOString().slice(0, 10);

// 5. Demographics: age + gender (viewer %), country (views). Signed-in viewers only, 2-3 day lag.
export async function fetchDemographics(token) {
  const end = new Date(Date.now() - 3 * 86400 * 1000);
  const start = new Date(end.getTime() - 90 * 86400 * 1000);
  const base = { ids: 'channel==MINE', startDate: ymd(start), endDate: ymd(end) };
  const out = [];

  const ag = await ytGet(ANALYTICS, { ...base, metrics: 'viewerPercentage', dimensions: 'ageGroup,gender' }, token);
  const rows = ag.rows || []; // [ageGroup, gender, viewerPercentage]
  if (rows.length) {
    const sumBy = (idx) => {
      const m = new Map();
      for (const r of rows) m.set(r[idx], (m.get(r[idx]) || 0) + r[2]);
      return [...m].map(([key, value]) => ({ key: key.replace(/^age/, ''), value }));
    };
    out.push({ audience: 'viewers', dimension: 'age', data: withPercentages(sumBy(0)) });
    out.push({ audience: 'viewers', dimension: 'gender', data: withPercentages(sumBy(1)) });
    out.push({
      audience: 'viewers', dimension: 'age_gender',
      data: rows.map((r) => ({ key: `${r[0].replace(/^age/, '')}|${r[1]}`, value: r[2], pct: r[2] })),
    });
  }

  const geo = await ytGet(ANALYTICS, { ...base, metrics: 'views', dimensions: 'country', sort: '-views', maxResults: '25' }, token);
  if (geo.rows?.length) {
    out.push({ audience: 'viewers', dimension: 'country', data: withPercentages(geo.rows.map((r) => ({ key: r[0], value: r[1] }))) });
  }
  return out;
}

export async function fullSync(token) {
  const profile = await fetchProfile(token);
  const content = await fetchContentStats(token, profile.uploadsPlaylistId, profile.followers);
  const demographics = await fetchDemographics(token);
  return { profile, content, demographics };
}
