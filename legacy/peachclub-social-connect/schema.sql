-- PeachClub: creators + connected social accounts + stats history (PostgreSQL 14+)
create extension if not exists pgcrypto;
create extension if not exists citext;

create table creators (
  id          uuid primary key default gen_random_uuid(),
  handle      citext unique not null,              -- peach.club/@handle
  lanes       text[] not null default '{}',        -- up to 3 categories
  email       citext unique,                        -- recovery login (add right after sign-up)
  phone       text unique,
  created_at  timestamptz not null default now()
);

create table social_accounts (
  id                 uuid primary key default gen_random_uuid(),
  creator_id         uuid not null references creators(id) on delete cascade,
  platform           text not null check (platform in ('instagram', 'youtube')),
  platform_user_id   text not null,                 -- IG user_id / YT channel id
  username           text,
  display_name       text,
  avatar_url         text,
  access_token_enc   text not null,                 -- AES-256-GCM, never plain text
  refresh_token_enc  text,                          -- YouTube only
  token_expires_at   timestamptz,
  token_refreshed_at timestamptz not null default now(),
  scopes             text[] not null default '{}',
  status             text not null default 'active'
                     check (status in ('active', 'needs_reconnect', 'revoked')),
  last_synced_at     timestamptz,
  created_at         timestamptz not null default now(),
  unique (platform, platform_user_id)               -- one account can't be claimed twice
);
create index on social_accounts (creator_id);

-- One row per sync: keeps history (Instagram's own insights only keep ~90 days)
create table metric_snapshots (
  id                 bigserial primary key,
  social_account_id  uuid not null references social_accounts(id) on delete cascade,
  captured_at        timestamptz not null default now(),
  followers          integer,          -- IG followers / YT subscribers (null if hidden)
  content_count      integer,          -- IG media_count / YT videoCount
  avg_views          numeric,          -- mean views over the sample
  median_views       numeric,          -- robust to one viral post
  er_by_followers    numeric,          -- avg interactions / followers
  er_by_reach        numeric,          -- interactions / reach (IG only)
  sample_size        integer,
  by_format          jsonb,            -- e.g. {"REELS": {...}, "FEED": {...}} or {"shorts": {...}, "long": {...}}
  raw                jsonb             -- full platform response, for debugging / recalculation
);
create index on metric_snapshots (social_account_id, captured_at desc);

create table audience_demographics (
  id                 bigserial primary key,
  social_account_id  uuid not null references social_accounts(id) on delete cascade,
  captured_at        timestamptz not null default now(),
  audience           text not null check (audience in ('followers', 'engaged', 'viewers')),
  dimension          text not null check (dimension in ('age', 'gender', 'country', 'city', 'age_gender')),
  data               jsonb not null    -- [{"key": "25-34", "value": 1234, "pct": 41.2}, ...]
);
create index on audience_demographics (social_account_id, captured_at desc);
