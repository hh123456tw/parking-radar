# Chat query

A user writes a free-text question in `#message`, such as `今晚六點去臺北市政府，哪裡比較好停？`, and presses `分析`. Gemini parses the destination and time, then the address path runs. When Gemini returns several possible places, the app first asks the user to pick one (`#location-choice-section`).

## Sub-features

- `chat-direct`: one clear destination goes straight to results.
- `chat-choice`: several candidate places show `請確認目的地` with buttons in `#location-choices`. This needs header `X-Client-Version: 2`; the current frontend sends it.
- `chat-follow-up`: a follow-up message reuses the last destination from the session cookie.

## How to get to it (user POV)

- Type in the box with placeholder `例如：今晚六點去臺北市政府，哪裡比較好停？` and press `分析` (`#chat-submit`).

## Driving it with the browser

Preconditions: the baseline is met, and the local `.env` has `GEMINI_API_KEY`. Without the key the app returns a message that tells the user to use the manual form. Report that as an unmet precondition, not as a pass.

- **Ask.** `form_input` `#message` with `今晚六點去臺北市政府，哪裡比較好停？`, then click `分析`.
- **Wait and read.** Wait as in address-query.md. Then read `#destination` and the number of cards. If `#location-choice-section` is visible, click the first choice, then read again.
- **Proof.** Save the DOM values and a screenshot. Note which Gemini model answered; it comes from `.env` `GEMINI_MODEL`.

## Gotchas

- Not driven by the generator run. The first person to drive it should update this file with the real timings and outputs.
- Production `parse_ms` p50 is about 2 s and p90 about 5 s (analytics, 2026-12-18), so allow a 20 s wait.
- Each chat call spends Gemini quota. Keep chat runs to the minimum the change needs.
