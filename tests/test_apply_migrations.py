"""migration 執行器：依檔名順序執行，並讀完多陳述式的每個結果集。"""

from pathlib import Path

import apply_migrations


class Cursor:
    def __init__(self, log):
        self.log, self.pending = log, 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql):
        self.log.append(sql)
        self.pending = 2

    def nextset(self):
        self.pending -= 1
        return self.pending > 0


class Connection:
    def __init__(self):
        self.log = []

    def cursor(self):
        return Cursor(self.log)


def test_applies_sql_files_in_name_order(tmp_path):
    (tmp_path / "20261218_b.sql").write_text("SELECT 2;", encoding="utf-8")
    (tmp_path / "20260101_a.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("DROP TABLE x;", encoding="utf-8")
    connection = Connection()

    applied = apply_migrations.apply_all(connection, tmp_path)

    assert applied == ["20260101_a.sql", "20261218_b.sql"]
    assert connection.log == ["SELECT 1;", "SELECT 2;"]


def test_every_migration_is_guarded_for_reruns():
    """部署每次都重跑全部 migration：DDL 必須有存在檢查。"""
    for path in Path("migrations").glob("*.sql"):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip().upper()
            assert not stripped.startswith(("ALTER ", "DROP ", "CREATE INDEX")), path.name
            if stripped.startswith("CREATE TABLE"):
                assert "IF NOT EXISTS" in stripped, path.name
