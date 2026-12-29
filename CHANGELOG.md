# Changelog

## 0.5.1

- History filters use recorded models even when the live inventory is empty.
- Preserve boolean benchmark metrics in saved runs. Invalid configurations return 400; internal startup and archive tracking errors return 500. If tracking fails after launch, the response includes the running benchmark ID.
- Added optional Chromium smoke checks for desktop and mobile navigation, overflow, saved layouts and theme persistence.
