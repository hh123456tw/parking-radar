# 停車地獄雷達 🚗

整合臺北市即時停車資料、實際步行距離與可解釋規則，回答使用者最在意的問題：**「現在該停哪裡？」**

Gemini 只負責理解自然語言；停車場篩選、風險判斷與推薦排序皆由可測試的 Python 規則決定。

[Live Demo](https://aipe04.zebra-ai-gateway.com/) · [English](#english-summary) · [![CI](https://github.com/hh123456tw/parking-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/hh123456tw/parking-radar/actions/workflows/ci.yml)

![停車地獄雷達查詢結果](docs/images/parking-radar-demo.png)

## 為什麼做這個專案？

一般停車場網站只告訴使用者「附近有哪些停車場」，但駕駛真正需要判斷的是：

- 哪些停車場現在還有機會？
- 最近的停車場是否已經快滿？
- 停好車後要走多久？
- 今天的費率、上限與場站型態是什麼？
- 官方或外部服務暫時失敗時，系統能否繼續使用？

停車地獄雷達把即時空位、步行距離、費率與歷史樣本整理成容易理解的圖卡，並清楚說明推薦原因。

## 核心功能

- 查詢臺北市路外停車場即時剩餘車位與總車位。
- 以地址、行政區、地標或自然語言搜尋目的地。
- 模糊搜尋最多提供三個候選地點，避免系統自行選錯目的地。
- 使用 OpenRouteService 計算停好車後的步行時間；失敗時退回直線距離。
- 先排除無效及高風險場站，再從可前往場站中優先選擇步行距離較近者。
- 顯示當日費率、停車上限、平假日與地下／平面／機械等場站資訊；無法可靠判斷時明確顯示未知。
- 圖卡可直接開啟 Google Maps 汽車導航，並可按需查看最近七天空位趨勢。
- 支援 iPhone Safari 與主畫面 PWA 的繁體中文語音輸入。
- 管理儀表板提供匿名使用分析與伺服器狀態；公開查詢不需要登入。

專案目前聚焦臺北市路外停車場，不包含 AI 空位預測、路邊車格、會員系統及個別民營業者爬蟲。

## 系統架構

```mermaid
flowchart TD
    U[使用者 / PWA] --> CF[Cloudflare HTTPS]
    CF --> NX[Nginx]
    NX --> GU[Gunicorn / Flask]
    GU --> GM[Gemini 意圖解析]
    GU --> GEO[Nominatim 地址搜尋]
    GU --> ORS[OpenRouteService 步行路線]
    GU --> AN[Python 固定推薦規則]
    GU --> DB[(MySQL)]
    COL[每 15 分鐘 Collector] --> API[臺北市開放資料]
    COL --> DB
    DB --> AN
```

### 查詢流程

```text
使用者輸入目的地
        ↓
Gemini 解析意圖，或使用手動查詢
        ↓
Nominatim 找出並驗證目的地座標
        ↓
MySQL 取得最新有效停車資料
        ↓
Python 套用固定風險規則
        ↓
OpenRouteService 補上步行時間
        ↓
前端顯示推薦圖卡、地圖與導航連結
```

## 核心工程決策

### 1. AI 只理解問題，不決定推薦

Gemini 負責將「我要去台北車站」等自然語言轉成結構化查詢。推薦結果仍由 Python 規則產生，因此可以重現、測試並說明原因；Gemini 無法使用時，手動查詢仍可正常運作。

### 2. 先判斷風險，再比較距離

系統先排除無效資料及高風險場站，再於安全場站中比較步行時間。這可避免「最近，但只剩一格」的停車場被排在第一名。

### 3. 官方特殊值不當成負車位

臺北市資料中的 `-9`、`-11`、`-12`、`-13` 代表特殊狀態，不是負的剩餘車位。清洗時會排除這些數值，避免地獄指數與排名失真。

### 4. 外部服務失敗時仍可查詢

- Gemini 失敗：退回手動查詢。
- Nominatim 找不到唯一地點：顯示候選地點供使用者選擇。
- OpenRouteService 失敗：退回直線距離並標示距離來源。
- 官方資料暫時無法更新：顯示最近一次有效資料與資料時間。

### 5. 地址與外部結果優先使用快取

地址座標與停車場中繼資料先從 MySQL 快取取得，降低首次以外查詢的等待時間，也減少對免費外部 API 的依賴。

### 6. 分析資料與管理介面分離

公開使用者不需要登入；管理介面由反向代理層的身份驗證保護。正式部署必須使用強隨機密碼或受控身份驗證服務，任何憑證皆不得提交至版本庫。

完整取捨記錄在 [docs/adr/](docs/adr/)。

## 工程亮點

| 問題 | 做法 |
|---|---|
| 連續查詢時舊回應晚到會蓋掉新結果 | 每次查詢中止上一筆 `AbortController`，並以遞增序號丟棄過期回應 |
| PWA 快取讓手機一直跑舊版 JS | 以前端檔案內容的 SHA-256 當版本號，由 Flask 帶入 HTML 與 `/sw.js`，檔案一改就自動換新（[ADR 0004](docs/adr/0004-content-hash-asset-version.md)） |
| 刪除舊快照前必須確保已完整封存 | 暫存檔驗證、`fsync`、create-only 發布與 SHA-256 完成證明；中斷後可比對資料庫自我修復（[ADR 0003](docs/adr/0003-archive-before-delete.md)） |
| 免費 API 額度可能被惡意請求耗盡 | nginx 只信任 Cloudflare 的 `CF-Connecting-IP`，以真實 IP 對查詢限流；聊天輸入在呼叫 Gemini 前先限制長度 |
| 官方資料格式不穩定 | 特殊值、`N/A` 與缺漏座標逐筆排除，單筆錯誤不影響整批寫入 |
| 部署失敗不能讓網站停擺 | [deploy/deploy.sh](deploy/deploy.sh) 先備份資料庫，切換後檢查 `/health` 與資料庫連線，任何一步失敗自動換回舊版；官方資料停擺只警告、不回滾 |

## 推薦規則摘要

- 排除無效資料及搜尋範圍外的場站。
- 剩餘不超過 3 格：不建議前往。
- 剩餘不超過 10 格，或空位率低於 10%：列為備選。
- 其他有效場站：列為可以前往。
- 可以前往的場站優先，再依實際步行時間由近到遠排列。
- 安全場站不足時才補入備選；高風險場站只顯示排除數量。

地獄指數的基本概念是「已使用車位占總車位的比例」。歷史資料只作為趨勢參考，不代表抵達時仍有相同空位。

## 技術組合

**Backend:** Python 3.13 · Flask · MySQL · Pandas

**AI & APIs:** Gemini · Nominatim · OpenRouteService · 臺北市開放資料

**Frontend:** Vanilla JavaScript · Leaflet · Chart.js · PWA

**Engineering:** Pytest · Ruff · pip-audit · GitHub Actions · Gunicorn · Nginx · Cloudflare · GCP

## 自動測試與 CI

自動化測試涵蓋分析規則、API、資料收集、地址搜尋、步行路線、費率解析、PWA、Analytics、管理儀表板與部署設定，行覆蓋率約 94%。GitHub Actions 會在每次 push 與 pull request 執行 ruff、pip-audit，以及含 90% 覆蓋率門檻的離線測試。

停車快照在 MySQL 保留近期資料；每日清理會先將完整 UTC 日期封存為
`/opt/parking-archives/YYYY/MM/parking-snapshots-YYYY-MM-DD.csv.gz`，
驗證成功後才分批刪除，網站查詢不讀取封存檔。

```powershell
ruff check .
python -m pytest -q --cov
node --check static/app.js
```

## Windows 快速啟動

需求：Python 3.11+、MySQL 8，以及可選的 Gemini、Nominatim 與 OpenRouteService 設定。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env   # 設定 FLASK_SECRET_KEY；本機 http 開發另設 SESSION_COOKIE_SECURE=0

mysql -u root -p -e "CREATE DATABASE parking_hell CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
Get-Content -Raw schema.sql | mysql -u root -p parking_hell

python collector.py --once
flask --app app run --debug
```

開啟 <http://127.0.0.1:5000>。對話服務沒有設定金鑰時，網站會自動改用手動查詢。

## 主要環境變數

| 名稱 | 用途 |
|---|---|
| `FLASK_SECRET_KEY` | session 簽章金鑰；必填，未設定時拒絕啟動 |
| `MYSQL_HOST`、`MYSQL_PORT` | MySQL 連線位置 |
| `MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_DATABASE` | 專案資料庫帳號與名稱 |
| `GEMINI_API_KEY`、`GEMINI_MODEL` | 自然語言意圖解析；留空時停用 |
| `NOMINATIM_USER_AGENT` | 地址搜尋服務識別資訊 |
| `OPENROUTESERVICE_API_KEY` | 實際步行路線；留空時改用直線距離 |
| `ANALYTICS_ENABLED` | 管理分析功能總開關 |
| `ANALYTICS_HMAC_SECRET` | 分析識別簽章秘密，只能存放於部署環境 |
| `DEPLOY_VERSION` | 管理儀表板顯示的部署版本 |

完整範例請參考 [.env.example](.env.example)，不要將 `.env` 或任何真實金鑰提交至版本庫。

## 資料來源與限制

- 停車資料來自臺北市政府開放資料，頁面會分別顯示官方資料時間與系統抓取時間。
- 地圖與地標資料使用 OpenStreetMap，OSM 標示保持可見。
- 官方費率為自由文字；系統只顯示能可靠解析的結果，原始費率仍保留供使用者查看。
- 系統無法可靠判斷費率或場站型態時會顯示未知，不以猜測值取代官方資訊。
- 路線、地標與生成式 AI 服務皆可能受免費額度、網路或供應商狀態影響。

## 部署

正式環境為 GCP VM 上的 Nginx + Gunicorn，前方由 Cloudflare 提供 HTTPS。

合併到 `master` 且 CI 全部通過後，GitHub Actions 會自動部署。部署用的 SSH 金鑰只能執行一支接收腳本：它收下該 commit 的打包檔，再以 sudo 執行 VM 上事先安裝的 `deploy.sh`。即使金鑰外洩，也無法登入 shell、轉送連線或以 root 執行打包檔內的程式。

- [deploy/deploy.sh](deploy/deploy.sh)：備份資料庫、切換版本、檢查 `/health` 與資料庫連線，失敗自動回滾（尚未切換就失敗時不重啟舊版）。`.env` 只以 parking 身分讀出 MySQL 設定、不以 root 執行；打包檔先拒絕符號連結與 `..` 路徑，再以 parking 身分解壓。成功後只保留最新 3 份回滾目錄，刪除 14 天前的資料庫備份。SSH 斷線不會中斷部署，完整輸出寫在 `/var/log/parking-radar-deploy-<時間>.log`。
- [deploy/install-nginx.sh](deploy/install-nginx.sh)：通過 `nginx -t` 才 reload，失敗還原舊設定。
- [deploy/install-deploy-user.sh](deploy/install-deploy-user.sh)：建立 CD 專用的 `deploy` 使用者與 sudo 白名單；`deploy.sh` 修改後需重新執行。
- [deploy/parking-radar.crontab](deploy/parking-radar.crontab)：資料收集與每日清理排程。
- [healthcheck.py](healthcheck.py)：檢查資料新鮮度、collector 心跳、即時場站數、座標覆蓋率、看得到價格的比例與當年行事曆檔，資料庫查詢有逾時，輸出一行 JSON（失敗 exit 1）。`.env` 設了 `TELEGRAM_BOT_TOKEN` 與 `TELEGRAM_CHAT_ID` 時，失敗組合改變、恢復、或持續失敗每 6 小時各發一次 Telegram；去重狀態存在 `HEALTHCHECK_STATE_FILE`（預設 `/var/tmp/parking-radar-healthcheck.json`）。crontab 每 15 分鐘執行一次。

兩支 install 腳本以 root 安裝檔案，來源不能是 `/opt/parking-hell*`（那是 parking 可改寫的上傳內容，腳本會拒絕）。管理者先在 root 目錄取得已核對過的版本，再從那裡執行：

```bash
sudo git clone https://github.com/hh123456tw/parking-radar.git /root/parking-radar-src
sudo git -C /root/parking-radar-src checkout <sha>
sudo bash /root/parking-radar-src/deploy/install-deploy-user.sh <deploy 公鑰檔> /root/parking-radar-src
sudo bash /root/parking-radar-src/deploy/install-nginx.sh /root/parking-radar-src
```

## Documentation

- [Architecture Decision Records](docs/adr/)
- [Changelog](CHANGELOG.md)
- [QA Review](docs/QA_REVIEW_2026-08-21.md)
- [Analytics QA Review](docs/QA_REVIEW_2026-08-23_ANALYTICS.md)
- [Deployment Configurations](deploy/)
- [開發過程封存（AI 協作規格與計畫）](docs/archive/)

## English Summary

**Parking Radar** answers one question for drivers in Taipei: *where should I park right now?* It combines live off-street parking availability from Taipei City open data, real walking time from OpenRouteService, and parsed fee rules into a short list of explained recommendations.

- **AI parses, rules decide.** Gemini only turns free-text questions into a structured query. Filtering, risk classification and ranking are deterministic Python rules, so every result is reproducible, testable and explainable. When Gemini is unavailable, the manual form still works ([ADR 0001](docs/adr/0001-ai-parses-rules-decide.md)).
- **Risk before distance.** Lots with invalid data or only a few spaces left are excluded or demoted before walking time is compared, so "closest but almost full" never ranks first ([ADR 0002](docs/adr/0002-risk-before-distance.md)).
- **Graceful degradation.** Each external dependency (Gemini, Nominatim, OpenRouteService, the official feed) has a fallback, and stale data is shown with its age instead of being hidden.
- **Safe data retention.** Old snapshots are archived to verified, fsync'd gzip files with SHA-256 proofs before any row is deleted ([ADR 0003](docs/adr/0003-archive-before-delete.md)).
- **Production hardening.** Content-hash asset versioning for the PWA, per-IP rate limiting behind Cloudflare, strict security headers, and continuous deployment from `master`: the deploy key is forced to a single receive script, and the pre-installed deploy script backs up the database, smoke-tests the new release and rolls back automatically on failure.

**Stack:** Python 3.13, Flask (blueprints), MySQL, Pandas · Gemini, Nominatim, OpenRouteService · Vanilla JS, Leaflet, Chart.js, PWA · Pytest (~95% line coverage, 90% CI floor), Ruff, pip-audit, GitHub Actions · Gunicorn, Nginx, Cloudflare, GCP.

**Code map:** `app.py` builds the app; `routes/` holds the HTTP blueprints; `query_service.py` runs the query pipeline without Flask; `analysis.py` contains the ranking rules; `collector.py` ingests the official feed every 15 minutes.

## License

[MIT](LICENSE)
