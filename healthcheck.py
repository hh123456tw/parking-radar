"""以 parking 身分在 VM 執行的健康檢查：印出一行 JSON，全部通過回傳 0，否則 1。"""

import contextlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymysql
import requests

import calendar_service
import database
from config import Config
from fee_service import TAIPEI, build_fee_summary

# 官方資料凍結過 25 天；快照每 15 分鐘寫一次，60 分鐘足以容忍數次失敗。
MAX_DATA_AGE_MIN = 60
# collector 每 15 分鐘跑一次，30 分鐘代表至少錯過一輪。
MAX_HEARTBEAT_AGE_MIN = 30
# 目前 88.6%；TWD97 修正後約 100%，低於 85% 代表座標又大量遺失。
MIN_COORDINATE_SHARE = 0.85
# 正式環境 2026-12-04～12-11 每輪 1042～1120 場有新快照，12-12 近 60 分鐘 1073 場。
MIN_REALTIME_LOT_COUNT = 900
# 2026-12-12 正式環境實測 0.9353；費率文字格式一改就會大幅下降，0.80 留緩衝給正常增減。
MIN_FEE_RESOLVABLE_SHARE = 0.80
# 固定以平日（週三）中午估價，結果不隨執行時間變動。
FEE_PROBE_ARRIVAL = datetime(2026, 12, 9, 12, 0, tzinfo=TAIPEI)
# MySQL 卡住時，每個查詢最多等這麼久，cron 才看得到 exit 1。
DB_TIMEOUT_SECONDS = 10
CALENDAR_DIR = Path(__file__).resolve().parent / calendar_service.CALENDAR_DIR
# 放在 /opt/parking-hell 外：每次部署都會換掉那個目錄，狀態會遺失而重複通知。
DEFAULT_STATE_FILE = "/var/tmp/parking-radar-healthcheck.json"
# 同一組失敗持續時，每 6 小時提醒一次。
ALERT_REPEAT = timedelta(hours=6)
TELEGRAM_TIMEOUT_SECONDS = 10

_REALTIME_LOTS_SQL = (
    "SELECT latitude IS NOT NULL AND longitude IS NOT NULL AS has_coords, "
    "fare_rules_json, fee_info FROM parking_lots WHERE supports_realtime = TRUE"
)
# 靜態旗標不會因快照停更而改變；以官方時間仍新鮮的場站數判斷即時資料是否真的在進來。
# 讀 parking_lots 的最新官方時間，不掃快照表，避免把查詢要用的資料擠出快取。
_FRESH_LOTS_SQL = (
    "SELECT COUNT(*) AS fresh_lots FROM parking_lots "
    "WHERE latest_source_updated_at >= UTC_TIMESTAMP() - INTERVAL %s MINUTE"
)


def _connect():
    """與 database.get_connection 相同設定，另加連線與讀寫逾時。"""
    return pymysql.connect(
        host=Config.MYSQL_HOST, port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER, password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DATABASE, charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor, autocommit=False,
        connect_timeout=DB_TIMEOUT_SECONDS, read_timeout=DB_TIMEOUT_SECONDS,
        write_timeout=DB_TIMEOUT_SECONDS,
    )


def _check(name, ok, value, threshold):
    return {"name": name, "ok": bool(ok), "value": value, "threshold": threshold}


def _age_check(name, moment, limit, now):
    if moment is None:
        return _check(name, False, "no data", limit)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    age = round((now - moment).total_seconds() / 60, 1)
    return _check(name, age < limit, age, limit)


def _share_check(name, part, total, minimum):
    # 沒有即時停車場時分母為 0，視為失敗而非通過。
    share = round(part / total, 4) if total else None
    return _check(name, share is not None and share >= minimum, share, minimum)


def _shows_price(lot):
    """使用者看得到價格：單一時費或價格範圍。"""
    summary = build_fee_summary(
        lot["fare_rules_json"], lot["fee_info"], FEE_PROBE_ARRIVAL, "weekday")
    return summary["hourly_fee_value"] is not None or summary["fee_confidence"] == "range"


def _lot_checks(connection):
    with connection.cursor() as cursor:
        cursor.execute(_REALTIME_LOTS_SQL)
        rows = list(cursor.fetchall())
        cursor.execute(_FRESH_LOTS_SQL, (MAX_DATA_AGE_MIN,))
        fresh = list(cursor.fetchall())[0]["fresh_lots"]
    total = len(rows)
    return [
        _check("realtime_lot_count", fresh >= MIN_REALTIME_LOT_COUNT, fresh,
               MIN_REALTIME_LOT_COUNT),
        _share_check("coordinate_share", sum(bool(r["has_coords"]) for r in rows),
                     total, MIN_COORDINATE_SHARE),
        _share_check("fee_resolvable_share", sum(_shows_price(r) for r in rows),
                     total, MIN_FEE_RESOLVABLE_SHARE),
    ]


def _calendar_check(now):
    # 只要求當年：明年的行事曆政府年底才公布，提早要求會誤報。
    # 空檔、[] 或壞檔會讓 calendar_service 默默退回平日週末；用同一段程式讀出資料列才算通過。
    path = CALENDAR_DIR / f"{now.astimezone(TAIPEI).year}.json"
    return _check("calendar_file", bool(calendar_service._load_rows(path)),
                  str(path), "at least 1 row")


def run_checks(connection, now=None):
    """回傳檢查結果清單；任何資料庫錯誤都轉成 ok=false，不丟例外。"""
    now = now or datetime.now(timezone.utc)
    checks = []
    for name, fetch, limit in (
        ("data_freshness_min", database.fetch_latest_snapshot_time, MAX_DATA_AGE_MIN),
        ("collector_heartbeat_min", database.fetch_collector_heartbeat, MAX_HEARTBEAT_AGE_MIN),
    ):
        try:
            checks.append(_age_check(name, fetch(connection), limit, now))
        except Exception as exc:
            checks.append(_check(name, False, f"error: {exc}", limit))
    try:
        checks.extend(_lot_checks(connection))
    except Exception as exc:
        for name, limit in (("realtime_lot_count", MIN_REALTIME_LOT_COUNT),
                            ("coordinate_share", MIN_COORDINATE_SHARE),
                            ("fee_resolvable_share", MIN_FEE_RESOLVABLE_SHARE)):
            checks.append(_check(name, False, f"error: {exc}", limit))
    checks.append(_calendar_check(now))
    return checks


def _alert_text(failing_checks):
    if not failing_checks:
        return "停車雷達健康檢查已恢復"
    lines = [f"- {c['name']}：{c['value']}（門檻 {c['threshold']}）" for c in failing_checks]
    return "停車雷達健康檢查失敗：\n" + "\n".join(lines)


def _load_state(path):
    """讀不到或格式壞掉都當作第一次執行。"""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        alerted_at = datetime.fromisoformat(state["alerted_at"])
        # 沒有時區的時間無法和 now 相減，視同壞檔。
        if alerted_at.tzinfo is None:
            raise ValueError("naive alerted_at")
        return list(state["failing"]), alerted_at
    except Exception:
        return [], None


def notify(report, now):
    """失敗組合改變或持續失敗滿 6 小時才發 Telegram；發送失敗只寫 stderr，不影響結果。"""
    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat_id):
        return
    path = Path(os.getenv("HEALTHCHECK_STATE_FILE") or DEFAULT_STATE_FILE)
    failing_checks = [c for c in report["checks"] if not c["ok"]]
    failing = sorted(c["name"] for c in failing_checks)
    last_failing, alerted_at = _load_state(path)
    repeat_due = failing and (alerted_at is None or now - alerted_at >= ALERT_REPEAT)
    if failing == last_failing and not repeat_due:
        return
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": _alert_text(failing_checks)},
            timeout=TELEGRAM_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        path.write_text(json.dumps({"failing": failing, "alerted_at": now.isoformat()}),
                        encoding="utf-8")
    except Exception as exc:
        # requests 的錯誤訊息含完整 URL，必須先遮住 token 才能輸出。
        print(f"telegram alert failed: {str(exc).replace(token, '<redacted>')}", file=sys.stderr)


def main():
    now = datetime.now(timezone.utc)
    try:
        connection = _connect()
    except Exception as exc:
        checks = [_check("database_connection", False, f"error: {exc}", "connect")]
    else:
        try:
            checks = run_checks(connection, now)
        finally:
            # 讀取逾時後 pymysql 已強制關閉連線，再 close 會丟例外而吞掉報告。
            with contextlib.suppress(Exception):
                connection.close()
    report = {"ok": all(c["ok"] for c in checks), "checks": checks}
    print(json.dumps(report, ensure_ascii=False))
    notify(report, now)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
