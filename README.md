# Inference Cockpit · v0.14.0

Monitor a local LLM server from your browser. See how long requests wait for
their first token, how fast the model generates, and how much memory is left
before you try a larger batch.

**Python 3.9+ · Standard library only · MIT**

[Quick start](#quick-start) · [Download the 26-second demo (MP4)](https://raw.githubusercontent.com/KratyxLabs/inference-cockpit/main/docs/media/tour.mp4) · [Server support](#server-support) · [Changelog](CHANGELOG.md)

![Graphite Overview with recent generation speeds, system health, separate inference and host memory gauges, and execution lanes](docs/media/overview.png)

The [captioned walkthrough](docs/media/tour.mp4) uses a running Splash server.
It covers memory (0:00), the one-hour performance view (0:06), a benchmark comparison
(0:12), and light mode (0:20). The readings are examples from one installation.

## Quick start

```bash
git clone https://github.com/KratyxLabs/inference-cockpit.git
cd inference-cockpit
python3 dashboard.py
```

Open [http://127.0.0.1:8590](http://127.0.0.1:8590) and check **Servers**.
Cockpit does not install an inference engine or load a model for you.

By default the dashboard connects to a server at `http://127.0.0.1:8000`. If
yours runs elsewhere, set `SPLASH_UPSTREAM`:

```bash
SPLASH_UPSTREAM=http://127.0.0.1:8001 python3 dashboard.py
```

A URL saved in **Settings** takes precedence over `SPLASH_UPSTREAM`.
For a monitoring-only session, start with `COCKPIT_READ_ONLY=1 python3 dashboard.py`.

## Server support

Cockpit checks API responses at the configured address. The port alone does
not identify an engine. Use the server base URL without a `/v1` suffix.

| Server | What Cockpit checks | What you can do |
| --- | --- | --- |
| Splash | Splash `/status` schema, `/metrics` and `/v1/models` | Monitor live telemetry and history, run benchmarks and open Chat when enabled. |
| Ollama | `/api/version` and `/api/tags` | Browse model inventory. |
| OpenAI-compatible | `/v1/models` | Browse reported model IDs. |

An inventory entry does not mean the model is loaded. **Servers** also checks
an optional Ollama address (`COCKPIT_OLLAMA_URL`) without changing the primary
server. `GET /api/servers` reports allowed actions. Restart and unload require
explicit local macOS service configuration. See [Configuration](#configuration).

## Reading the dashboard

### Overview: can another request fit?

The inference budget is a ceiling. **Headroom** is what the engine can still
charge against that ceiling. It is not free system RAM. The engine's actual
allocation can differ from its budget charge.

The adjacent gauge measures the computer running Cockpit. On local Apple
M-series systems, Cockpit estimates other use by subtracting the engine's
reported usage when the figures are consistent. Don't use this estimate through
port forwarding. macOS availability includes free and inactive pages. Linux
uses `MemAvailable` from `/proc/meminfo`. Free memory is already part of the
available amount. Missing readings appear as a dash.

### Performance: why did requests slow down?

Select a time window and model. Compare the 95th percentile of time to first
token (TTFT) with queue depth, then select a chart point to inspect requests
in that interval. Cancelled requests don't count toward TTFT percentiles.
The bars show time before and after the first token, not separate measurements
of scheduling, prefill and decoding.

![One hour of throughput, cache hits, queue depth, active requests, memory headroom and first-token latency](docs/media/performance.png)

### Benchmarks: is a larger batch worth it?

At a prompt length of 1,024 tokens, four concurrent requests produced a median
**485.7 tokens/s** in aggregate over three trials, compared with **298.8 tokens/s**
for a single request. Time to first token rose from 98.0 ms to 313.6 ms.
The Change column compares each row with the same configuration in the previous
run, not with the single-request row. For example, the four-request batch was
2.4% faster than its 474.5 tokens/s baseline.

![Saved benchmark showing wall-clock throughput, first-token latency and elapsed time across prompt lengths and batch sizes](docs/media/benchmarks.png)

Use **Wall tok/s** for end-to-end throughput. Decode-only speed excludes
startup. Repeat trials with matching prompt lengths, generation length, batch,
profile and warmup before drawing conclusions. Token counts can be estimates
when the server omits usage. Export results as JSON or CSV.

### History and agents

**History** tracks request and token totals across restarts and shows activity
by hour. **Agents** optionally samples local Hermes counters every 30 seconds
while the view is open. Only complete intervals count. Gaps over 90 seconds
start a new baseline, and restarting Cockpit or changing servers clears these
observations. Active record totals can include earlier usage. Neither mode
identifies which agent owned an individual request.

## Optional offline install (macOS/Linux)

From the directory containing the wheel, use a dedicated virtual environment:

```bash
python3 -m venv ~/.venvs/inference-cockpit
~/.venvs/inference-cockpit/bin/python -m pip install --no-index --no-deps ./inference_cockpit-0.14.0-py3-none-any.whl
~/.venvs/inference-cockpit/bin/inference-cockpit
```

Use **one** dashboard process per user. The command uses the same port, settings
and history as the checkout. A different port alone does not isolate storage.
Installation does not register a background service or start an inference server.
To uninstall, use `~/.venvs/inference-cockpit/bin/python -m pip uninstall inference-cockpit`.
This leaves settings and history intact.

### Layout and keyboard navigation

Graphite is the default layout for new browsers. On small screens, open Navigation with Enter,
use Tab to move between controls, and Escape to close it. Selecting a destination
moves keyboard focus to its heading. Layout and color choices persist per browser.

## Configuration

Client sockets time out after 15 seconds of inactivity during a read or write.
This is not a total request deadline. Live telemetry stays connected between
samples; event stream writes retain their separate 10-second timeout.

The inference server URL can be changed in the dashboard under **Settings →
Inference server URL** (a full URL like `http://127.0.0.1:8001`, or just a port
like `8001`). It is saved to `cockpit-settings.json` in the state directory and used
by the primary connection. If a stale tab returns HTTP 409 after a server
change, reload and confirm the target before trying again.

| Env var | Default | Meaning |
|---|---|---|
| `SPLASH_UPSTREAM` | `http://127.0.0.1:8000` | Starting server URL, used when none is saved in Settings |
| `DASHBOARD_PORT` | `8590` | Port the dashboard listens on |
| `COCKPIT_READ_ONLY` | `0` | Set to `1` to deny dashboard POSTs and disable embedded Chat. Collection continues. This is not authentication. |
| `COCKPIT_DATA_DIR` | `~/.inference-cockpit` | SQLite telemetry and benchmark archives only. Does not relocate settings, JSON history or logs. |
| `COCKPIT_STATE_DIR` | automatic | Settings and usage JSON. Existing `~/.omlx/staging` Cockpit state is adopted in place; an explicit override takes precedence. |
| `COCKPIT_LOG_DIR` | state directory | Dedicated directory for local `.log` files; avoid unrelated logs. |
| `COCKPIT_LOG_FILE` | newest Splash serve log | Bare filename for request tracking. |
| `COCKPIT_LOG_URL` | default Splash URL | Exact local upstream owning that log. |
| `COCKPIT_OLLAMA_URL` | `http://127.0.0.1:11434` | Inventory endpoint. |
| `COCKPIT_HERMES_DIR` | `~/.hermes` | Optional local usage source. |
| `COCKPIT_PROFILES` | discover | Comma-separated profile directories including `default` for the main database; empty disables. |
| `COCKPIT_LAUNCHD_LABEL` and `COCKPIT_SERVICE_URL` | unset | Opt in to local macOS controls with a user launch agent label and exact loopback URL. Its PID must match the server before any action. |

## Security

The dashboard listens on `127.0.0.1` only and has no login, so it guards
against other webpages in your browser reaching it:

- Requests must use the dashboard's own host (`127.0.0.1`/`localhost`), which
  blocks DNS-rebinding attacks.
- API calls from a browser must come from the dashboard's own page; requests
  sent by other sites are refused (403). `curl` and scripts are unaffected.
- No API response allows cross-origin reads (no wildcard CORS).
- The Logs view serves only `*.log` files from the configured log directory by bare name.
- Server actions (restart, unload) require `POST`.

## Usage history & persistence

Usage is tracked as **per-poll deltas** rather than raw cumulative counters, so
the numbers never go negative even when the server restarts and its counters
reset to zero.

State is stored as JSON under `~/.inference-cockpit/` on new installations and survives dashboard
restarts. The directory is created automatically on first run. If it can't be
written, the dashboard keeps running but usage history won't persist (it logs a
warning and continues).

The **Clear** button in the UI resets only the *session* view; the full history
and heatmap are preserved.

The default `http://127.0.0.1:8000` keeps the original files. Other normalized
URLs use independent `endpoints/<URL digest>/` directories under the JSON and
SQLite roots. Aliases such as `localhost` are separate. Switching back restores
that URL's history and counters. Older unpartitioned data stays in place; it
cannot be reliably split by server after the fact. Local logs remain local.
Changing servers during a benchmark returns 409; retry once it finishes.

Older usage records without model IDs appear as **Unattributed**. Trends uses
a separate seven-day SQLite store (`telemetry.sqlite3`) with numeric samples
and request metadata, not prompts. Benchmark results use `benchmarks.sqlite3`.
Treat local logs as sensitive and do not expose the dashboard to the Internet.

## Development

`collector.py` samples Splash independently of the browser. `dashboard.py`
serves snapshots (`/api/data`), events (`/api/events`) and historical queries
(`/api/telemetry`). `telemetry.py` groups the time series into up to 180 bins;
the request list shows the newest 200, separately from its full count.
`bench_engine.py` runs trials and `archive.py` persists results. Assets in
`static/` are inlined at startup: restart the dashboard after editing them.

```bash
python3 -m unittest discover -s tests
node --test tests/*.test.js  # Node needed only for JS tests
python3 tests/browser_smoke.py  # optional: Playwright + Chromium, running dashboard on :8590
git diff --check
```

For an offline build, use an environment with pip, setuptools ≥58 and wheel
already installed. Build in a clean checkout, not a directory with extra Python files:

```bash
python3 -m pip wheel --no-index --no-deps --no-build-isolation -w dist .
python3 tests/wheel_smoke.py dist/inference_cockpit-0.14.0-py3-none-any.whl
```

The smoke test installs into a temporary venv with its own home, state and
loopback port. Omit the wheel argument to build a temporary wheel first.

## License

MIT — see [LICENSE](LICENSE).