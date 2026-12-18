"""送一次 /api/query 並把請求與回應存成證據。不印出任何秘密。

用法：python -X utf8 query.py <base_url> <out_dir> coords <lat> <lng>
      python -X utf8 query.py <base_url> <out_dir> address <地址>
      python -X utf8 query.py <base_url> <out_dir> district <行政區>
"""
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

base, out, kind, *args = sys.argv[1:]
taipei = timezone(timedelta(hours=8))
arrival = (datetime.now(taipei) + timedelta(minutes=10)).isoformat(timespec="seconds")
payload = {"mode": "manual", "arrival_time": arrival}
if kind == "coords":
    payload |= {"latitude": float(args[0]), "longitude": float(args[1]),
                "destination_label": "verify"}
elif kind == "address":
    payload["address"] = args[0]
elif kind == "district":
    payload["district"] = args[0]
else:
    sys.exit("kind must be coords|address|district")
request = urllib.request.Request(
    base.rstrip("/") + "/api/query", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    # Cloudflare 以 1010 擋下 Python 預設的 User-Agent，正式機必須帶明確的 UA。
    headers={"Content-Type": "application/json; charset=utf-8", "X-Client-Version": "2",
             "X-Analytics-Source": "verify", "User-Agent": "parking-radar-verify/1.0"},
    method="POST")
started = time.perf_counter()
try:
    with urllib.request.urlopen(request, timeout=60) as response:
        status, body = response.status, json.load(response)
except urllib.error.HTTPError as exc:
    raw = exc.read().decode("utf-8", "replace")
    try:
        status, body = exc.code, json.loads(raw or "{}")
    except json.JSONDecodeError:  # 代理或 WAF 的錯誤頁不是 JSON，原文留作證據。
        status, body = exc.code, {"error": raw[:500]}
elapsed = round((time.perf_counter() - started) * 1000)
out_dir = Path(out)
out_dir.mkdir(parents=True, exist_ok=True)
name = f"query-{kind}-{datetime.now():%H%M%S%f}.json"
evidence = {"request": payload, "status": status, "elapsed_ms": elapsed, "response": body}
(out_dir / name).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
groups = {k: len(body[k]) for k in ("recommendations", "other_recommended", "warning")
          if isinstance(body.get(k), list)}
print(json.dumps({"status": status, "elapsed_ms": elapsed, "groups": groups,
                  "official_updated_at": body.get("official_updated_at"),
                  "collected_at": body.get("collected_at"), "data_status": body.get("data_status"),
                  "error": body.get("error"), "evidence": str(out_dir / name)}, ensure_ascii=False))
