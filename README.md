# Inference Cockpit

A live dashboard / control plane for local LLM inference servers.

Watch your server in real time: requests, token throughput, cache efficiency,
memory pressure, scheduler lanes, and persisted usage history with an hourly
heatmap. Stdlib-only Python — no dependencies, no build step.

> **Status:** v0.1.0. Currently supports the [Splash](https://github.com) inference
> server. The data-collection layer sits behind a provider interface
> (`providers/`), so additional servers (oMLX, vLLM, llama.cpp, …) can be added
> later without touching the UI.

![screenshot](docs/screenshot.png)

## Features

- **Live stats** — requests, prefill/output tokens, cache efficiency, memory
  pressure, thermal state, scheduler queue/prefill/decode counts.
- **Usage History** — persisted request/token accumulation across server
  restarts, with period views (Today, Yesterday, 7/30/90 Days, This Month,
  Session, All Time) and an hourly token heatmap.
- **Rolling speed averages** — prefill and decode tok/s over a 5-minute window.
- **Per-lane tracking** — active decode lanes, batch width, and per-lane speed.
- **Memory breakdown** — Splash memory governor accounts, KV capacity, headroom,
  and system (non-Splash) memory context.
- **Server-agnostic architecture** — all server-specific parsing lives behind a
  provider interface; the dashboard never references a specific server.

## Quick start

```bash
git clone https://github.com/kratyxdev/inference-cockpit.git
cd inference-cockpit
python3 dashboard.py
# open http://127.0.0.1:8590
```

The dashboard expects a Splash-compatible server on `http://127.0.0.1:8000`
exposing `/status`, `/metrics`, and `/v1/models`. Override with:

```bash
SPLASH_UPSTREAM=http://127.0.0.1:8000 DASHBOARD_PORT=8590 python3 dashboard.py
```

## Configuration

| Env var | Default | Meaning |
|---|---|---|
| `SPLASH_UPSTREAM` | `http://127.0.0.1:8000` | Base URL of the inference server |
| `DASHBOARD_PORT` | `8590` | Port the dashboard listens on |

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
layers on app-level concerns (usage history, trackers). To support a new server,
implement `InferenceServerProvider` in `providers/` and swap it in — no UI
changes required.

## Usage history & persistence

Usage is tracked as **per-poll deltas** rather than raw cumulative counters, so
the numbers never go negative even when the server restarts and its counters
reset. State is persisted to `~/.omlx/staging/` (configurable) and survives
dashboard restarts. The "Clear" button resets only the session view; the full
history and heatmap are preserved.

## Roadmap

- [x] v0.1.0 — Splash provider, usage history, heatmap, period views
- [ ] Menu bar (Logs, Settings, Model manager, Bench, Chat)
- [ ] Dark theme
- [ ] Additional providers (oMLX, vLLM, …)

## License

MIT — see [LICENSE](LICENSE).