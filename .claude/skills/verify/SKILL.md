---
name: verify
description: Drive parking-radar (Taipei parking recommender, Flask + MySQL) the way a user does and capture proof. Use after any change to queries, the collector, the frontend, deploy or migrations, and before calling such work done. Covers a disposable local stack (Docker MySQL + Flask on :5057, seeded from the real Taipei open-data feed), the browser UI, the /api/query API, and read-only production checks.
---

# Verify parking-radar

Two targets. Pick by what you changed:

- **Local** (`scripts/local.sh`): proves code that is not deployed yet. A dedicated MySQL container on port 3317 plus Flask on port 5057. It never reads or edits the repo's `.env` values for the database: the script exports `MYSQL_*` and `FLASK_SECRET_KEY`, and `load_dotenv()` does not override variables that are already set. Keys such as `GEMINI_API_KEY` and `OPENROUTESERVICE_API_KEY` still come from the local `.env` when present.
- **Production** (`scripts/prod.sh doctor`): read-only. Proves what is live at https://aipe04.zebra-ai-gateway.com/. Never edit the VM, `.env`, the database, or crontab from this skill. Deploys and production writes need the user's explicit approval.

All commands run from the repo root in Git Bash. Python prints Chinese, so use `-X utf8`.

## Launch (local)

```bash
bash .claude/skills/verify/scripts/local.sh up
```

The script starts container `parking-verify-mysql` (image `mysql:8`) if missing, waits until MySQL accepts TCP connections (the init scripts have finished at that point), loads `schema.sql`, and runs `apply_migrations.py`. It then runs one real `collector.py --once` against the official feeds, so the data is about 1,070 live lots, and starts Flask on `127.0.0.1:5057`. It ends by running the doctor. Ready means the output ends with `DOCTOR_OK` and `fresh_lots` is above 900.

A cold start from nothing took 67 s. A rerun with the container still up took 48 s, because it reloads the schema and collects again.

Launch needs network access to `tcp.gov.taipei` for the collector. If the official feed is down, `up` fails at the collector step. Report that, and never seed fake data to get past it.

## Doctor

```bash
bash .claude/skills/verify/scripts/local.sh doctor        # local
bash .claude/skills/verify/scripts/prod.sh doctor         # production, read-only
```

Local doctor checks three things: the container is running, `/health` answers on :5057, and lots with official time in the last 45 minutes are counted. Production doctor reports:

- `public_health` (expect 200)
- the last `DEPLOY_OK sha=`
- `collector_cron_locked 1`: the collector runs under the deploy lock
- `db_user_is_root 0`
- the last three collector rounds
- the full `healthcheck.py` JSON with `healthcheck_exit=0`

A round printed as `'snapshots': -1` wrote no snapshots, so look into it. Production doctor needs `gcloud` with access to project `gen-lang-client-0215683639`.

## Drive

**API.** `scripts/query.py` sends one `/api/query` request and saves the request, status, latency and full response as evidence:

```bash
E=output/verify/<run-id>
.venv/Scripts/python -X utf8 .claude/skills/verify/scripts/query.py http://127.0.0.1:5057 $E coords 25.0478 121.5170   # current location
.venv/Scripts/python -X utf8 .claude/skills/verify/scripts/query.py http://127.0.0.1:5057 $E address 臺北市政府          # manual address
.venv/Scripts/python -X utf8 .claude/skills/verify/scripts/query.py http://127.0.0.1:5057 $E district 信義區             # district only
```

It prints one JSON line with `status`, `elapsed_ms`, the size of each result group (`recommendations`, `other_recommended`, `warning`), `official_updated_at`, `collected_at`, `data_status`, `error`, and the evidence path. Use the production URL in place of `http://127.0.0.1:5057` to query production. Production allows only about 3 queries a minute; the 4th returns 429.

**Browser.** Use the built-in browser (`mcp__Claude_Browser__*`) on `http://127.0.0.1:5057/`. Stable handles from `templates/index.html`:

- the cookie banner: `不要分析` (`#analytics-decline`). Decline it first.
- chat: textbox `#message`, button `#chat-submit` (`分析`)
- current location: `#locate-me` (`📍 用目前位置找停車`). It needs browser geolocation; see features/current-location.md.
- manual form: hidden until you open the summary `Gemini 無法使用？改用手動查詢`. Then use `#address`, `#district`, `#arrival-time`, `#manual-submit` (`手動分析`).
- results: `#destination`, `#district-status`, `#official-updated-at`, `#collected-at`, cards in `#recommendations`, status line `[role=status]`.

Read results with `javascript_tool`, not from pixels. A local address query took about 15 s, because it waits for geocoding and walking routes. Wait until `[role=status]` reads `分析完成…`.

## Evidence

Put each run's proof in `output/verify/<run-id>/`. `output/` is gitignored, and cleanup never deletes it. Proof standards:

- Drive the real user path: the browser form or `/api/query`, never internal functions or test-only endpoints.
- Capture the request and the resulting state. For queries, that is the saved JSON plus, for UI work, the values read from the DOM and a screenshot. The browser screenshot tool saves under the session's `tool-results/` folder; copy the file into the run folder.
- Side effects: a collector change is proven by DB state (`SELECT ... FROM parking_lots/parking_snapshots` through `docker exec parking-verify-mysql mysql -h127.0.0.1 -uroot -pverify parking_hell`), not by its log line alone.
- Production proof is the `prod.sh doctor` output. Pass a folder as the second argument to save it: `prod.sh doctor output/verify/<run-id>`.

## Cleanup

```bash
bash .claude/skills/verify/scripts/local.sh down
```

This stops the Flask listener the script recorded in `output/verify/.state/flask.listenpid`, then the launcher PID, then removes the container. It kills only the PIDs and container this skill started. Confirm afterwards: `curl http://127.0.0.1:5057/health` fails, and `docker ps -a -f name=parking-verify-mysql` lists nothing. Evidence folders stay.

If `down` leaves :5057 answering (for example, the state file was lost), find the listener with `netstat -ano | grep 127.0.0.1:5057`. Check that it is a `python.exe` this run started before you stop it.

## Isolation

The local stack uses fixed ports 3317 and 5057 and one container name, so only one local run at a time. If `doctor` shows an instance you did not start, do not drive it. Ask, or stop it with `down` only if it belongs to this skill.

## Feature map

`features/README.md` lists the user-facing features, with one recipe file each. A proof that drives one entry point is incomplete when the map lists others for the feature you changed.
