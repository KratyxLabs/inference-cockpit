# Inference Cockpit

A live web dashboard for monitoring a local LLM inference server — requests,
token throughput, cache efficiency, memory pressure, scheduler lanes, and
persisted usage history with an hourly heatmap.

Stdlib-only Python: **no dependencies, no build step, no package installs.**
One file to run.

> **Status: v0.1.0 (early).** Currently supports the **Splash** inference
> server only. The data-collection layer sits behind a provider interface
> (`providers/`), so additional servers (oMLX, vLLM, llama.cpp, …) can be added
> later without touching the UI — but they are not implemented yet.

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
git clone https://github.com/kratyxdev/inference-cockpit.git
cd inference-cockpit
python3 dashboard.py
```

Then open **http://127.0.0.1:8590**.

By default the dashboard connects to a server at `http://127.0.0.1:8000`. If
yours runs elsewhere, set `SPLASH_UPSTREAM`:

```bash
SPLASH_UPSTREAM=http://192.168.1.50:8000 python3 dashboard.py
```

## Configuration

| Env var | Default | Meaning |
|---|---|---|
| `SPLASH_UPSTREAM` | `http://127.0.0.1:8000` | Base URL of the inference server |
| `DASHBOARD_PORT` | `8590` | Port the dashboard listens on |

## Usage history & persistence

Usage is tracked as **per-poll deltas** rather than raw cumulative counters, so
the numbers never go negative even when the server restarts and its counters
reset to zero.

State is stored as JSON under `~/.omlx/staging/` and survives dashboard
restarts. The directory is created automatically on first run. If it can't be
written, the dashboard keeps running but usage history won't persist (it logs a
warning and continues).

The **Clear** button in the UI resets only the *session* view; the full history
and heatmap are preserved.

## Architecture

```
dashboard.py            # UI + HTTP server (server-agnostic)
providers/
  base.py               # InferenceServerProvider interface (the seam)
  splash_provider.py    # Splash implementation
usage_history.py        # Persisted delta accumulator (survives restarts)
request_tracker.py      # Live request progress
lane_tracker.py         # Per-lane decode tracking
```

The dashboard calls `PROVIDER.collect()` to get a normalized data dict, then
layers on app-level concerns (usage history, trackers). All server-specific
parsing lives in the provider — the dashboard never references a specific
server. To support a new server, implement `InferenceServerProvider` in
`providers/` and swap it in; no UI changes required.

## Roadmap

- [x] **v0.1.0** — Splash provider, usage history, heatmap, period views
- [ ] Menu bar (Logs, Settings, Model manager, Bench, Chat)
- [ ] Dark theme
- [ ] Additional providers (oMLX, vLLM, …)

## License

MIT — see [LICENSE](LICENSE).