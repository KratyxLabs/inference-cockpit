# Changelog

## 0.14.0

- Improve keyboard navigation and narrow layouts, handle browsers disconnecting mid-response, and verify offline installs and both color themes.

## 0.13.0

- Detect the configured engine and model inventory. Restrict execution to confirmed Splash endpoints and distinguish inventory from telemetry.

## 0.12.0

- Unify inherited views with Graphite surfaces and accent colors in both themes. Preserve older layouts and make toggle selection explicit to assistive technology.

## 0.11.0

- Show the inference budget separately from dashboard host RAM. Distinguish free and available memory and avoid subtracting remote or discrete GPU use.

## 0.10.0

- Discover local profiles and logs, adopt existing state without copying, support portable directories and gate launchd controls on explicit settings and verified service identity.

## 0.9.2

- Close idle connections during request headers and uploads after 15 seconds without progress. Partial uploads are discarded. Event streams retain their own write timeout.

## 0.9.1

- Slow clients reading error responses no longer hold shared dashboard locks. Settings, benchmark and chat uploads that end before their declared length are rejected, even if the bytes received are valid JSON.

## 0.9.0

- Added an optional Python wheel and `inference-cockpit` command with bundled views and benchmark corpora. Direct checkout startup still works. No runtime dependencies or data migration.

## 0.8.1

- Dashboard actions carry the server selection from page load. Stale tabs receive HTTP 409 instead of overwriting Settings or acting on another server, even after switching back. Reload before retrying. In-flight chat and benchmark uploads cannot be redirected by a Settings change. Clients can omit `X-Cockpit-Epoch` only when sending neither `Origin` nor `Sec-Fetch-Site`.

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
