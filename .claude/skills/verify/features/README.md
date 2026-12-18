# parking-radar verification map

This folder is the maintained source for verifying what users of parking-radar see. Read this index before you drive the app, then use the matching feature file as the recipe.

## Baseline preconditions

- Local: `bash .claude/skills/verify/scripts/local.sh up` ended with `DOCTOR_OK` and `fresh_lots` above 900. Flask runs at `http://127.0.0.1:5057`.
- Production: `bash .claude/skills/verify/scripts/prod.sh doctor` shows `public_health 200` and `healthcheck_exit=0`.
- Never drive a local instance this run did not start.

## Driving conventions

- Browser: built-in browser tools on `http://127.0.0.1:5057/`. Decline the analytics banner (`不要分析`) first. Locate elements with `find` by visible text, then read results through `javascript_tool` on the ids listed in each recipe.
- API: `scripts/query.py <base_url> <evidence_dir> coords|address|district ...`.
- Production allows about 3 queries a minute. Plan production checks around that.

## Proof and skip reporting

- Save every artifact under `output/verify/<run-id>/` and name the feature file it came from.
- A query proof is the saved JSON (request, status, response) plus, for UI work, the DOM values and a screenshot.
- When a journey cannot run (a missing API key, the official feed is down, the browser has no geolocation), report the attempted command and the unmet precondition. Do not mark it passed.

## Features

- [current-location.md](current-location.md): find parking around the user's own coordinates.
- [address-query.md](address-query.md): manual form with an address, a district, or both.
- [chat-query.md](chat-query.md): free-text question parsed by Gemini, including the location-choice step.
- [lot-history.md](lot-history.md): seven-day availability chart for one lot.
- [production-ops.md](production-ops.md): what keeps production correct: deploy, collector, healthcheck.
