"""以 parking 身分在 VM 執行的健康檢查：印出一行 JSON，全部通過回傳 0，否則 1。"""

import json
import sys
from datetime import datetime, timezone

import database

# 官方資料凍結過 25 天；快照每 15 分鐘寫一次，60 分鐘足以容忍數次失敗。
MAX_DATA_AGE_MIN = 60
# collector 每 15 分鐘跑一次，30 分鐘代表至少錯過一輪。
MAX_HEARTBEAT_AGE_MIN = 30
# 目前 88.6%；TWD97 修正後約 100%，低於 85% 代表座標又大量遺失。
MIN_COORDINATE_SHARE = 0.85
# 費率格式曾無聲改版，結構化費率低於一半就是解析壞了。
MIN_STRUCTURED_FARE_SHARE = 0.50

_LOT_SHARES_SQL = (
    "SELECT COUNT(*) AS total, "
    "COALESCE(SUM(latitude IS NOT NULL AND longitude IS NOT NULL), 0) AS with_coords, "
    "COALESCE(SUM(fare_rules_json IS NOT NULL), 0) AS with_fares "
    "FROM parking_lots WHERE supports_realtime = TRUE"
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
        with connection.cursor() as cursor:
            cursor.execute(_LOT_SHARES_SQL)
            row = cursor.fetchall()[0]
        total = int(row["total"])
        checks.append(_share_check(
            "coordinate_share", int(row["with_coords"]), total, MIN_COORDINATE_SHARE))
        checks.append(_share_check(
            "structured_fare_share", int(row["with_fares"]), total, MIN_STRUCTURED_FARE_SHARE))
    except Exception as exc:
        for name, limit in (("coordinate_share", MIN_COORDINATE_SHARE),
                            ("structured_fare_share", MIN_STRUCTURED_FARE_SHARE)):
            checks.append(_check(name, False, f"error: {exc}", limit))
    return checks


def main():
    try:
        connection = database.get_connection()
    except Exception as exc:
        checks = [_check("database_connection", False, f"error: {exc}", "connect")]
    else:
        try:
            checks = run_checks(connection)
        finally:
            connection.close()
    report = {"ok": all(c["ok"] for c in checks), "checks": checks}
    # 之後要發通知，只需在這一行後面轉送 report（email / Telegram / healthchecks.io）。
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
