# Current location

A user taps `📍 用目前位置找停車`. The browser sends the device coordinates, and the app ranks parking lots within 1500 m. This path never calls Gemini or the geocoder. Since PR #27 it reads only `parking_lots` with a lat/lng box. The database stage takes about 6 ms in production.

## Sub-features

- `coords-results`: lots within 1500 m, in three groups: `recommendations` (top 3), `other_recommended`, `warning`.
- `coords-empty`: a point inside Taipei with no lots nearby returns 200 with empty groups and citywide data times (PR #29; before #29 the times are `null`).
- `coords-outside`: a point outside Taipei returns 400 `分享連結的地點不在臺北市`.

## How to get to it (user POV)

- Tap `📍 用目前位置找停車` (`#locate-me`). The button only appears when the browser supports geolocation.
- Open a share link that carries coordinates. It takes the same API path.

## Driving it with query.py and the browser

Preconditions: the baseline is met.

- **Results.** Run `.venv/Scripts/python -X utf8 .claude/skills/verify/scripts/query.py http://127.0.0.1:5057 $E coords 25.0478 121.5170` (Taipei Main Station). Expect `status 200`, `recommendations 3`, and `other_recommended` above 0. Both times are present and within about 15 minutes of now.
- **Outside Taipei.** Run `query.py ... coords 25.25 121.62`. Expect `status 400` and the error `分享連結的地點不在臺北市`.
- **Browser button.** The built-in browser grants no geolocation by default, so `#locate-me` does nothing there. To drive the button, override `navigator.geolocation.getCurrentPosition` with `javascript_tool` to return 25.0478, 121.5170 before you click. Say that you did this in the proof.

## Gotchas

- The request needs `arrival_time` with a time zone; `query.py` sets it to now plus 10 minutes, in +08:00.
- Generator run (2026-12-19), locally: Taipei Main Station returned 3 + 78 lots in 1.3–2.4 s, mostly walking-route time.
- `coords-empty` has not been driven yet. Find a point inside the Taipei bounds with no lot within 1500 m before you rely on it.
