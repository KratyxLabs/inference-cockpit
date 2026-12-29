# Changelog

## 0.8.0

- Servers lists adapter capabilities separately from readiness. The dashboard hides unavailable actions and checks permissions again on POST. Ollama remains inventory-only.

## 0.7.0

- Agents shows observed counter changes and per-profile coverage. Select Active record totals for the previous last-seen view. No session IDs are written to disk or returned by the dashboard.

## 0.6.0

- Separate usage, session totals, counter baselines, Trends and benchmark history by normalized upstream URL. Switching back reopens the previous files. Endpoint changes wait for an idle benchmark and invalidate stale dashboard samples.

## 0.5.1

- History filters use recorded models even when the live inventory is empty.
- Preserve boolean benchmark metrics in saved runs. Invalid configurations return 400; internal startup and archive tracking errors return 500. If tracking fails after launch, the response includes the running benchmark ID.
- Added optional Chromium smoke checks for desktop and mobile navigation, overflow, saved layouts and theme persistence.
