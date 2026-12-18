# AWS database checklist (Aurora PostgreSQL, ap-south-1)

For whoever sets up AWS. Spec section 9 asks for this list. Hosting decisions (compute, CDN, networking) belong to
the owner (decision D4). This page only covers what the **backend needs from the database side**. Switching
from local Postgres to Aurora must need **environment changes only**.

## Cluster

- [ ] Aurora PostgreSQL **16**, separate **dev / staging / prod** clusters.
- [ ] Private subnets, **Publicly accessible = No**.
- [ ] Security group allows 5432 **only** from the API / worker / migrate task security group.
- [ ] **Storage encryption with KMS** turned on at creation (it can't be added later).
- [ ] Cluster parameter group: `rds.force_ssl = 1`.
- [ ] Automated backups kept **7+ days**, point-in-time recovery, **deletion protection** on.
- [ ] At least one reader in another AZ, so a writer failover takes ~30 s (plan F5). The app's pool pre-ping
      and 503-with-`Retry-After` handling are built for this.
- [ ] Database log exports (postgresql log) to CloudWatch; CloudTrail on for the account.
- [ ] Team access through SSM Session Manager or a bastion, never a public port. Individual IAM users with MFA,
      no root usage.

## Roles and secrets

Run once per database as the master user:

```bash
psql "postgresql://<master>@<writer-endpoint>:5432/peachclub?sslmode=verify-full&sslrootcert=rds-global-bundle.pem" \
  -f backend/scripts/db_roles.sql
```

It is safe to run again. It creates `peachclub_migrator` (DDL; owns the tables) and `peachclub_app` (DML only,
`statement_timeout = 5s`), but **no passwords**. Then:

- [ ] Set a password for each role and store each in **its own** Secrets Manager secret, in the RDS JSON format
      (`username`, `password`, `host`, `port`, `dbname`).
- [ ] Turn on **rotation** for both secrets. The app re-reads the secret every 5 minutes (`DB_SECRET_CACHE_SECONDS`)
      and immediately after a failed login, so a rotation costs at most one failed connection attempt.
- [ ] The API/worker task role may read **only** the app secret. The migrate task role may read **only** the
      migrator secret.
- [ ] Download the RDS CA bundle into `backend/certs/` before building the image (see `backend/README.md`).

## Environment per service

| Variable | API and worker | Migrate task |
|---|---|---|
| `DB_SECRET_ARN` | app secret ARN | (not needed) |
| `MIGRATION_DB_SECRET_ARN` | (not set) | migrator secret ARN |
| `DB_SSL_MODE` | `verify-full` | `verify-full` |
| `DB_SSL_ROOT_CERT` | `/app/certs/rds-global-bundle.pem` | same |
| `AWS_REGION` | `ap-south-1` | `ap-south-1` |

The migrate task runs `alembic upgrade head` from the same image, **before** the worker and API (plan F6). It
takes a Postgres advisory lock, so two deploys can't migrate at once.

## Connection budget (high traffic)

Every API and worker process holds up to `DB_POOL_SIZE + DB_MAX_OVERFLOW` connections (default 10 + 10).
Total = processes × 20. Keep that well under the instance's `max_connections`, leaving room for the migrate task,
SSM sessions and a failover reconnect burst. If autoscaling could push past it, either lower the pool settings
or put **RDS Proxy** in front (decision D3):

- [ ] With RDS Proxy: set `DB_STATEMENT_CACHE_SIZE=0` for the API and worker.
- [ ] RDS Proxy endpoints present an **ACM** certificate, not an RDS one. `DB_SSL_ROOT_CERT` must then contain the
      Amazon Root CAs (combine both bundles into one file if unsure).
- [ ] The **migrate task connects to the cluster writer endpoint directly, never through the proxy.** Advisory
      locks and DDL need a real session.

## Redis and token encryption (milestone M3)

- [ ] ElastiCache Redis 7, **cluster mode disabled** (one shard with a replica), Multi-AZ with automatic
      failover, **in-transit encryption** and **AUTH** on (`REDIS_URL=rediss://...`). Cluster mode would break
      "log out everywhere", which touches keys across shards.
- [ ] `maxclients` comfortably above processes × `REDIS_MAX_CONNECTIONS` (default 50 per process).
- [ ] Production also needs `TOKEN_CIPHER=kms`, `TOKEN_DATA_KEYS_ENCRYPTED` (each 32-byte data key encrypted with
      the KMS key, as a JSON map by key id) and `TOKEN_ENC_ACTIVE_KEY_ID`. The API task role needs `kms:Decrypt`
      on that key only; the app unwraps the data keys once at startup.

## Kill switches

Changing a kill switch needs no deploy. Connect as the migrator (or master) user and run:

```sql
UPDATE feature_flags SET enabled = false, note = 'why, who, when' WHERE name = 'instagram_enabled';
```

Every process picks it up within 15 seconds. The app role can read these rows but not change them.
Flags: `signups_enabled`, `instagram_enabled`, `youtube_enabled`, `sync_enabled`.
