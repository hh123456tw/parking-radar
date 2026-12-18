"""最新格數行為測試：真的執行 insert_snapshots 與 fetch_current_lots 的 SQL。

sqlite 代替 MySQL：只把 MySQL 專用語法換成等價寫法，資料表欄位與 schema.sql 相同。
"""

import sqlite3
from datetime import datetime, timedelta, timezone

import database

NOW = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def at(minutes_ago):
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")


class Cursor:
    def __init__(self, db):
        self.db, self.rowcount, self.result = db, 0, None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    @staticmethod
    def _sqlite(sql):
        return (sql.replace("ON DUPLICATE KEY UPDATE lot_id = VALUES(lot_id)",
                            "ON CONFLICT DO NOTHING")
                .replace("UTC_TIMESTAMP() - INTERVAL %s MINUTE",
                         "datetime('now', '-' || %s || ' minutes')")
                .replace("%s", "?"))

    def execute(self, sql, params=()):
        self.result = self.db.execute(self._sqlite(sql), params)

    def executemany(self, sql, values):
        self.rowcount = self.db.executemany(self._sqlite(sql), values).rowcount

    def fetchall(self):
        return [dict(row) for row in self.result.fetchall()]


class Connection:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE parking_lots (
                lot_id TEXT PRIMARY KEY, district TEXT, supports_realtime BOOLEAN,
                latest_available_spaces INT, latest_source_updated_at TEXT,
                latest_captured_at TEXT);
            CREATE TABLE parking_snapshots (
                snapshot_id INTEGER PRIMARY KEY, lot_id TEXT, available_spaces INT,
                source_updated_at TEXT, captured_at TEXT,
                UNIQUE (lot_id, source_updated_at));
            INSERT INTO parking_lots (lot_id, district, supports_realtime) VALUES
                ('A', '信義區', TRUE), ('B', '大安區', TRUE), ('C', '信義區', FALSE);
        """)

    def cursor(self):
        return Cursor(self.db)


def collect(connection, captured_minutes_ago, *rows):
    """模擬一輪 collector：rows 為 (lot_id, 格數, 官方時間幾分鐘前)。"""
    return database.insert_snapshots(connection, [
        {"lot_id": lot_id, "available_spaces": spaces,
         "source_updated_at": at(source_ago), "captured_at": at(captured_minutes_ago)}
        for lot_id, spaces, source_ago in rows])


def current(connection, district=None, freshness=45):
    return {row["lot_id"]: (row["available_spaces"], row["snapshot_updated_at"],
                            row["captured_at"])
            for row in database.fetch_current_lots(connection, district, freshness)}


def test_current_lots_come_from_latest_collection():
    connection = Connection()
    collect(connection, 30, ("A", 5, 32), ("B", 7, 32))
    collect(connection, 15, ("A", 9, 17), ("B", 3, 17))

    assert current(connection) == {"A": (9, at(17), at(15)), "B": (3, at(17), at(15))}
    # 歷史仍完整保存在快照表。
    assert connection.db.execute("SELECT COUNT(*) FROM parking_snapshots").fetchone()[0] == 4


def test_unchanged_official_time_keeps_first_captured_time():
    """官方時間不變時快照表不新增列，captured_at 也維持第一次收到的時間。"""
    connection = Connection()
    collect(connection, 30, ("A", 5, 32))
    inserted = collect(connection, 15, ("A", 5, 32))

    assert inserted == 0
    assert current(connection)["A"] == (5, at(32), at(30))


def test_stale_lots_are_excluded_by_official_time_not_capture_time():
    connection = Connection()
    # 官方資料凍結 4 小時，但 collector 剛剛才寫入。
    collect(connection, 1, ("A", 5, 240), ("B", 7, 10))

    assert set(current(connection)) == {"B"}
    assert set(current(connection, freshness=None)) == {"A", "B"}


def test_newer_capture_with_older_official_time_does_not_replace_fresher_value():
    """反例：後收集到但官方時間較舊的值不得蓋掉官方時間較新的值。"""
    connection = Connection()
    collect(connection, 20, ("A", 9, 22))
    collect(connection, 5, ("A", 1, 40))

    assert current(connection)["A"] == (9, at(22), at(20))


def test_lots_without_snapshot_or_realtime_flag_are_excluded():
    connection = Connection()
    collect(connection, 5, ("A", 5, 7), ("C", 2, 7))

    assert set(current(connection)) == {"A"}
    assert set(current(connection, freshness=None)) == {"A"}


def test_district_filter():
    connection = Connection()
    collect(connection, 5, ("A", 5, 7), ("B", 2, 7))

    assert set(current(connection, "大安區")) == {"B"}
