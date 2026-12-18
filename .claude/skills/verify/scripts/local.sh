#!/usr/bin/env bash
# 本機驗證環境：專用 MySQL 容器 + Flask。用法：local.sh up|doctor|down|env
# 不讀也不改 repo 的 .env：環境變數優先，load_dotenv() 不會覆蓋已設定的值。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../../.." && pwd)"
STATE="$ROOT/output/verify/.state"
CONTAINER=parking-verify-mysql
DB_PORT=3317
APP_PORT=5057
PY="$ROOT/.venv/Scripts/python"; [ -x "$PY" ] || PY="$ROOT/.venv/bin/python"
mkdir -p "$STATE"

export_env() {
  export MYSQL_HOST=127.0.0.1 MYSQL_PORT=$DB_PORT MYSQL_USER=root MYSQL_PASSWORD=verify
  export MYSQL_DATABASE=parking_hell FLASK_SECRET_KEY=verify-only-not-secret
  export SESSION_COOKIE_SECURE=0 ANALYTICS_ENABLED=0
  export PYTHONUTF8=1
}

mysql_ok() { docker exec "$CONTAINER" mysql -h127.0.0.1 -uroot -pverify -N -e "SELECT 1" parking_hell >/dev/null 2>&1; }

# Windows 的子程序會繼承呼叫端的輸出管線，讓 `local.sh up | tail` 永遠等不到結束；
# 所以在 Windows 用 Start-Process 脫離，記下 Windows PID 給 down 用。
start_flask() {
  if command -v powershell.exe >/dev/null 2>&1; then
    powershell.exe -NoProfile -Command "\$p = Start-Process -FilePath '$(cygpath -w "$PY")' \
      -ArgumentList '-m','flask','--app','app','run','--port','$APP_PORT' \
      -WorkingDirectory '$(cygpath -w "$ROOT")' -WindowStyle Hidden -PassThru \
      -RedirectStandardOutput '$(cygpath -w "$STATE/flask.out")' \
      -RedirectStandardError '$(cygpath -w "$STATE/flask.log")'; \
      Set-Content -Encoding ascii -Path '$(cygpath -w "$STATE/flask.winpid")' -Value \$p.Id" \
      </dev/null >/dev/null 2>&1
  else
    (cd "$ROOT" && setsid nohup "$PY" -m flask --app app run --port $APP_PORT \
      </dev/null > "$STATE/flask.log" 2>&1 & echo $! > "$STATE/flask.pid")
  fi
}

up() {
  export_env
  if [ -z "$(docker ps -q -f name=^${CONTAINER}$)" ]; then
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
    docker run -d --name "$CONTAINER" -e MYSQL_ROOT_PASSWORD=verify -e MYSQL_DATABASE=parking_hell \
      -p $DB_PORT:3306 mysql:8 >/dev/null
  fi
  # 初始化期間只開 socket；TCP 連得上才代表 init 腳本跑完。
  for _ in $(seq 1 90); do mysql_ok && break; sleep 2; done
  mysql_ok || { echo "MYSQL_NOT_READY"; exit 1; }
  docker exec -i "$CONTAINER" mysql -h127.0.0.1 -uroot -pverify parking_hell < "$ROOT/schema.sql" 2>/dev/null
  (cd "$ROOT" && "$PY" apply_migrations.py | tail -1)
  # 用真實官方資料填一輪；這是 app 的正常資料來源。
  (cd "$ROOT" && "$PY" collector.py --once | tail -1)
  if [ -f "$STATE/flask.winpid" ] && curl -fsS "http://127.0.0.1:$APP_PORT/health" >/dev/null 2>&1; then
    echo "FLASK_ALREADY_UP"; else
    start_flask
    for _ in $(seq 1 30); do curl -fsS "http://127.0.0.1:$APP_PORT/health" >/dev/null 2>&1 && break; sleep 1; done
    # venv 的 python.exe 是啟動器，真正監聽的是它的子程序；記下監聽者 PID 給 down 用。
    if command -v netstat >/dev/null 2>&1; then
      netstat -ano | awk -v p="127.0.0.1:$APP_PORT" '$2==p && $4=="LISTENING"{print $5; exit}' > "$STATE/flask.listenpid"
    fi
  fi
  doctor
}

doctor() {
  export_env
  local ok=1
  [ -n "$(docker ps -q -f name=^${CONTAINER}$)" ] && echo "container: up" || { echo "container: DOWN"; ok=0; }
  if curl -fsS "http://127.0.0.1:$APP_PORT/health" >/dev/null 2>&1; then echo "flask: up :$APP_PORT"; else echo "flask: DOWN"; ok=0; fi
  if [ $ok = 1 ]; then
    docker exec "$CONTAINER" mysql -h127.0.0.1 -uroot -pverify -N parking_hell -e \
      "SELECT CONCAT('fresh_lots: ', COUNT(*)) FROM parking_lots WHERE supports_realtime AND latest_source_updated_at >= UTC_TIMESTAMP() - INTERVAL 45 MINUTE" 2>/dev/null
  fi
  [ $ok = 1 ] && echo "DOCTOR_OK" || { echo "DOCTOR_FAIL"; return 1; }
}

down() {
  if [ -s "$STATE/flask.listenpid" ]; then taskkill //PID "$(cat "$STATE/flask.listenpid")" //F >/dev/null 2>&1 || true; fi
  if [ -f "$STATE/flask.winpid" ]; then taskkill //PID "$(cat "$STATE/flask.winpid")" //T //F >/dev/null 2>&1 || true; fi
  if [ -f "$STATE/flask.pid" ]; then kill "$(cat "$STATE/flask.pid")" 2>/dev/null || true; fi
  rm -f "$STATE/flask.winpid" "$STATE/flask.pid" "$STATE/flask.listenpid"
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  echo "DOWN_OK"
}

case "${1:-}" in
  up) up ;; doctor) doctor ;; down) down ;;
  env) export_env; env | grep -E '^(MYSQL_HOST|MYSQL_PORT|MYSQL_DATABASE|SESSION_COOKIE_SECURE)=' ;;
  *) echo "usage: local.sh up|doctor|down|env" >&2; exit 2 ;;
esac
