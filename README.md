# Inference Cockpit · v0.14.0

A live web dashboard for monitoring a local LLM inference server — requests,
token throughput, cache efficiency, memory pressure, scheduler lanes, and
persisted usage history with an hourly heatmap.

Stdlib-only Python: **no runtime dependencies.** Run `dashboard.py` from a
complete checkout without building, or install the wheel. Splash provides full telemetry. The configured server is identified by
its API responses, not its port. If Splash status is absent, Cockpit checks
Ollama tags and then OpenAI-compatible `/v1/models` on that same endpoint.
These fallbacks provide inventory only: no chat, benchmarks or process controls.
A model list does not indicate that a model is loaded.
**Servers** can also inspect the local Ollama inventory at `127.0.0.1:11434`.
It does not load Ollama models, benchmark them, or switch your inference endpoint.
`GET /api/servers` lists each adapter's allowed capabilities independently of
current readiness. Process controls are local Splash only; read-only mode
removes controls, chat and benchmark execution.

Graphite is the default for new browsers. Existing layout preferences are preserved.

- **Trends** — select a time window and model. Select a chart point to see
  requests that finished in that interval. First-token p50/p95/p99 exclude
  cancelled requests. Timing bars split time to first token from remaining
  elapsed time, not measured scheduler, prefill and decode stages.
- **Benchmark Lab** — compare repeated trials using completion tokens per
  wall-clock second. Decode-only rates exclude startup and are not a measure
  of end-to-end capacity. Compare the same prompt and generation settings.
  Counts may be estimates when an upstream omits usage.
- **Agents** — read-only changes in local Hermes counters, sampled every 30
  seconds while this view is open. Coverage is shown per profile. Only complete
  intervals within the window count; gaps over 90 seconds start a new baseline.
  Observations are in memory and reset on endpoint change or dashboard restart.
  **Active record totals** retains the older last-seen filter, which can include
  earlier usage. Neither mode identifies individual request owners.

## Reading memory

The engine budget is a ceiling, not necessarily reserved physical memory.
Charged bytes differ from the engine's actual allocation. The adjacent RAM bar
always describes the dashboard host, not a remote inference server. On a local
Apple M-series host, estimated other use subtracts reported current engine use
from host use when consistent. Do not use this breakdown across port forwards.
Linux uses MemAvailable; macOS estimates available RAM from free plus inactive
pages. Free is a subset, not extra capacity. Missing counters display a dash.

## What it shows

- **Live stats** — requests, prefill/output tokens, cache efficiency, memory
  pressure, thermal state, scheduler queue/prefill/decode counts.
- **Usage History** — request/token accumulation persisted across server
  restarts, with period views (Today, Yesterday, 7/30/90 Days, This Month,
  Session, All Time) and an hourly token heatmap.
- **Rolling speed averages** — prefill and decode tok/s over a 5-minute window.
- **Per-lane tracking** — active decode lanes, batch width, per-lane speed.
- **Memory breakdown** — memory-governor accounts, KV capacity, headroom, and
  system (non-server) memory context.

## Requirements

- **Python 3.9+** (stdlib only — no `pip install` needed)
- A running inference server that exposes these endpoints:
  - `GET /status` — server state as JSON
  - `GET /metrics` — Prometheus-style text metrics
  - `GET /v1/models` — OpenAI-compatible model list
- **macOS** is the primary target (the system-memory panel uses `vm_stat` /
  `sysctl`). Linux is supported via `/proc/meminfo`; other platforms fall back
  to `psutil` if installed, otherwise the system-memory panel shows unavailable.

## Quick start

```bash
git clone https://github.com/KratyxLabs/inference-cockpit.git
cd inference-cockpit
python3 dashboard.py
```

Then open **http://127.0.0.1:8590**.

By default the dashboard connects to a server at `http://127.0.0.1:8000`. If
yours runs elsewhere, set `SPLASH_UPSTREAM`:

```bash
SPLASH_UPSTREAM=http://192.168.1.50:8000 python3 dashboard.py
```

### Optional offline install (macOS/Linux)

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

### First-run checks

Open **Servers** to verify the primary address, detected provider and permitted
operations. With no inference server, host memory still works. A dash means no
measurement, not zero. For an inventory-only connection, use **Models** rather
than expecting generation rates. Hermes and request logs are optional.

Graphite is the default layout. On small screens, open Navigation with Enter,
use Tab to move between controls, and Escape to close it. Selecting a destination
moves keyboard focus to its heading. Layout and color choices persist per browser.

## Configuration

Client sockets time out after 15 seconds of inactivity during a read or write.
This is not a total request deadline. Live telemetry stays connected between
samples; event stream writes retain their separate 10-second timeout.

The inference server URL can be changed in the dashboard under **Settings →
Inference server URL** (a full URL like `http://127.0.0.1:8001`, or just a port
like `8001`). It is saved to `cockpit-settings.json` in the state directory and used
by every panel, the benchmarks and the Chat view.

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