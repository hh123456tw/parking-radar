#!/usr/bin/env bash
# 正式機唯讀檢查：公開 /health、VM 健康檢查、最後一次部署、collector 排程與最近幾輪。
# 不讀出 .env 的任何值。用法：prod.sh doctor [out_dir]
set -uo pipefail
URL=https://aipe04.zebra-ai-gateway.com
OUT="${2:-}"
G="--project gen-lang-client-0215683639 --zone us-east1-d --quiet"
[ "${1:-}" = doctor ] || { echo "usage: prod.sh doctor [out_dir]" >&2; exit 2; }
report() {
  echo "public_health $(curl -s -o /dev/null -w '%{http_code}' $URL/health)"
  gcloud compute ssh instance-20260806-132920 $G --command '
    echo "deploy $(sudo grep -h DEPLOY_OK $(ls -t /var/log/parking-radar-deploy-*.log | head -1) | cut -d" " -f1-2)"
    echo "collector_cron_locked $(sudo crontab -u parking -l | grep -c "flock -w 600 /var/lib/parking-radar/collector.lock.*collector.py")"
    echo "db_user_is_root $(sudo grep -c "^MYSQL_USER=root$" /opt/parking-hell/.env)"
    echo "collector_last_rounds $(sudo tail -n 3 /opt/parking-hell/collector.log | tr "\n" " ")"
    sudo -u parking bash -c "cd /opt/parking-hell && .venv/bin/python healthcheck.py"; echo "healthcheck_exit=$?"
  ' 2>&1 | grep -v -i "^warning: \|external ip\|^$\|troubleshoot\|recommendation"
}
if [ -n "$OUT" ]; then mkdir -p "$OUT"; report | tee "$OUT/prod-doctor-$(date +%H%M%S).txt"; else report; fi
