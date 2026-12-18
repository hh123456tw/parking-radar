# Production operations

What keeps the live site correct between deploys: the collector every 15 minutes, the healthcheck every 15 minutes, and deploys from `master` through GitHub Actions. This file is read-only verification. Any change on the VM needs the user's approval.

## Sub-features

- `ops-health`: `healthcheck.py` reports `ok: true` with 6 checks (freshness, heartbeat, realtime count, coordinates, fee share, calendar).
- `ops-deploy`: the last deploy log ends with `DEPLOY_OK sha=<short sha of master>` and lists `MIGRATION_OK` for each file in `migrations/`.
- `ops-collector`: the parking crontab runs the collector under `flock -w 600 /var/lib/parking-radar/collector.lock`. Each round logs `{'lots': ~1790, 'snapshots': ~1070}`.
- `ops-db-account`: the app connects as `parking_app`, not root.

## How to get to it (user POV)

- Users see the effect: fresh `官方資料時間` on the site. Operators use `gcloud compute ssh instance-20260806-132920 --project gen-lang-client-0215683639 --zone us-east1-d`.

## Driving it with prod.sh

- **Doctor.** Run `bash .claude/skills/verify/scripts/prod.sh doctor output/verify/<run-id>`. Expect `public_health 200`, `collector_cron_locked 1`, `db_user_is_root 0`, and `healthcheck_exit=0`. `deploy DEPLOY_OK sha=` must match `git rev-parse --short origin/master` after the deploy workflow finished.
- **Deploy markers.** For a deploy you just triggered, run `gh run view <run-id> --log | grep -oE "(DB_BACKUP_OK|MIGRATION_OK [^ ]+|HEALTH_OK|DB_OK|DEPLOY_OK sha=[0-9a-f]+|DEPLOY_FAILED.*|APP_UNCHANGED|APP_ROLLBACK_COMPLETE.*)"`.
- **One live query.** `query.py https://aipe04.zebra-ai-gateway.com <dir> coords 25.0478 121.5170`. This uses one of about 3 queries a minute.

## Gotchas

- Never print `.env` values. `prod.sh` only counts matching lines.
- `/root/.my.cnf` holds the MariaDB root password under `[mysql]`, so only the `mysql` client reads it. A `[client]` section there broke a deploy on 2026-12-18 (mysqldump took root's password for `parking_app`).
- `'snapshots': -1` in the collector log means that round wrote nothing. One round around 17:45 UTC on 2026-12-18 did this. The cause was not established.
- Cloudflare answers 403 `error code: 1010` to Python's default User-Agent. `query.py` sends `parking-radar-verify/1.0`; any new script must set a User-Agent too.
- Telegram alerts are silent until `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are in the VM `.env`.
