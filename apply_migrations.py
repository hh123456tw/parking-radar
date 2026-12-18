"""部署時依檔名順序套用 migrations/*.sql；每個檔案都必須可重複執行。

以 parking 身分透過 PyMySQL 執行，不用 mysql 命令列：其 \\! 指令能執行系統命令。
"""

from pathlib import Path

import pymysql
from pymysql.constants import CLIENT

from config import Config

MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def apply_all(connection, directory=MIGRATIONS):
    """逐檔執行並讀完每個結果集；任一陳述式失敗即拋出，回傳已套用的檔名。"""
    applied = []
    for path in sorted(directory.glob("*.sql")):
        with connection.cursor() as cursor:
            cursor.execute(path.read_text(encoding="utf-8"))
            while cursor.nextset():
                pass
        applied.append(path.name)
    return applied


def main():
    connection = pymysql.connect(
        host=Config.MYSQL_HOST, port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER, password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DATABASE, charset="utf8mb4",
        autocommit=True, client_flag=CLIENT.MULTI_STATEMENTS,
    )
    try:
        for name in apply_all(connection):
            print("MIGRATION_OK", name)
    finally:
        connection.close()


if __name__ == "__main__":
    main()
