# Lot history

On a result card, a user presses `查看空位趨勢`. The app loads `/api/parking/<lot_id>/history` and draws seven days of valid availability as one line chart.

## Sub-features

- `history-chart`: the chart opens for the clicked lot.
- `history-api`: `GET /api/parking/<lot_id>/history` returns `{"lot_id", "points": [...]}`, or 503 `暫時無法取得歷史資料` when the database fails.

## How to get to it (user POV)

- Run any query (see address-query.md), then press `查看空位趨勢` on a card. The buttons carry `data-history-lot`.

## Driving it with the browser and curl

Preconditions: one query finished, and cards are visible.

- **Open chart.** `find` `查看空位趨勢` and click the first match. A chart appears.
- **API twin.** Take a lot id from the saved query JSON (`response.recommendations[0].lot_id`) and run `curl -s http://127.0.0.1:5057/api/parking/<lot_id>/history`. Expect 200 and a `points` list.

## Gotchas

- A fresh local stack has only the snapshots of one collector round, so the chart shows a single point. For a real seven-day line, check production (`https://aipe04.zebra-ai-gateway.com/api/parking/<lot_id>/history`).
- Not driven by the generator run.
