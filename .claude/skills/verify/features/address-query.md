# Address query (manual form)

A user types an address or picks a district, sets an arrival time, and presses `手動分析`. The app geocodes the address (cached in `geocode_cache`, known landmarks first), then ranks lots within 1500 m. With only a district, it lists that district's lots.

## Sub-features

- `address-landmark`: a known landmark such as `臺北市政府` resolves without calling the geocoder.
- `address-geocode`: a street address goes to Nominatim the first time and is cached afterwards.
- `district-only`: no address, only `#district`.

## How to get to it (user POV)

- Open the summary `Gemini 無法使用？改用手動查詢`. The form `#manual-form` is hidden until then.
- Fill `地址` (`#address`) and/or `行政區` (`#district`), check `抵達時間` (`#arrival-time`), and press `手動分析` (`#manual-submit`).

## Driving it with the browser and query.py

Preconditions: the baseline is met, and the analytics banner is declined.

- **Open form.** `find` the text `Gemini 無法使用？改用手動查詢` and click it. `find` "textbox" now returns the address box (placeholder `信義區市府路1號`).
- **Fill and submit.** `form_input` the address box with `臺北市政府`, then click the button `手動分析`.
- **Wait.** Poll with `javascript_tool` until `document.querySelector('[role=status]').textContent` starts with `分析完成`. Locally this took about 15 s.
- **Read state.** With `javascript_tool`, read `#destination`, `#district-status`, `#official-updated-at`, `#collected-at`, and `document.querySelectorAll('#recommendations > *').length`. On the generator run: `臺北市政府`, `相對好停`, times from the last collector round, 3 cards.
- **API twin.** `query.py ... address 臺北市政府` and `query.py ... district 信義區` give the same paths without the UI.
- **Proof.** Save a screenshot of the cards and the DOM values in the run folder.

## Gotchas

- Clicking `手動分析` before the summary is open fails: the button is hidden.
- The browser `form_input` keeps the default arrival time (now). That is fine. Do not type a time without a time zone into the API.
- `district-only` has not been driven by the generator run.
