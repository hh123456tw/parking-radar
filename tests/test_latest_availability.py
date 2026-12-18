"""最新格數行為測試：真的執行 insert_snapshots 與 fetch_current_lots 的 SQL。

sqlite 代替 MySQL：只把 MySQL 專用語法換成等價寫法，資料表欄位與 schema.sql 相同。
"""

import random
import sqlite3
from datetime import datetime, timedelta, timezone

import database
from analysis import bounding_box, haversine_m, rank_candidates
from config import Config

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

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None


class Connection:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE parking_lots (
                lot_id TEXT PRIMARY KEY, lot_name TEXT, district TEXT, address TEXT,
                operator_type TEXT, total_spaces INT DEFAULT 100, fee_info TEXT,
                fare_rules_json TEXT, facility_type TEXT, facility_source TEXT,
                service_time TEXT, latitude REAL, longitude REAL,
                supports_realtime BOOLEAN,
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


CENTER = (25.0375, 121.5637)


def lots_around(count, seed=7):
    """在中心 ±0.05° 內隨機放場站（約 5 km），一部分在半徑內、大部分在外。"""
    rng = random.Random(seed)
    return [(f"L{i}", CENTER[0] + rng.uniform(-0.05, 0.05),
             CENTER[1] + rng.uniform(-0.05, 0.05), rng.randint(0, 100))
            for i in range(count)]


def seeded(lots):
    connection = Connection()
    connection.db.executemany(
        "INSERT INTO parking_lots (lot_id, district, latitude, longitude, supports_realtime)"
        " VALUES (?, '信義區', ?, ?, TRUE)",
        [(lot_id, lat, lon) for lot_id, lat, lon, _ in lots])
    collect(connection, 5, *[(lot_id, spaces, 7) for lot_id, *_, spaces in lots])
    return connection


def test_bounding_box_keeps_ranked_result_identical():
    connection = seeded(lots_around(3000))
    box = bounding_box(*CENTER, Config.SEARCH_RADIUS_M)

    everything = database.fetch_current_lots(connection, None, 45)
    boxed = database.fetch_current_lots(connection, None, 45, box)

    assert len(boxed) < len(everything) / 5
    full = rank_candidates(everything, *CENTER, Config.SEARCH_RADIUS_M)
    assert len(full) > 20
    assert rank_candidates(boxed, *CENTER, Config.SEARCH_RADIUS_M) == full


def test_bounding_box_excludes_lots_outside_and_keeps_circle_edge():
    """反例：框外的場站不讀進來；剛好在半徑邊上的場站仍要讀到。"""
    radius = Config.SEARCH_RADIUS_M
    south, north, west, east = bounding_box(*CENTER, radius)
    # 正北、正東方距中心 1499.9 m：在圓內，只差 0.1 m 就超出半徑。
    edge_lat = CENTER[0] + (north - CENTER[0]) / 1.1 * 0.99993
    edge_lon = CENTER[1] + (east - CENTER[1]) / 1.1 * 0.99993
    assert radius - 0.5 < haversine_m(*CENTER, edge_lat, CENTER[1]) <= radius
    assert radius - 0.5 < haversine_m(*CENTER, CENTER[0], edge_lon) <= radius
    connection = seeded([
        ("NORTH_EDGE", edge_lat, CENTER[1], 5), ("EAST_EDGE", CENTER[0], edge_lon, 5),
        ("NORTH_OUT", north + 0.0001, CENTER[1], 5), ("WEST_OUT", CENTER[0], west - 0.0001, 5),
        ("CORNER_OUT", north - 0.0001, east - 0.0001, 5),
    ])

    rows = database.fetch_current_lots(connection, None, 45, (south, north, west, east))

    # 角落在框內但超過半徑：SQL 讀得到，rank_candidates 會排除。
    assert {row["lot_id"] for row in rows} == {"NORTH_EDGE", "EAST_EDGE", "CORNER_OUT"}
    assert {row["lot_id"] for row in rank_candidates(rows, *CENTER, radius)} == {
        "NORTH_EDGE", "EAST_EDGE"}


def test_current_data_times_are_citywide_and_none_when_all_expired():
    connection = Connection()
    assert database.fetch_current_data_times(connection, 180) == (None, None)
    collect(connection, 1, ("A", 5, 240))
    assert database.fetch_current_data_times(connection, 180) == (None, None)
    collect(connection, 1, ("B", 5, 10))
    official, collected = database.fetch_current_data_times(connection, 180)
    assert (official, collected) == (at(10), at(1))
