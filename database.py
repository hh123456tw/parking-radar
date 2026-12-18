"""集中管理 PyMySQL 連線與固定 SQL；所有外部值都以參數傳入。"""

import logging

import pymysql

from config import Config

logger = logging.getLogger(__name__)


def get_connection():
    """建立 UTF-8、DictCursor、手動交易的 MySQL 連線。"""
    return pymysql.connect(
        host=Config.MYSQL_HOST, port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER, password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DATABASE, charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor, autocommit=False,
    )


def upsert_parking_lots(connection, lots):
    """以官方 lot_id 批次新增或更新基本資料，回傳受影響列數。"""
    sql = """
        INSERT INTO parking_lots
            (lot_id, lot_name, district, address, operator_type,
             total_spaces, fee_info, fare_rules_json,
             facility_type, facility_source, metadata_checked_at,
             service_time, latitude, longitude,
             supports_realtime, source_updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            lot_name=VALUES(lot_name), district=VALUES(district),
            address=VALUES(address), operator_type=VALUES(operator_type),
            total_spaces=VALUES(total_spaces), fee_info=VALUES(fee_info),
            -- 官方費率規則跟隨資料更新。
            fare_rules_json=VALUES(fare_rules_json),
            service_time=VALUES(service_time), latitude=VALUES(latitude),
            longitude=VALUES(longitude),
            supports_realtime=VALUES(supports_realtime),
            source_updated_at=VALUES(source_updated_at),
            -- 設施型態依優先序 manual > official > osm > unknown 保留。
            facility_type = CASE
                WHEN parking_lots.facility_source = 'manual'
                     THEN parking_lots.facility_type
                WHEN VALUES(facility_source) = 'official'
                     AND COALESCE(parking_lots.facility_source, 'unknown') IN ('osm', 'unknown')
                     THEN VALUES(facility_type)
                WHEN VALUES(facility_source) = 'manual'
                     THEN VALUES(facility_type)
                ELSE parking_lots.facility_type
            END,
            facility_source = CASE
                WHEN parking_lots.facility_source = 'manual'
                     THEN parking_lots.facility_source
                WHEN VALUES(facility_source) = 'official'
                     AND COALESCE(parking_lots.facility_source, 'unknown') IN ('osm', 'unknown')
                     THEN VALUES(facility_source)
                WHEN VALUES(facility_source) = 'manual'
                     THEN VALUES(facility_source)
                ELSE parking_lots.facility_source
            END
    """
    keys = ("lot_id", "lot_name", "district", "address", "operator_type",
            "total_spaces", "fee_info", "fare_rules_json",
            "facility_type", "facility_source", "metadata_checked_at",
            "service_time", "latitude", "longitude",
            "supports_realtime", "source_updated_at")
    values = [tuple(row.get(key) for key in keys) for row in lots]
    with connection.cursor() as cursor:
        cursor.executemany(sql, values)
        return cursor.rowcount


def insert_snapshots(connection, snapshots):
    """批次新增快照，並在同一交易更新 parking_lots 的最新格數；回傳快照受影響列數。

    同場站與官方時間重複時不重複累積。最新格數只在官方時間更新時前進，
    官方時間不變時保留第一次收到的 captured_at，與快照表去重一致。
    """
    sql = """
        INSERT INTO parking_snapshots
            (lot_id, available_spaces, source_updated_at, captured_at)
        VALUES (%s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE lot_id = VALUES(lot_id)
    """
    latest_sql = """
        UPDATE parking_lots
        SET latest_available_spaces = %s, latest_source_updated_at = %s,
            latest_captured_at = %s
        WHERE lot_id = %s
          AND (latest_source_updated_at IS NULL OR latest_source_updated_at < %s)
    """
    values = [(
        row["lot_id"], row["available_spaces"],
        row["source_updated_at"], row["captured_at"],
    ) for row in snapshots]
    with connection.cursor() as cursor:
        cursor.executemany(sql, values)
        inserted = cursor.rowcount
        cursor.executemany(latest_sql, [
            (spaces, source_at, captured_at, lot_id, source_at)
            for lot_id, spaces, source_at, captured_at in values])
        return inserted


def fetch_latest_snapshot_time(connection):
    """回傳最新快照的官方時間（UTC）；完全沒有快照時回傳 None。

    新鮮度以官方 source_updated_at 判斷而非 captured_at：官方資料凍結時，
    清理後重新寫入的舊值 captured_at 是現在，但官方時間仍是舊的。
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT source_updated_at FROM parking_snapshots "
            "ORDER BY snapshot_id DESC LIMIT 1"
        )
        rows = list(cursor.fetchall())
        row = rows[0] if rows else None
        return row.get("source_updated_at") if row else None


def fetch_collector_heartbeat(connection):
    """回傳 collector 最後成功時間（UTC）；無心跳或舊資料庫尚無此表時回傳 None。"""
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT last_success_at FROM collector_heartbeat WHERE id = 1")
            rows = list(cursor.fetchall())
    except pymysql.err.ProgrammingError as exc:
        # 1146 = 資料表不存在，視同沒有心跳。
        if exc.args[0] != 1146:
            raise
        return None
    return rows[0].get("last_success_at") if rows else None


def upsert_collector_heartbeat(connection, succeeded_at):
    """在 collector 交易內記錄最後成功時間；舊資料庫尚無此表時略過不中斷收集。"""
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO collector_heartbeat (id, last_success_at) "
                "VALUES (1, %s) "
                "ON DUPLICATE KEY UPDATE last_success_at = VALUES(last_success_at)",
                (succeeded_at,),
            )
    except pymysql.err.ProgrammingError as exc:
        # 1146 = 資料表不存在；只回滾此陳述式，同交易的快照照常提交。
        if exc.args[0] != 1146:
            raise
        logger.warning("collector_heartbeat 資料表不存在，請套用 migration")


def fetch_oldest_snapshot_time(connection):
    """依 captured_at 索引取得最早快照；空表回傳 None。"""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT captured_at FROM parking_snapshots "
            "ORDER BY captured_at LIMIT 1"
        )
        row = cursor.fetchone()
        return row.get("captured_at") if row else None


def iter_snapshot_archive_rows(connection, start_utc, end_utc,
                               fetch_size=2000):
    """以伺服器端游標串流單日訓練欄位，避免一次載入全部資料。"""
    if fetch_size <= 0:
        raise ValueError("fetch_size must be positive")
    sql = """
        SELECT s.lot_id, l.lot_name, l.district, l.total_spaces,
               s.available_spaces, s.source_updated_at, s.captured_at
        FROM parking_snapshots s
        JOIN parking_lots l ON l.lot_id = s.lot_id
        WHERE s.captured_at >= %s AND s.captured_at < %s
        ORDER BY s.captured_at, s.lot_id
    """
    with connection.cursor(pymysql.cursors.SSDictCursor) as cursor:
        cursor.execute(sql, (start_utc, end_utc))
        while True:
            rows = cursor.fetchmany(fetch_size)
            if not rows:
                return
            yield from rows


# 只取呼叫端（query_service、analysis、fee_service、walking_service）讀的欄位：
# PyMySQL 解碼成本與列數 × 欄數成正比。
_CURRENT_LOT_COLUMNS = """
    l.lot_id, l.lot_name, l.district, l.address, l.operator_type,
    l.total_spaces, l.fee_info, l.fare_rules_json,
    l.facility_type, l.facility_source, l.service_time,
    l.latitude, l.longitude,
    l.latest_available_spaces AS available_spaces,
    l.latest_source_updated_at AS snapshot_updated_at,
    l.latest_captured_at AS captured_at
"""
_CURRENT_LOT_FILTER = """
    FROM parking_lots l
    WHERE l.supports_realtime = TRUE
      AND l.latest_source_updated_at IS NOT NULL
"""


def _current_lot_conditions(freshness_minutes):
    if freshness_minutes is None:
        return "", []
    # 以官方時間判斷新鮮度，凍結資料即使剛寫入也視為過期。
    return (" AND l.latest_source_updated_at >= "
            "UTC_TIMESTAMP() - INTERVAL %s MINUTE", [freshness_minutes])


def fetch_current_lots(connection, district=None, freshness_minutes=45, box=None):
    """取得每場站最新快照；只讀 parking_lots，不受快照表快取狀態影響。

    freshness_minutes=None 時允許舊資料。box=(南, 北, 西, 東) 時只取框內場站。
    """
    conditions, params = _current_lot_conditions(freshness_minutes)
    sql = "SELECT" + _CURRENT_LOT_COLUMNS + _CURRENT_LOT_FILTER + conditions
    if district:
        sql += " AND l.district = %s"
        params.append(district)
    if box is not None:
        sql += (" AND l.latitude BETWEEN %s AND %s"
                " AND l.longitude BETWEEN %s AND %s")
        params.extend(box)
    with connection.cursor() as cursor:
        cursor.execute(sql, tuple(params))
        return list(cursor.fetchall())


def fetch_current_data_times(connection, freshness_minutes):
    """全市可用即時場站的最新官方時間與抓取時間；沒有時兩者皆為 None。

    方框查詢只讀到附近場站，畫面上的資料時間與「資料過期」判斷都要看全市。
    """
    conditions, params = _current_lot_conditions(freshness_minutes)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT MAX(l.latest_source_updated_at) AS official_data_at,"
            " MAX(l.latest_captured_at) AS collected_at"
            + _CURRENT_LOT_FILTER + conditions, tuple(params))
        row = cursor.fetchone()
    return row["official_data_at"], row["collected_at"]


def delete_snapshot_range_batch(connection, start_utc, end_utc,
                                batch_size=10000):
    """分批刪除單一半開 UTC 日期區間，縮短每次交易持鎖時間。"""
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    if batch_size > 10000:
        raise ValueError("batch_size must be at most 10000")
    sql = """
        DELETE FROM parking_snapshots
        WHERE captured_at >= %s AND captured_at < %s
        ORDER BY captured_at
        LIMIT %s
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, (start_utc, end_utc, batch_size))
        return cursor.rowcount


def fetch_history(connection, lot_id, start_utc, end_utc):
    """取得單一停車場指定 UTC 區間的格數及總格數。"""
    sql = """
        SELECT s.lot_id, s.available_spaces, s.captured_at, l.total_spaces
        FROM parking_snapshots s
        JOIN parking_lots l ON l.lot_id = s.lot_id
        WHERE s.lot_id = %s AND s.captured_at BETWEEN %s AND %s
        ORDER BY s.captured_at
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, (lot_id, start_utc, end_utc))
        return list(cursor.fetchall())


def fetch_matching_history(connection, lot_ids, start_utc, end_utc):
    """一次取得候選場站歷史，避免每個場站各查一次造成 N+1。"""
    if not lot_ids:
        return []
    placeholders = ",".join(["%s"] * len(lot_ids))
    sql = f"""
        SELECT s.lot_id, s.available_spaces, s.captured_at, l.total_spaces
        FROM parking_snapshots s
        JOIN parking_lots l ON l.lot_id = s.lot_id
        WHERE s.lot_id IN ({placeholders})
          AND s.captured_at BETWEEN %s AND %s
        ORDER BY s.lot_id, s.captured_at
    """
    params = tuple(lot_ids) + (start_utc, end_utc)
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return list(cursor.fetchall())


def get_cached_geocode(connection, normalized_address):
    """依主鍵查詢地址快取；不存在時回傳 None。"""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT * FROM geocode_cache WHERE normalized_address = %s",
            (normalized_address,),
        )
        rows = list(cursor.fetchall())
        return rows[0] if rows else None


def save_cached_geocode(connection, result):
    """新增或更新地址快取，呼叫端負責 commit 或 rollback。"""
    sql = """
        INSERT INTO geocode_cache
            (normalized_address, display_address, latitude, longitude, cached_at)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE display_address=VALUES(display_address),
            latitude=VALUES(latitude), longitude=VALUES(longitude),
            cached_at=VALUES(cached_at)
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, (
            result["normalized_address"], result["display_address"],
            result["latitude"], result["longitude"], result["cached_at"],
        ))


def fetch_parking_metadata_candidates(connection):
    """取出型態同步所需的場站候選：含座標與現有型態來源。"""
    sql = """
        SELECT lot_id, lot_name, latitude, longitude,
               facility_type, facility_source
        FROM parking_lots
    """
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return list(cursor.fetchall())


def update_parking_metadata(connection, updates):
    """以單一參數化批次寫入型態與檢查時間，lot_id 只經由參數傳入。"""
    sql = """
        UPDATE parking_lots
        SET facility_type = %s, facility_source = %s, metadata_checked_at = %s
        WHERE lot_id = %s
    """
    values = [(
        row["facility_type"], row["facility_source"],
        row["metadata_checked_at"], row["lot_id"],
    ) for row in updates]
    with connection.cursor() as cursor:
        cursor.executemany(sql, values)
        return cursor.rowcount
