"""healthcheck 測試：每項檢查的通過、失敗與資料庫錯誤。"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pymysql
import pytest

import database
import healthcheck

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


class FakeCursor:
    def __init__(self, rows, error=None, fresh=None):
        self.rows, self.error, self.fresh, self.sql = rows, error, fresh, ""

    def execute(self, sql, params=None):
        if self.error:
            raise self.error
        self.sql = sql

    def fetchall(self):
        if "parking_snapshots" in self.sql:
            return [{"fresh_lots": self.fresh}]
        return self.rows

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class FakeConnection:
    """fresh 是近 60 分鐘有新快照的場站數；預設等於靜態即時場站數。"""

    def __init__(self, rows, error=None, fresh=None):
        self.rows, self.error, self.closed = rows, error, False
        self.fresh = len(rows) if fresh is None else fresh

    def cursor(self):
        return FakeCursor(self.rows, self.error, self.fresh)

    def close(self):
        self.closed = True


EXACT = "小型車每小時30元"
RANGE = "08:00-18:00每小時30元，18:00-08:00每小時20元"
UNPARSED = "費率依現場公告"


def lot(coords=True, fee_info=EXACT, fare_rules_json=None):
    return {"has_coords": int(coords), "fare_rules_json": fare_rules_json, "fee_info": fee_info}


def lots(total=1200, coords=None, priced=None):
    """前 coords 筆有座標、前 priced 筆顯示得出價格；預設全部都有。"""
    coords = total if coords is None else coords
    priced = total if priced is None else priced
    return [lot(i < coords, EXACT if i < priced else UNPARSED) for i in range(total)]


@pytest.fixture(autouse=True)
def calendar_dir(tmp_path, monkeypatch):
    (tmp_path / "2026.json").write_text(
        '[{"date": "20261212", "isHoliday": true}]', encoding="utf-8")
    monkeypatch.setattr(healthcheck, "CALENDAR_DIR", tmp_path)
    return tmp_path


def patch_times(monkeypatch, snapshot_age=5, heartbeat_age=5):
    def at(minutes):
        return None if minutes is None else (NOW - timedelta(minutes=minutes)).replace(tzinfo=None)
    monkeypatch.setattr(database, "fetch_latest_snapshot_time", lambda _c: at(snapshot_age))
    monkeypatch.setattr(database, "fetch_collector_heartbeat", lambda _c: at(heartbeat_age))


def by_name(checks):
    return {c["name"]: c for c in checks}


def test_all_checks_pass(monkeypatch):
    patch_times(monkeypatch)
    checks = healthcheck.run_checks(FakeConnection(lots()), NOW)
    assert len(checks) == 6 and all(c["ok"] for c in checks)


@pytest.mark.parametrize("age,ok", [(59, True), (60, False), (3 * 24 * 60, False)])
def test_data_freshness_boundary(monkeypatch, age, ok):
    patch_times(monkeypatch, snapshot_age=age)
    check = by_name(healthcheck.run_checks(FakeConnection(lots()), NOW))["data_freshness_min"]
    assert check["ok"] is ok


@pytest.mark.parametrize("age,ok", [(29, True), (30, False), (None, False)])
def test_heartbeat_boundary_and_missing(monkeypatch, age, ok):
    patch_times(monkeypatch, heartbeat_age=age)
    check = by_name(healthcheck.run_checks(FakeConnection(lots()), NOW))["collector_heartbeat_min"]
    assert check["ok"] is ok


@pytest.mark.parametrize("coords,ok", [(1056, True), (1020, True), (1019, False), (0, False)])
def test_coordinate_share(monkeypatch, coords, ok):
    patch_times(monkeypatch)
    check = by_name(healthcheck.run_checks(FakeConnection(lots(coords=coords)), NOW))
    assert check["coordinate_share"]["ok"] is ok


@pytest.mark.parametrize("fresh,ok", [(1073, True), (900, True), (899, False), (0, False)])
def test_realtime_lot_count_counts_fresh_snapshots(monkeypatch, fresh, ok):
    patch_times(monkeypatch)
    check = by_name(healthcheck.run_checks(FakeConnection(lots(), fresh=fresh), NOW))
    assert check["realtime_lot_count"]["ok"] is ok and check["realtime_lot_count"]["value"] == fresh


def sqlite_connection(fresh, stale):
    """真的執行 healthcheck 的 SQL：MySQL 的 UTC_TIMESTAMP() 換成 sqlite 的 datetime('now')。"""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(
        "CREATE TABLE parking_lots (lot_id TEXT, supports_realtime BOOLEAN, latitude REAL,"
        " longitude REAL, fare_rules_json TEXT, fee_info TEXT);"
        "CREATE TABLE parking_snapshots (lot_id TEXT, source_updated_at TEXT);")
    db.executemany("INSERT INTO parking_lots VALUES (?, TRUE, 25.03, 121.56, NULL, ?)",
                   [(str(i), EXACT) for i in range(fresh + stale)])
    now = datetime.now(timezone.utc)
    for i in range(fresh + stale):
        age = timedelta(minutes=5) if i < fresh else timedelta(hours=4)
        db.execute("INSERT INTO parking_snapshots VALUES (?, ?)",
                   (str(i), (now - age).strftime("%Y-%m-%d %H:%M:%S")))

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, sql, params=()):
            sql = sql.replace("UTC_TIMESTAMP() - INTERVAL %s MINUTE",
                              "datetime('now', '-' || ? || ' minutes')")
            self.result = db.execute(sql, params)

        def fetchall(self):
            return [dict(row) for row in self.result.fetchall()]

    return type("Conn", (), {"cursor": lambda _self: Cursor()})()


@pytest.mark.parametrize("fresh,stale,ok", [(1, 1199, False), (1073, 127, True)])
def test_stale_snapshots_fail_although_static_flags_say_realtime(monkeypatch, fresh, stale, ok):
    # 1200 場都標成即時，但只有 1 場有新快照：靜態旗標會誤判為正常。
    patch_times(monkeypatch)
    check = by_name(healthcheck.run_checks(sqlite_connection(fresh, stale),
                                           datetime.now(timezone.utc)))["realtime_lot_count"]
    assert check["value"] == fresh and check["ok"] is ok


def test_fee_resolvable_share_counts_what_users_see(monkeypatch):
    # 單一時費與價格範圍算看得到價格；無法解析、沒有費率文字都不算。
    patch_times(monkeypatch)
    rows = [lot(fee_info=EXACT), lot(fee_info=RANGE), lot(fee_info=UNPARSED), lot(fee_info=None)]
    check = by_name(healthcheck.run_checks(FakeConnection(rows), NOW))["fee_resolvable_share"]
    assert check["value"] == 0.5


@pytest.mark.parametrize("priced,ok", [(1200, True), (600, True), (599, False)])
def test_fee_resolvable_share_threshold(monkeypatch, priced, ok):
    patch_times(monkeypatch)
    monkeypatch.setattr(healthcheck, "MIN_FEE_RESOLVABLE_SHARE", 0.5)
    check = by_name(healthcheck.run_checks(FakeConnection(lots(priced=priced)), NOW))
    assert check["fee_resolvable_share"]["ok"] is ok


def test_fee_format_change_fails_even_with_non_null_fare_json(monkeypatch):
    # PAYEX 改版時欄位仍非 NULL，但沒有任何價格解析得出來。
    patch_times(monkeypatch)
    monkeypatch.setattr(healthcheck, "MIN_FEE_RESOLVABLE_SHARE", 0.5)
    rows = [lot(fee_info=UNPARSED, fare_rules_json='{"new":"format"}')] * 1200
    check = by_name(healthcheck.run_checks(FakeConnection(rows), NOW))["fee_resolvable_share"]
    assert check["value"] == 0 and not check["ok"]


def test_no_realtime_lots_fails_instead_of_dividing_by_zero(monkeypatch):
    patch_times(monkeypatch)
    checks = by_name(healthcheck.run_checks(FakeConnection([]), NOW))
    for name in ("coordinate_share", "fee_resolvable_share"):
        assert not checks[name]["ok"] and checks[name]["value"] is None


def test_calendar_file_missing_fails(monkeypatch, calendar_dir):
    patch_times(monkeypatch)
    (calendar_dir / "2026.json").unlink()
    check = by_name(healthcheck.run_checks(FakeConnection(lots()), NOW))["calendar_file"]
    assert not check["ok"] and check["value"].endswith("2026.json")


@pytest.mark.parametrize("content", ["[]", "<<<garbage", ""])
def test_calendar_file_without_rows_fails(monkeypatch, calendar_dir, content):
    # 這些內容會讓 calendar_service 默默退回只分平日週末。
    patch_times(monkeypatch)
    (calendar_dir / "2026.json").write_text(content, encoding="utf-8")
    check = by_name(healthcheck.run_checks(FakeConnection(lots()), NOW))["calendar_file"]
    assert not check["ok"]


def test_calendar_year_follows_taipei_not_utc(monkeypatch):
    # UTC 12/31 16:30 已是臺北 1/1：要的是 2027.json，不是 2026.json。
    patch_times(monkeypatch)
    new_year = datetime(2026, 12, 31, 16, 30, tzinfo=timezone.utc)
    check = by_name(healthcheck.run_checks(FakeConnection(lots()), new_year))["calendar_file"]
    assert not check["ok"] and check["value"].endswith("2027.json")


def test_db_error_is_reported_not_raised(monkeypatch):
    def boom(_c):
        raise RuntimeError("db down")
    monkeypatch.setattr(database, "fetch_latest_snapshot_time", boom)
    monkeypatch.setattr(database, "fetch_collector_heartbeat", boom)
    checks = healthcheck.run_checks(FakeConnection([], error=RuntimeError("db down")), NOW)
    db_checks = [c for c in checks if c["name"] != "calendar_file"]
    assert len(db_checks) == 5
    assert all(not c["ok"] and "db down" in c["value"] for c in db_checks)


def test_read_timeout_becomes_failed_check(monkeypatch):
    patch_times(monkeypatch)
    timeout = pymysql.err.OperationalError(2013, "Lost connection to MySQL server (timed out)")
    checks = by_name(healthcheck.run_checks(FakeConnection([], error=timeout), NOW))
    assert not checks["realtime_lot_count"]["ok"]
    assert "timed out" in checks["realtime_lot_count"]["value"]


def test_connect_uses_bounded_timeouts(monkeypatch):
    seen = {}
    monkeypatch.setattr(pymysql, "connect", lambda **kw: seen.update(kw))
    healthcheck._connect()
    for key in ("connect_timeout", "read_timeout", "write_timeout"):
        assert 0 < seen[key] <= 30


def test_main_prints_json_and_exit_codes(monkeypatch, capsys):
    patch_times(monkeypatch)
    conn = FakeConnection(lots())
    monkeypatch.setattr(healthcheck, "_connect", lambda: conn)
    fake_dt = type("D", (), {"now": staticmethod(lambda _tz: NOW)})
    monkeypatch.setattr(healthcheck, "datetime", fake_dt)
    assert healthcheck.main() == 0 and conn.closed
    assert json.loads(capsys.readouterr().out)["ok"] is True

    patch_times(monkeypatch, snapshot_age=999)
    assert healthcheck.main() == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_main_connection_failure_exits_1(monkeypatch, capsys):
    def refuse():
        raise OSError("refused")
    monkeypatch.setattr(healthcheck, "_connect", refuse)
    assert healthcheck.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False and "refused" in report["checks"][0]["value"]


def test_main_still_reports_when_close_fails_after_timeout(monkeypatch, capsys):
    # 逾時後 pymysql 已關閉連線，close 再丟例外也要印出報告並 exit 1。
    patch_times(monkeypatch)
    conn = FakeConnection([], error=pymysql.err.OperationalError(2013, "timed out"))

    def already_closed():
        raise pymysql.err.Error("Already closed")
    conn.close = already_closed
    monkeypatch.setattr(healthcheck, "_connect", lambda: conn)
    assert healthcheck.main() == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


TOKEN = "123456:SECRET-token"


@pytest.fixture(autouse=True)
def no_telegram_env(monkeypatch):
    # config 會載入本機 .env；測試不得用真的 token 發出訊息。
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)


@pytest.fixture
def telegram(monkeypatch, tmp_path):
    state = tmp_path / "state.json"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("HEALTHCHECK_STATE_FILE", str(state))
    sent = []

    class Response:
        def raise_for_status(self):
            pass

    def post(url, json, timeout):
        sent.append({"url": url, "text": json["text"], "chat_id": json["chat_id"]})
        return Response()
    monkeypatch.setattr(healthcheck.requests, "post", post)
    return sent, state


def report(*failing):
    checks = [{"name": "data_freshness_min", "ok": "data_freshness_min" not in failing,
               "value": 120.0, "threshold": 60},
              {"name": "calendar_file", "ok": "calendar_file" not in failing,
               "value": "/x/2026.json", "threshold": "exists"}]
    return {"ok": not failing, "checks": checks}


def test_alert_dedup_repeat_and_recovery(telegram):
    sent, _state = telegram
    healthcheck.notify(report("data_freshness_min"), NOW)
    assert len(sent) == 1 and "data_freshness_min：120.0（門檻 60）" in sent[0]["text"]
    assert "calendar_file" not in sent[0]["text"] and sent[0]["chat_id"] == "42"

    healthcheck.notify(report("data_freshness_min"), NOW + timedelta(minutes=15))
    healthcheck.notify(report("data_freshness_min"), NOW + timedelta(hours=5, minutes=59))
    assert len(sent) == 1

    healthcheck.notify(report("data_freshness_min"), NOW + timedelta(hours=6))
    assert len(sent) == 2

    healthcheck.notify(report("data_freshness_min", "calendar_file"),
                       NOW + timedelta(hours=6, minutes=15))
    assert len(sent) == 3 and "calendar_file" in sent[2]["text"]

    healthcheck.notify(report(), NOW + timedelta(hours=7))
    healthcheck.notify(report(), NOW + timedelta(hours=20))
    assert len(sent) == 4 and sent[3]["text"] == "停車雷達健康檢查已恢復"


def test_first_run_all_ok_sends_nothing(telegram):
    sent, _state = telegram
    healthcheck.notify(report(), NOW)
    assert sent == []


@pytest.mark.parametrize("missing", ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"])
def test_missing_env_sends_nothing(telegram, monkeypatch, missing):
    sent, state = telegram
    monkeypatch.delenv(missing)
    healthcheck.notify(report("data_freshness_min"), NOW)
    assert sent == [] and not state.exists()


@pytest.mark.parametrize("content", ["{not json", '{"failing": []}',
                                     '{"failing": [], "alerted_at": "2026-12-12T00:00:00"}'])
def test_corrupt_state_file_is_first_run(telegram, content):
    sent, state = telegram
    state.write_text(content, encoding="utf-8")
    healthcheck.notify(report("data_freshness_min"), NOW)
    assert len(sent) == 1
    assert json.loads(state.read_text(encoding="utf-8"))["failing"] == ["data_freshness_min"]


def test_send_failure_keeps_exit_code_and_hides_token(telegram, monkeypatch, capsys):
    _sent, state = telegram

    def fail(url, json, timeout):
        raise healthcheck.requests.ConnectionError(f"cannot reach {url}")
    monkeypatch.setattr(healthcheck.requests, "post", fail)

    class FixedNow(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(healthcheck, "datetime", FixedNow)
    patch_times(monkeypatch, snapshot_age=999)
    monkeypatch.setattr(healthcheck, "_connect", lambda: FakeConnection(lots()))
    assert healthcheck.main() == 1
    out, err = capsys.readouterr()
    assert json.loads(out)["ok"] is False
    assert "telegram alert failed" in err and "<redacted>" in err
    assert TOKEN not in out and TOKEN not in err
    # 沒發成功就不記狀態，下一輪會重試。
    assert not state.exists()

    patch_times(monkeypatch)
    assert healthcheck.main() == 0
