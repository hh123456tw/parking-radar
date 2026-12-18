-- 即時查詢改讀 parking_lots 上的最新快照副本，不再每場站查一次 parking_snapshots。
-- 重複執行安全：欄位不存在才新增；回填只讓官方時間前進，部署時每次重跑也不會倒退。
SET @ddl = IF(
  (SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'parking_lots'
     AND COLUMN_NAME = 'latest_available_spaces') = 0,
  'ALTER TABLE parking_lots ADD COLUMN latest_available_spaces INT NULL AFTER source_updated_at',
  'SELECT 1');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @ddl = IF(
  (SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'parking_lots'
     AND COLUMN_NAME = 'latest_source_updated_at') = 0,
  'ALTER TABLE parking_lots ADD COLUMN latest_source_updated_at DATETIME NULL AFTER latest_available_spaces',
  'SELECT 1');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @ddl = IF(
  (SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'parking_lots'
     AND COLUMN_NAME = 'latest_captured_at') = 0,
  'ALTER TABLE parking_lots ADD COLUMN latest_captured_at DATETIME NULL AFTER latest_source_updated_at',
  'SELECT 1');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 每場站取官方時間最新的一筆；(lot_id, source_updated_at) 唯一，結果確定。
UPDATE parking_lots l
JOIN (SELECT lot_id, MAX(source_updated_at) AS source_updated_at
      FROM parking_snapshots GROUP BY lot_id) m ON m.lot_id = l.lot_id
JOIN parking_snapshots s
  ON s.lot_id = m.lot_id AND s.source_updated_at = m.source_updated_at
SET l.latest_available_spaces = s.available_spaces,
    l.latest_source_updated_at = s.source_updated_at,
    l.latest_captured_at = s.captured_at
WHERE l.latest_source_updated_at IS NULL
   OR l.latest_source_updated_at < s.source_updated_at;
