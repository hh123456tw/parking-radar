"""healthcheck 測試：每項檢查的通過、失敗與資料庫錯誤。"""

import json
from datetime import datetime, timedelta, timezone

import pytest

import database
import healthcheck

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


class FakeCursor:
    def __init__(self, rows, error=None):
        self.rows, self.error = rows, error

    def execute(self, sql, params=None):
        if self.error:
            raise self.error

    def fetchall(self):
        return self.rows

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class FakeConnection:
    def __init__(self, rows, error=None):
        self.rows, self.error, self.closed = rows, error, False

    def cursor(self):
        return FakeCursor(self.rows, self.error)

    def close(self):
        self.closed = True


def lots(total=100, coords=100, fares=100):
    return [{"total": total, "with_coords": coords, "with_fares": fares}]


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
    assert len(checks) == 4 and all(c["ok"] for c in checks)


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


@pytest.mark.parametrize("coords,ok", [(88, True), (85, True), (84, False), (0, False)])
def test_coordinate_share(monkeypatch, coords, ok):
    patch_times(monkeypatch)
    check = by_name(healthcheck.run_checks(FakeConnection(lots(coords=coords)), NOW))
    assert check["coordinate_share"]["ok"] is ok


@pytest.mark.parametrize("fares,ok", [(100, True), (50, True), (49, False), (0, False)])
def test_structured_fare_share(monkeypatch, fares, ok):
    patch_times(monkeypatch)
    check = by_name(healthcheck.run_checks(FakeConnection(lots(fares=fares)), NOW))
    assert check["structured_fare_share"]["ok"] is ok


def test_no_realtime_lots_fails_instead_of_dividing_by_zero(monkeypatch):
    patch_times(monkeypatch)
    checks = by_name(healthcheck.run_checks(FakeConnection(lots(0, 0, 0)), NOW))
    assert not checks["coordinate_share"]["ok"] and checks["coordinate_share"]["value"] is None


def test_db_error_is_reported_not_raised(monkeypatch):
    def boom(_c):
        raise RuntimeError("db down")
    monkeypatch.setattr(database, "fetch_latest_snapshot_time", boom)
    monkeypatch.setattr(database, "fetch_collector_heartbeat", boom)
    checks = healthcheck.run_checks(FakeConnection([], error=RuntimeError("db down")), NOW)
    assert len(checks) == 4
    assert all(not c["ok"] and "db down" in c["value"] for c in checks)


def test_main_prints_json_and_exit_codes(monkeypatch, capsys):
    patch_times(monkeypatch)
    conn = FakeConnection(lots())
    monkeypatch.setattr(database, "get_connection", lambda: conn)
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
    monkeypatch.setattr(database, "get_connection", refuse)
    assert healthcheck.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False and "refused" in report["checks"][0]["value"]
