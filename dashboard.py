#!/usr/bin/env python3
"""Inference Cockpit — a live dashboard for local LLM inference servers.

Stdlib only, no dependencies. Serves on :8590 by default.

The dashboard is server-agnostic: all server-specific data collection lives
behind a provider interface (providers/). Splash is the current provider;
additional providers (oMLX, vLLM, ...) can be added without touching the UI.


Usage: python3 dashboard.py  (then open http://127.0.0.1:8590)
"""
from pathlib import Path
import threading
from urllib.parse import urlsplit, parse_qs as query_params
import json, os, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __package__:
    from .collector import Collector
    from .archive import Archive, validate
    from .agent_usage import AgentMeter, summarize
    from .telemetry import Store
    from .usage_history import UsageHistory
    from .request_tracker import get_tracker
    from .providers import get_provider
    from .providers.ollama_provider import OllamaProvider
    from . import settings as cockpit_settings
    from .bench_engine import (
        start_benchmark, get_run, get_active_run, VALID_PROMPT_LENGTHS,
        VALID_BATCH_SIZES, BENCHMARK_CONTEXT_PROFILES
    )
else:  # Direct checkout: python3 dashboard.py
    from collector import Collector
    from archive import Archive, validate
    from agent_usage import AgentMeter, summarize
    from telemetry import Store
    from usage_history import UsageHistory
    from request_tracker import get_tracker
    from providers import get_provider
    from providers.ollama_provider import OllamaProvider
    import settings as cockpit_settings
    from bench_engine import (
        start_benchmark, get_run, get_active_run, VALID_PROMPT_LENGTHS,
        VALID_BATCH_SIZES, BENCHMARK_CONTEXT_PROFILES
    )

PORT = int(os.environ.get('DASHBOARD_PORT', os.environ.get('SPLASH_DASHBOARD_PORT', '8590')))

# The active provider. Splash for now; swap here (or via config) to support
# other inference servers later. The dashboard below never references Splash
# directly — it only consumes the normalized data dict the provider returns.
READ_ONLY = os.environ.get('COCKPIT_READ_ONLY', '0') == '1'
PROVIDER = get_provider()
# Inference server URL: saved in Settings, else SPLASH_UPSTREAM, else :8000.
# Read PROVIDER.upstream at request time; it changes when Settings are saved.
PROVIDER.upstream = cockpit_settings.initial_upstream()


def get_dashboard_data():
    """Assemble the full dashboard data set.

    Delegates server-specific collection to the active provider, then layers on
    app-level concerns that are independent of which server is monitored:
    usage-history accumulation, request/lane tracking, and per-lane speed.
    """
    data = PROVIDER.collect()
    data['upstream'] = PROVIDER.upstream
    if data.get('error'):
        return data

    token_metrics = data.get('token_metrics', {})

    # Usage history (persisted delta accumulator; survives server restarts)
    usage = storage.usage
    usage.add_sample(
        requests_completed=data.get('requests_completed', 0),
        prompt_tokens=token_metrics.get('prompt_tokens', 0),
        output_tokens=token_metrics.get('output_tokens', 0),
        cached_tokens=token_metrics.get('cached_tokens', 0),
        model=data.get('model'), source=PROVIDER.upstream,
    )
    data['usage_session'] = usage.get_session_stats()
    data['usage_alltime'] = usage.get_alltime_stats()
    data['usage_today'] = usage.get_today_stats()
    data['usage_periods'] = {
        'today': usage.get_period_stats('today'),
        'yesterday': usage.get_period_stats('yesterday'),
        '7d': usage.get_period_stats('7d'),
        '30d': usage.get_period_stats('30d'),
        '90d': usage.get_period_stats('90d'),
        'month': usage.get_period_stats('month'),
        'alltime': usage.get_alltime_stats(),
        'session': usage.get_session_stats(),
    }
    data['usage_heatmap'] = usage.get_hourly_heatmap(days=7)
    data['usage_models'] = usage.by_model()

    # Never attribute the local serve log to a different endpoint.
    local = urlsplit(PROVIDER.upstream)
    tracker = get_tracker() if local.hostname in ('127.0.0.1','localhost','::1') and local.port == 8000 else None
    batch_width = data.get('_current_batch_width', 1)
    batch_tps = data.get('_current_batch_tps', 0)
    data.update(active_requests=[], recent_completed=[], active_lanes=[], recent_lane_completed=[])
    if tracker:
        with tracker.lock:
            tracker.max_lanes = data.get('max_concurrent_requests') or 8
            tracker.baseline_tok_s = batch_tps / batch_width if batch_width else 0
            tracker.reconcile(data.get('requests_active'))
            data['active_requests'] = tracker.get_active_requests()
            data['recent_completed'] = tracker.get_recent_completed(limit=50)
            data['active_lanes'] = tracker.get_active_lanes()
            data['recent_lane_completed'] = [dict(id=r['id'], output_tokens=r['output_tokens'],
                tok_s=r['tok_s'], completed_at=r['end_time'], cancelled=r['status']=='cancelled')
                for r in data['recent_completed'][-10:]]
    data['batch_total_tps'] = batch_tps
    data['batch_width'] = batch_width

    # Internal fields used for wiring; not rendered by the UI
    data.pop('_current_batch_width', None)
    data.pop('_current_batch_tps', None)

    return data


__version__ = '0.9.2'

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Inference Cockpit</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
:root {
  --neutral-50: 250 250 250;
  --neutral-100: 245 245 245;
  --neutral-200: 229 229 229;
  --neutral-300: 212 212 212;
  --neutral-400: 163 163 163;
  --neutral-500: 115 115 115;
  --neutral-600: 82 82 82;
  --neutral-700: 64 64 64;
  --neutral-800: 38 38 38;
  --neutral-900: 23 23 23;
  --white: 255 255 255;
  --green-500: 34 197 94;
  --yellow-500: 234 179 8;
  --red-500: 239 68 68;
}

/* Dark theme overrides */
[data-theme="dark"] {
  --neutral-50: 23 23 23;
  --neutral-100: 38 38 38;
  --neutral-200: 64 64 64;
  --neutral-300: 82 82 82;
  --neutral-400: 115 115 115;
  --neutral-500: 163 163 163;
  --neutral-600: 212 212 212;
  --neutral-700: 229 229 229;
  --neutral-800: 245 245 245;
  --neutral-900: 250 250 250;
  --white: 23 23 23;
}
* { box-sizing: border-box; margin: 0; padding: 0 }
body {
  background: rgb(var(--neutral-50));
  color: rgb(var(--neutral-900));
  font: 14px/1.5 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  padding: 24px;
}
.container { max-width: 1200px; margin: 0 auto }

/* Grain texture overlay */
.bg-grain {
  background-image: url("data:image/svg+xml,%3Csvg viewBox='0 0 400 400' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='noiseFilter'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23noiseFilter)' opacity='0.03'/%3E%3C/svg%3E");
}

h1 { 
  font-size: 20px; 
  font-weight: 700; 
  margin-bottom: 4px; 
  display: flex; 
  align-items: center; 
  gap: 10px; 
  color: rgb(var(--neutral-900));
}

/* Top navigation bar */
.top-nav {
  position: sticky;
  top: 0;
  z-index: 100;
  background: rgb(var(--white));
  border-bottom: 1px solid rgb(var(--neutral-200));
  margin: -24px -24px 24px -24px;
  padding: 0 24px;
  display: flex;
  align-items: center;
  gap: 0;
  box-shadow: 0 1px 3px rgba(0,0,0,0.05);
  overflow: hidden;
}
.top-nav .nav-brand {
  font-size: 14px;
  font-weight: 700;
  color: rgb(var(--neutral-900));
  padding: 14px 16px 14px 0;
  display: flex;
  align-items: center;
  gap: 8px;
  border-right: 1px solid rgb(var(--neutral-200));
  margin-right: 8px;
}
.top-nav .nav-brand .dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: rgb(var(--green-500));
}
.top-nav .nav-item {
  padding: 14px 12px;
  font-size: 13px;
  font-weight: 500;
  color: rgb(var(--neutral-600));
  cursor: pointer;
  border-bottom: 2px solid transparent;
  transition: all 0.15s;
  text-decoration: none;
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}
.top-nav .nav-item:hover {
  color: rgb(var(--neutral-900));
  background: rgb(var(--neutral-50));
}
.top-nav .nav-item.active {
  color: rgb(var(--neutral-900));
  border-bottom-color: rgb(var(--neutral-900));
  font-weight: 600;
}
.top-nav .nav-item svg {
  width: 15px;
  height: 15px;
  opacity: 0.7;
}
.top-nav .nav-spacer {
  flex: 1;
}
.top-nav .nav-status {
  font-size: 11px;
  color: rgb(var(--neutral-500));
  padding: 14px 0;
  display: flex;
  align-items: center;
  gap: 6px;
}
.theme-toggle {
  background: none;
  border: 1px solid rgb(var(--neutral-200));
  border-radius: 6px;
  padding: 6px;
  margin-left: 12px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  color: rgb(var(--neutral-600));
  transition: all 0.15s;
}
.theme-toggle:hover {
  background: rgb(var(--neutral-100));
  color: rgb(var(--neutral-900));
}
.theme-toggle svg {
  width: 16px;
  height: 16px;
}
.theme-toggle .icon-sun { display: block; }
.theme-toggle .icon-moon { display: none; }
[data-theme="dark"] .theme-toggle .icon-sun { display: none; }
[data-theme="dark"] .theme-toggle .icon-moon { display: block; }
}
h1 .dot { width: 10px; height: 10px; border-radius: 50% }
.dot.ok { background: rgb(var(--green-500)) } 
.dot.warn { background: rgb(var(--yellow-500)) } 
.dot.err { background: rgb(var(--red-500)) }

.sub { 
  color: rgb(var(--neutral-500)); 
  margin-bottom: 8px; 
  font-size: 13px;
}
.last-update {
  font-size: 11px;
  color: rgb(var(--neutral-400));
  margin-bottom: 0;
}

/* Stat tiles grid - matching oMLX serving-stat-tile with 2x2 on mobile, 4-across on desktop */
.stat-grid { 
  display: grid; 
  grid-template-columns: repeat(2, 1fr);
  gap: 16px; 
  margin-bottom: 24px;
}
@media (min-width: 1024px) {
  .stat-grid {
    grid-template-columns: repeat(4, 1fr);
  }
}
.stat-tile {
  background: rgb(var(--white));
  border: 1px solid rgb(var(--neutral-200));
  border-radius: 16px;
  padding: 20px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 4px;
  min-width: 0;
}
.stat-tile .label { 
  font-size: 12px; 
  font-weight: 600; 
  color: rgb(var(--neutral-500));
  text-transform: uppercase;
  letter-spacing: 0.05em;
}
.stat-tile .value { 
  font-size: 28px; 
  font-weight: 600; 
  color: rgb(var(--neutral-900));
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
  line-height: 1.1;
}
.stat-tile .unit { 
  font-size: 14px; 
  color: rgb(var(--neutral-500));
  margin-left: 4px;
}

/* Cards - matching oMLX card style */
.card {
  background: rgb(var(--white));
  border: 1px solid rgb(var(--neutral-200));
  border-radius: 16px;
  margin-bottom: 16px;
  overflow: hidden;
}
.card-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 16px 24px;
  background: rgb(var(--neutral-100));
  border-bottom: 1px solid rgb(var(--neutral-200));
}
.card-header .icon { 
  width: 16px; 
  height: 16px; 
  color: rgb(var(--neutral-500));
}
.card-header .title { 
  font-size: 11px; 
  font-weight: 700; 
  text-transform: uppercase; 
  letter-spacing: 0.08em; 
  color: rgb(var(--neutral-600));
}
/* Custom-styled dropdowns. The native <select> arrow is drawn by the browser UA
   and ignores padding-right, so we disable it (appearance:none) and draw our own
   chevron via a background SVG positioned with explicit right padding. This gives
   full control over the arrow's spacing from the border. */
.dash-select {
  appearance: none;
  -webkit-appearance: none;
  -moz-appearance: none;
  padding: 6px 30px 6px 10px;
  border-radius: 8px;
  border: 1px solid rgb(var(--neutral-200));
  background-color: rgb(var(--neutral-50));
  background-image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='rgb(115,115,115)' stroke-width='2.5' stroke-linecap='round' stroke-linejoin='round'><polyline points='6 9 12 15 18 9'/></svg>");
  background-repeat: no-repeat;
  background-position: right 10px center;
  background-size: 12px;
  color: rgb(var(--neutral-900));
  font-size: 12px;
  font-weight: 600;
  font-family: inherit;
  cursor: pointer;
}
.card-body { padding: 20px 24px }
.card-body.split { 
  display: grid; 
  grid-template-columns: 1fr 1fr; 
  gap: 0;
}
.card-body.split > div { padding: 16px 0 }
.card-body.split > div:first-child { 
  padding-right: 24px; 
  border-right: 1px solid rgb(var(--neutral-100));
}
.card-body.split > div:last-child { padding-left: 24px }

/* Rows */
.row { 
  display: flex; 
  justify-content: space-between; 
  padding: 6px 0; 
  font-size: 14px;
}
.row .k { color: rgb(var(--neutral-500)) } 
.row .v { 
  font-weight: 600; 
  font-variant-numeric: tabular-nums;
  color: rgb(var(--neutral-900));
}
.ok { color: rgb(var(--green-500)) } 
.warn { color: rgb(var(--yellow-500)) } 
.bad { color: rgb(var(--red-500)) } 
.muted { color: rgb(var(--neutral-400)) }

/* Gauge bar - matching oMLX gauge-track */
.gauge-track { 
  height: 10px; 
  background: rgb(var(--neutral-200));
  border-radius: 5px; 
  overflow: hidden; 
  position: relative;
}
.gauge-fill { 
  height: 100%; 
  border-radius: 5px; 
  transition: width 0.3s;
}
.gauge-fill.ok { background: rgb(var(--green-500)) } 
.gauge-fill.warn { background: rgb(var(--yellow-500)) } 
.gauge-fill.bad { background: rgb(var(--red-500)) }
.gauge-limit-marker {
  position: absolute;
  top: -2px;
  bottom: -2px;
  width: 2px;
  background: rgb(var(--neutral-600));
  z-index: 10;
}
.gauge-limit-label {
  position: absolute;
  top: -18px;
  font-size: 10px;
  color: rgb(var(--neutral-500));
  white-space: nowrap;
  transform: translateX(-50%);
}
.gauge-fill-right {
  position: absolute;
  right: 0;
  top: 0;
  height: 100%;
  border-radius: 5px;
  transition: width 0.3s;
  background: rgb(59 130 246);
  opacity: 0.6;
}

/* Speed stats */
.speed-grid { 
  display: grid; 
  grid-template-columns: 1fr 1fr; 
  gap: 0;
}
.speed-cell { padding: 20px 24px }
.speed-cell:first-child { 
  border-right: 1px solid rgb(var(--neutral-100));
}
.speed-cell .label { 
  font-size: 12px; 
  color: rgb(var(--neutral-500));
  margin-bottom: 4px;
}
.speed-cell .value { 
  font-size: 24px; 
  font-weight: 700; 
  color: rgb(var(--neutral-900));
  font-variant-numeric: tabular-nums;
}

/* Batch distribution */
.batch-grid { 
  display: flex; 
  gap: 8px; 
  flex-wrap: wrap;
}
.batch-item {
  flex: 1;
  min-width: 60px;
  text-align: center;
  padding: 12px 8px;
  background: rgb(var(--neutral-50));
  border-radius: 12px;
}
.batch-item .num { 
  font-size: 20px; 
  font-weight: 700; 
  color: rgb(var(--neutral-900));
  font-variant-numeric: tabular-nums;
}
.batch-item .lbl { 
  font-size: 11px; 
  color: rgb(var(--neutral-500));
  margin-top: 2px;
}
@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

/* ============================================
   UI THEME: oMLX Mod
   Inspired by oMLX dashboard aesthetic
   ============================================ */

body.ui-omlx-mod {
  --surface-0: 10 10 11;
  --surface-1: 18 18 19;
  --surface-2: 24 24 26;
  --surface-3: 32 32 35;
  --border-subtle: 40 40 44;
  --border-strong: 56 56 60;
  
  --text-primary: 240 240 242;
  --text-secondary: 160 160 168;
  --text-tertiary: 110 110 118;
  
  --accent-blue: 59 130 246;
  --accent-green: 52 199 123;
  --accent-yellow: 255 199 0;
  --accent-red: 255 99 99;
  --accent-purple: 175 82 222;
}

body.ui-omlx-mod .top-nav {
  background: rgba(var(--surface-1), 0.85);
  backdrop-filter: blur(20px) saturate(180%);
  border-bottom: 1px solid rgb(var(--border-subtle));
}

body.ui-omlx-mod .card {
  background: rgb(var(--surface-2));
  border: 1px solid rgb(var(--border-subtle));
  border-radius: 12px;
}

body.ui-omlx-mod .card-header {
  background: rgb(var(--surface-3));
  border-bottom: 1px solid rgb(var(--border-subtle));
}

body.ui-omlx-mod .stat-tile {
  background: linear-gradient(135deg, rgb(var(--surface-2)) 0%, rgb(var(--surface-3)) 100%);
  border: 1px solid rgb(var(--border-subtle));
  border-radius: 12px;
  transition: all 0.2s ease;
}

body.ui-omlx-mod .stat-tile:hover {
  border-color: rgb(var(--border-strong));
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
}

body.ui-omlx-mod .dash-select {
  background: rgb(var(--surface-2));
  border: 1px solid rgb(var(--border-subtle));
  color: rgb(var(--text-primary));
}

body.ui-omlx-mod .dash-select:hover {
  border-color: rgb(var(--border-strong));
}

body.ui-omlx-mod button {
  transition: all 0.15s ease;
}

body.ui-omlx-mod button:hover {
  transform: translateY(-1px);
}

/* ============================================
   UI THEME: Dense Data
   Grafana-style grid layout with tighter spacing
   ============================================ */

body.ui-dense .container {
  max-width: 1600px;
  padding: 16px 20px;
}

body.ui-dense .stat-grid {
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

body.ui-dense .card {
  margin-bottom: 12px;
}

body.ui-dense .card-header {
  padding: 12px 16px;
}

body.ui-dense .card-body {
  padding: 16px;
}
.no-controls :is(#restart-btn,#unload-btn),.no-benchmark #bench-run-btn,
.no-chat :is([data-view="chat"],[data-page="chat"]),
.read-only :is(#clear-btn,#settings-upstream,[onclick="saveUpstream()"]){display:none!important}
__GRAPHITE_CSS__
__TRENDS_CSS__
__LAB_CSS__
</style>
</head>
<body class="bg-grain">
<!-- Top Navigation Bar -->
<nav class="top-nav">
  <div class="nav-brand">
    <span class="dot" id="nav-status-dot"></span>
    Inference Cockpit
  </div>
  <a class="nav-item active" href="#" data-view="dashboard">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/></svg>
    Dashboard
  </a>
  <a class="nav-item" href="#" data-view="logs">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg>
    Logs
  </a>
  <a class="nav-item" href="#" data-view="models">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>
    Models
  </a>
  <a class="nav-item" href="#" data-view="bench">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
    Bench
  </a>
  <a class="nav-item" href="#" data-view="chat">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
    Chat
  </a>
  <a class="nav-item" href="#" data-view="settings">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
    Settings
  </a>
  <div class="nav-spacer"></div>
  <div class="nav-status" id="nav-status">
    <span id="nav-version">v__COCKPIT_VERSION__</span>
    <span style="margin:0 8px;color:rgb(var(--neutral-300))">•</span>
    <span id="nav-uptime">—</span>
  </div>
  <button class="theme-toggle" id="theme-toggle" title="Toggle dark mode" aria-label="Toggle dark mode">
    <svg class="icon-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>
    <svg class="icon-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>
  </button>
  <select id="ui-theme-select" class="dash-select" title="Select UI layout" style="margin-left:8px">
    <option value="graphite">Graphite</option>
    <option value="omlx-mod">oMLX Mod</option>
    <option value="dense">Dense Data</option>
  </select>
</nav>
__GRAPHITE_HTML__
<div class="container">
<div id="dashboard-content">

<!-- Server Control Bar -->
<div style="display:flex;align-items:center;gap:16px;padding:16px 24px;background:rgb(var(--white));border:1px solid rgb(var(--neutral-200));border-radius:12px;margin-bottom:20px">
  <div style="display:flex;flex-direction:column;gap:6px">
    <div style="display:flex;align-items:center;gap:10px">
      <span class="dot" id="server-status-dot" style="width:10px;height:10px;border-radius:50%;background:rgb(var(--neutral-400))"></span>
      <span id="server-status-text" style="font-size:14px;font-weight:600;color:rgb(var(--neutral-700))">Checking…</span>
    </div>
    <div id="server-meta" style="display:flex;gap:16px;align-items:center;font-size:12px;color:rgb(var(--neutral-500));padding-left:20px">
      <span id="meta-pid">—</span>
      <span id="meta-model">—</span>
      <span id="meta-uptime">—</span>
      <span id="meta-requests">—</span>
    </div>
  </div>
  <div style="flex:1"></div>
  <button id="restart-btn" onclick="restartServer()" 
          style="padding:8px 16px;background:rgb(var(--neutral-50));border:1px solid rgb(var(--neutral-200));border-radius:8px;cursor:pointer;font-size:13px;font-weight:500;color:rgb(var(--neutral-700));display:flex;align-items:center;gap:6px">
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
    Restart Server
  </button>
  <button id="unload-btn" onclick="unloadModels()" 
          style="padding:8px 16px;background:rgb(var(--neutral-50));border:1px solid rgb(var(--neutral-200));border-radius:8px;cursor:pointer;font-size:13px;font-weight:500;color:rgb(var(--neutral-700));display:flex;align-items:center;gap:6px">
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/></svg>
    Unload Models
  </button>
</div>

<!-- Serving Stats Section -->
<div class="card">
  <div class="card-header">
    <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12V7H5a2 2 0 0 1 0-4h14v4"/><path d="M3 5v14a2 2 0 0 0 2 2h16v-5"/><path d="M18 12a2 2 0 0 0 0 4h4v-4Z"/></svg>
    <span class="title">Stats</span>
    <!-- Controls pushed to the far right. Order: Clear, Session, All Time, Models. -->
    <div style="margin-left:auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap">
      <button id="clear-btn" onclick="clearStats()"
              style="padding:6px 14px;border-radius:6px;border:1px solid rgb(var(--neutral-200));background:rgb(var(--neutral-50));color:rgb(var(--neutral-500));cursor:pointer;font-size:12px;display:flex;align-items:center;gap:4px"
              title="Clear session stats">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>
        Clear
      </button>
      <button onclick="window.usageScope='session';tick()"
              style="padding:6px 14px;border-radius:6px;border:1px solid rgb(var(--neutral-200));background:rgb(var(--neutral-900));color:white;cursor:pointer;font-size:12px;font-weight:600"
              id="scope-session">
        Session
      </button>
      <button onclick="window.usageScope='alltime';tick()"
              style="padding:6px 14px;border-radius:6px;border:1px solid rgb(var(--neutral-200));background:rgb(var(--neutral-50));color:rgb(var(--neutral-700));cursor:pointer;font-size:12px;font-weight:600"
              id="scope-alltime">
        All Time
      </button>
      <select id="model-selector" class="dash-select"
              onchange="window.selectedModel=this.value;tick()"
              style="min-width:180px">
        <option value="">All Models</option>
      </select>
    </div>
  </div>
  <div class="card-body">

<!-- Stat tiles -->
<div class="stat-grid" id="stat-grid"></div>

<!-- Speed Stats -->
<div style="margin-top:16px;padding-top:16px;border-top:1px solid rgb(var(--neutral-100))">
  <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.08em;color:rgb(var(--neutral-600));margin-bottom:12px">Average Speed</div>
  <div class="card-body split" id="speed-stats">
    <div class="speed-cell">
      <div class="label">Prompt Processing</div>
      <div class="value" id="prefill-tps">—</div>
    </div>
    <div class="speed-cell">
      <div class="label">Token Generation</div>
      <div class="value" id="gen-tps">—</div>
    </div>
  </div>
</div>

  </div>
</div>

<!-- Active Models -->
<div class="card">
  <div class="card-header">
    <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>
    <span class="title">Active Models</span>
  </div>
  <div class="card-body model-layout" style="display:grid;grid-template-columns:1fr 280px;gap:24px;align-items:start">
    
<!-- Left column: Memory gauge + models -->
<div>
  <!-- Memory Pressure Gauge -->
  <div id="memory-pressure-gauge" style="margin-bottom:16px;padding-bottom:16px;border-bottom:1px solid rgb(var(--neutral-100))"></div>
  
  <!-- System Memory section: a STABLE node outside the gauge, so it isn't blown
       away (and re-jittered) every tick when the gauge innerHTML is replaced. -->
  <div id="system-memory-section" style="margin-bottom:16px">
    <div id="system-memory-header" style="font-size:11px;font-weight:600;color:rgb(var(--neutral-600));margin-bottom:8px">System Memory</div>
    <div id="system-memory-info" style="font-size:12px;color:rgb(var(--neutral-500))">
      Loading system memory info...
    </div>
  </div>
  
  <div id="active-models-card"></div>
</div>

<!-- Right column: Memory breakdown sidebar -->
<div id="memory-breakdown-sidebar" style="background:rgb(var(--neutral-50));border-radius:12px;padding:16px;height:fit-content">
  <div style="font-size:11px;font-weight:600;color:rgb(var(--neutral-600));margin-bottom:12px">Memory Breakdown</div>
  <div id="memory-breakdown-content"></div>
</div>

  </div>
  
  <!-- Expandable Scheduler Section -->
  <div style="margin-top:20px;padding:12px 16px;background:rgb(var(--neutral-50));border-radius:8px;border:1px solid rgb(var(--neutral-200))">
    <button id="scheduler-toggle" onclick="toggleScheduler()" 
            style="width:100%;padding:8px 12px;background:transparent;border:none;cursor:pointer;display:flex;align-items:center;justify-content:space-between;font-size:14px;font-weight:700;color:rgb(var(--neutral-900))">
      <span style="display:flex;align-items:center;gap:10px">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><line x1="9" y1="9" x2="15" y2="15"/><line x1="15" y1="9" x2="9" y2="15"/></svg>
        Scheduler Details
      </span>
      <svg id="scheduler-chevron" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="transform:rotate(0deg);transition:transform 0.2s"><polyline points="6 9 12 15 18 9"/></svg>
    </button>
    <div id="scheduler-details" style="display:none;margin-top:10px;padding-top:10px;border-top:1px solid rgb(var(--neutral-200))">
      <div id="scheduler-card"></div>
    </div>
  </div>
</div>

<!-- Usage History -->
<div class="card g-history">
  <div class="card-header">
    <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3v18h18"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/></svg>
    <span class="title">Usage History</span>
    <!-- Controls pushed to the far right: period dropdown + model selector. -->
    <div style="margin-left:auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap">
      <select id="usage-period-select" class="dash-select" onchange="window.usagePeriod=this.value;renderUsageHistory()">
        <option value="today">Today</option>
      </select>
      <select id="usage-model-select" class="dash-select" onchange="window.usageModel=this.value;renderUsageHistory()"
              style="min-width:160px">
        <option value="">All Models</option>
      </select>
    </div>
  </div>
  <div class="card-body" id="usage-history-card"></div>
</div>

<!-- Cache Observability -->
<div class="card">
  <div class="card-header">
    <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>
    <span class="title">Cache</span>
  </div>
  <div class="card-body" id="cache-card"></div>
</div>

<!-- Three-column row: Requests, Health, Engine Details -->
<div style="display:grid;grid-template-columns:repeat(3, 1fr);gap:16px;margin-bottom:16px">
  
  <!-- Requests -->
  <div class="card" style="margin:0">
    <div class="card-header">
      <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>
      <span class="title">Requests</span>
    </div>
    <div class="card-body" id="requests-card"></div>
  </div>

  <!-- Health -->
  <div class="card" style="margin:0">
    <div class="card-header">
      <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
      <span class="title">Health</span>
    </div>
    <div class="card-body" id="health-card"></div>
  </div>

  <!-- Engine Details -->
  <div class="card" style="margin:0">
    <div class="card-header">
      <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
      <span class="title">Engine Details</span>
    </div>
    <div class="card-body" id="engine-versions-card"></div>
  </div>

</div>

</div><!-- end dashboard-content -->
</div><!-- end container -->

<script>
// Inject provider info from Python
const PROVIDER_NAME = "__PROVIDER_NAME__";
const UPSTREAM_URL = __UPSTREAM_URL_JSON__;
const ENDPOINT_EPOCH = __ENDPOINT_EPOCH_JSON__;
function cockpitPost(path, options = {}) {
  return fetch(path, {...options, method: 'POST',
    headers: {...options.headers, 'X-Cockpit-Epoch': ENDPOINT_EPOCH}});
}
const readOnly = __READ_ONLY__;
const capabilities = new Set(__CAPABILITIES__);

// Global helper for stat rows (used by Models, Settings views)
function statRow(label, value) {
  return `<div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid rgb(var(--neutral-100))">
    <span style="color:rgb(var(--neutral-500));font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:0.04em">${escapeHtml(label)}</span>
    <span style="color:rgb(var(--neutral-900));font-size:13px;font-weight:500;text-align:right;max-width:60%;word-break:break-all">${value}</span>
  </div>`;
}

const fmt = (x, d=1) => x == null ? '—' : Number(x).toLocaleString(undefined, {maximumFractionDigits: d});
const gb = x => x == null ? '—' : (x).toFixed(2) + ' GB';
// Compact number formatting (oMLX style): 48.8M, 675.6K, 334
const fmtCompact = x => {
  if (x == null) return '—';
  const n = Number(x);
  if (Math.abs(n) >= 1e9) return (n / 1e9).toFixed(1) + 'B';
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1) + 'M';
  if (Math.abs(n) >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return n.toLocaleString(undefined, {maximumFractionDigits: 0});
};

// Initialize usage scope
window.usageScope = 'session';
window.selectedModel = '';
window.usageModel = '';

// Navigation state
window.currentView = 'dashboard';

// Handle navigation clicks
function initNavigation() {
  for (const feature of ['controls','benchmark','chat']) {
    document.body.classList.toggle('no-'+feature, !capabilities.has(feature));
  }
  if (readOnly) {
    document.body.classList.add('read-only');
    document.querySelector('.nav-brand').append(' · Read only');
    document.querySelector('.g-brand').textContent='Cockpit · Read only';
  }
  const navItems = document.querySelectorAll('.top-nav .nav-item');
  navItems.forEach(item => {
    item.addEventListener('click', (e) => {
      e.preventDefault();
      const view = item.dataset.view;
      switchView(view);
    });
  });
}

function switchView(view) {
  if (!capabilities.has('chat') && view==='chat') return;
  window.currentView = view;
  
  // Update active nav item
  document.querySelectorAll('.top-nav .nav-item').forEach(item => {
    item.classList.toggle('active', item.dataset.view === view);
  });
  
  // Show/hide main content based on view
  const container = document.querySelector('.container');
  const dashboardContent = document.getElementById('dashboard-content');
  
  if (view === 'dashboard') {
    if (dashboardContent) dashboardContent.style.display = 'block';
    // Hide any other view containers
    document.querySelectorAll('.view-container').forEach(el => {
      if (el.id !== 'dashboard-content') el.style.display = 'none';
    });
  } else {
    // Hide dashboard content
    if (dashboardContent) dashboardContent.style.display = 'none';
    
    // Hide ALL other view containers first
    document.querySelectorAll('.view-container').forEach(el => {
      if (el.id !== view + '-content') el.style.display = 'none';
    });
    
    // Show the selected view
    let viewEl = document.getElementById(view + '-content');
    if (!viewEl) {
      // Create view container
      viewEl = document.createElement('div');
      viewEl.id = view + '-content';
      viewEl.className = 'view-container';
      viewEl.style.display = 'none';
      
      if (view === 'logs') {
        // Create Logs view with full UI matching oMLX style
        viewEl.innerHTML = `
          <div style="display:flex;flex-direction:column;gap:16px">
            <!-- Settings Card -->
            <div class="card">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M12 1v6m0 6v6m-7-7h14"/></svg>
                <span class="title">Log Viewer Settings</span>
              </div>
              <div class="card-body">
                <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
                  <select id="log-file-select" class="dash-select" onchange="loadLogs()" style="min-width:180px">
                    <option value="splash-prod-serve.log">splash-prod-serve.log</option>
                  </select>
                  <select id="log-lines-select" class="dash-select" onchange="loadLogs()">
                    <option value="50">50 lines</option>
                    <option value="100" selected>100 lines</option>
                    <option value="200">200 lines</option>
                    <option value="500">500 lines</option>
                    <option value="1000">1000 lines</option>
                  </select>
                  <select id="log-level-select" class="dash-select" onchange="loadLogs()">
                    <option value="all" selected>All levels</option>
                    <option value="error">Error only</option>
                    <option value="warning">Warning+</option>
                    <option value="info">Info+</option>
                    <option value="debug">Debug+</option>
                  </select>
                  <select id="log-refresh-select" class="dash-select" onchange="setupLogAutoRefresh()">
                    <option value="0">Manual only</option>
                    <option value="5" selected>Auto: 5s</option>
                    <option value="10">Auto: 10s</option>
                    <option value="30">Auto: 30s</option>
                    <option value="60">Auto: 60s</option>
                  </select>
                  <button onclick="loadLogs()" style="padding:6px 12px;background:rgb(var(--neutral-50));border:1px solid rgb(var(--neutral-200));border-radius:6px;cursor:pointer;font-size:12px;color:rgb(var(--neutral-700))">Refresh</button>
                </div>
              </div>
            </div>

            <!-- Logs Display Card -->
            <div class="card">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg>
                <span class="title">Server Logs</span>
                <div style="margin-left:auto;display:flex;gap:8px;align-items:center">
                  <button id="log-table-btn" onclick="setLogView('table')" style="padding:6px 12px;background:rgb(59, 130, 246);border:1px solid rgb(59, 130, 246);border-radius:6px;cursor:pointer;font-size:12px;color:white;font-weight:600">Table</button>
                  <button id="log-raw-btn" onclick="setLogView('raw')" style="padding:6px 12px;background:rgb(var(--neutral-50));border:1px solid rgb(var(--neutral-200));border-radius:6px;cursor:pointer;font-size:12px;color:rgb(var(--neutral-700))">Raw</button>
                </div>
              </div>
              <div class="card-body" style="padding:0">
                <div id="logs-content" style="background:rgb(15, 15, 15);color:rgb(220, 220, 220);font-family:'Monaco','Menlo',monospace;font-size:12px;line-height:1.6;padding:0;max-height:700px;overflow-y:auto">
                  <div id="log-detail-panel" style="display:none;padding:12px 16px;background:rgb(25, 25, 30);border-bottom:2px solid rgb(59, 130, 246);font-size:12px">
                    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
                      <span style="font-weight:600;color:rgb(59, 130, 246)">Selected Log Entry</span>
                      <button onclick="hideLogDetail()" style="padding:4px 8px;background:rgb(40, 40, 45);border:1px solid rgb(60, 60, 65);border-radius:4px;cursor:pointer;font-size:11px;color:rgb(200, 200, 200)">Close</button>
                    </div>
                    <div id="log-detail-content" style="color:rgb(220, 220, 220);white-space:pre-wrap;word-break:break-word;line-height:1.5"></div>
                  </div>
                  <div id="logs-table-view">
                    <table style="width:100%;border-collapse:collapse">
                      <thead style="position:sticky;top:0;background:rgb(25, 25, 25);z-index:10">
                        <tr>
                          <th style="padding:8px 12px;text-align:left;font-weight:600;border-bottom:1px solid rgb(50, 50, 50);width:100px">Time</th>
                          <th style="padding:8px 12px;text-align:left;font-weight:600;border-bottom:1px solid rgb(50, 50, 50);width:80px">Level</th>
                          <th style="padding:8px 12px;text-align:left;font-weight:600;border-bottom:1px solid rgb(50, 50, 50);width:150px">Module</th>
                          <th style="padding:8px 12px;text-align:left;font-weight:600;border-bottom:1px solid rgb(50, 50, 50)">Message</th>
                        </tr>
                      </thead>
                      <tbody id="logs-tbody">
                        <tr><td colspan="4" style="padding:20px;text-align:center;color:rgb(150, 150, 150)">Loading logs...</td></tr>
                      </tbody>
                    </table>
                  </div>
                  <div id="logs-raw-view" style="display:none;padding:16px;white-space:pre-wrap;word-break:break-all;line-height:1.6;font-size:12px;color:rgb(220, 220, 220)">
                    Loading logs...
                  </div>
                </div>
              </div>
            </div>
          </div>
        `;
      } else if (view === 'chat') {
        // Embed Splash's native chat client
        viewEl.innerHTML = `
          <div class="card" style="height:calc(100vh - 120px);display:flex;flex-direction:column">
            <div class="card-header">
              <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
              <span class="title">Splash Chat</span>
              <a href="${escapeHtml(UPSTREAM_URL)}/" target="_blank" style="margin-left:auto;font-size:12px;color:rgb(59, 130, 246);text-decoration:none" title="Open in new tab">↗ Open in new tab</a>
            </div>
            <div class="card-body" style="padding:0;flex:1;display:flex;overflow:hidden">
              <iframe src="${escapeHtml(UPSTREAM_URL)}/" style="flex:1;border:none;width:100%;height:100%" title="Splash Chat"></iframe>
            </div>
          </div>
        `;
      } else if (view === 'models') {
        // Models view — rich detail from /api/models
        viewEl.innerHTML = `
          <div id="models-content-inner" style="display:flex;flex-direction:column;gap:16px">
            <div class="card">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>
                <span class="title">Model Details</span>
                <button onclick="loadModelsView()" style="margin-left:auto;padding:6px 12px;background:rgb(var(--neutral-50));border:1px solid rgb(var(--neutral-200));border-radius:6px;cursor:pointer;font-size:12px;color:rgb(var(--neutral-700))">Refresh</button>
              </div>
              <div class="card-body" id="models-body">
                <p style="color:rgb(var(--neutral-500));text-align:center;padding:20px 0">Loading model data…</p>
              </div>
            </div>
            <div class="card">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="6" width="20" height="12" rx="2"/><path d="M12 12h.01"/><path d="M17 12h.01"/><path d="M7 12h.01"/></svg>
                <span class="title">Memory Breakdown</span>
              </div>
              <div class="card-body" id="models-memory-body">
                <p style="color:rgb(var(--neutral-500));text-align:center;padding:20px 0">Loading…</p>
              </div>
            </div>
          </div>
        `;
        // Note: initialization deferred until after appendChild in the common path below
      } else if (view === 'bench') {
        // Bench view — comprehensive oMLX-style benchmark
        viewEl.innerHTML = `
          <div style="display:flex;flex-direction:column;gap:16px">
            <div class="card">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
                <span class="title">Benchmark Configuration</span>
              </div>
              <div class="card-body">
                <div class="lab-line" id="lab-presets"><label>Trials <select id="lab-trials" class="dash-select"><option>1</option><option>3</option><option>5</option></select></label></div>
                <p>Repeated trials report medians. Presets change settings without starting a run. Batch tests use the shortest selected prompt. Wall speed counts output tokens over the full elapsed time. Decode estimate uses the shorter window after the last first token and can overstate throughput.</p>
                <div style="display:grid;grid-template-columns:repeat(auto-fit, minmax(200px, 1fr));gap:16px;margin-bottom:16px">
                  <div>
                    <label style="display:block;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:6px">Prompt Lengths</label>
                    <div id="bench-prompt-lengths" style="display:flex;flex-wrap:wrap;gap:8px"></div>
                  </div>
                  <div>
                    <label style="display:block;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:6px">Generation Length</label>
                    <select id="bench-gen-length" class="dash-select" style="width:100%">
                      <option value="64">64</option>
                      <option value="128" selected>128</option>
                      <option value="256">256</option>
                      <option value="512">512</option>
                    </select>
                  </div>
                  <div>
                    <label style="display:block;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:6px">Context Profile</label>
                    <select id="bench-context" class="dash-select" style="width:100%">
                      <option value="code_python">Code (Python)</option>
                      <option value="novel_en">Novel (English)</option>
                    </select>
                  </div>
                  <div>
                    <label style="display:block;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:6px">Warmup Mode</label>
                    <select id="bench-warmup" class="dash-select" style="width:100%">
                      <option value="quick">Quick (32 tokens)</option>
                      <option value="ane_2048">Full (2049 tokens)</option>
                    </select>
                  </div>
                </div>
                <div style="margin-bottom:16px">
                  <label style="display:block;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:6px">Batch Sizes (optional)</label>
                  <div id="bench-batch-sizes" style="display:flex;flex-wrap:wrap;gap:8px"></div>
                </div>
                <button id="bench-run-btn" onclick="startBench()" style="padding:10px 20px;background:rgb(59, 130, 246);border:none;border-radius:8px;cursor:pointer;font-size:14px;font-weight:600;color:white;white-space:nowrap">
                  Run Benchmark
                </button>
              </div>
            </div>
            
            <div class="card" id="bench-progress-card" style="display:none">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
                <span class="title">Progress</span>
              </div>
              <div class="card-body">
                <div style="display:flex;align-items:center;gap:12px;margin-bottom:12px">
                  <div style="flex:1;height:8px;background:rgb(var(--neutral-200));border-radius:4px;overflow:hidden">
                    <div id="bench-progress-bar" style="height:100%;background:rgb(59, 130, 246);width:0%;transition:width 0.3s"></div>
                  </div>
                  <span id="bench-progress-text" style="font-size:12px;color:rgb(var(--neutral-600));font-weight:600">0%</span>
                </div>
                <div id="bench-current-test" style="font-size:13px;color:rgb(var(--neutral-700))"></div>
              </div>
            </div>
            
            <div class="card" id="bench-single-results-card" style="display:none">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
                <span class="title">Single Request Results</span>
              </div>
              <div class="card-body" style="overflow-x:auto">
                <table style="width:100%;border-collapse:collapse;font-size:13px">
                  <thead>
                    <tr style="border-bottom:2px solid rgb(var(--neutral-200));text-align:left">
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">PP Length</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">TG Length</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">TTFT (ms)</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">TPOT (ms)</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Wall tok/s</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Decode tok/s</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">PP tok/s</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">E2E (s)</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Total tok/s</th>
                    </tr>
                  </thead>
                  <tbody id="bench-single-tbody"></tbody>
                </table>
              </div>
            </div>
            
            <div class="card" id="bench-batch-results-card" style="display:none">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
                <span class="title">Batch Results</span>
              </div>
              <div class="card-body" style="overflow-x:auto">
                <table style="width:100%;border-collapse:collapse;font-size:13px">
                  <thead>
                    <tr style="border-bottom:2px solid rgb(var(--neutral-200));text-align:left">
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Batch Size</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">PP tok/s</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Wall tok/s</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Per request tok/s</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Scaling</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Latency range (s)</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Decode est. tok/s</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Avg TTFT (ms)</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">E2E (s)</th>
                      <th style="padding:8px 12px;font-weight:600;color:rgb(var(--neutral-600))">Total tok/s</th>
                    </tr>
                  </thead>
                  <tbody id="bench-batch-tbody"></tbody>
                </table>
              </div>
            </div>
            
            <div class="card" id="bench-summary-card" style="display:none">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>
                <span class="title">Summary</span>
              </div>
              <div class="card-body">
                <div id="bench-summary"></div>
              </div>
            </div>
            <section class="card" id="lab-history"></section>
          </div>
        `;
      } else if (view === 'settings') {
        // Settings view — preferences + system info
        viewEl.innerHTML = `
          <div style="display:flex;flex-direction:column;gap:16px">
            <div class="card">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
                <span class="title">Dashboard Settings</span>
              </div>
              <div class="card-body">
                <div style="display:flex;flex-direction:column;gap:16px">
                  <div style="display:flex;justify-content:space-between;align-items:center;padding:12px 0;border-bottom:1px solid rgb(var(--neutral-100))">
                    <div>
                      <div style="font-size:13px;font-weight:600;color:rgb(var(--neutral-900))">Splash Server URL</div>
                      <div style="font-size:12px;color:rgb(var(--neutral-500));margin-top:2px">Where Splash is listening, e.g. http://127.0.0.1:8001 or just 8001</div>
                      <div id="settings-upstream-status" style="font-size:12px;margin-top:4px"></div>
                    </div>
                    <div style="display:flex;gap:8px;align-items:center">
                      <input id="settings-upstream" type="text" class="dash-select" style="min-width:220px;font-family:Monaco,Menlo,monospace" spellcheck="false" onkeydown="if (event.key === 'Enter') saveUpstream()">
                      <button onclick="saveUpstream()" style="padding:6px 12px;background:rgb(59, 130, 246);border:1px solid rgb(59, 130, 246);border-radius:6px;cursor:pointer;font-size:12px;color:white;font-weight:600">Save</button>
                    </div>
                  </div>
                  <div style="display:flex;justify-content:space-between;align-items:center;padding:12px 0;border-bottom:1px solid rgb(var(--neutral-100))">
                    <div>
                      <div style="font-size:13px;font-weight:600;color:rgb(var(--neutral-900))">Dashboard Refresh Interval</div>
                      <div style="font-size:12px;color:rgb(var(--neutral-500));margin-top:2px">How often the dashboard auto-refreshes data</div>
                    </div>
                    <select id="settings-refresh" class="dash-select" onchange="saveSettings()">
                      <option value="2000" selected>2 seconds</option>
                      <option value="5000">5 seconds</option>
                      <option value="10000">10 seconds</option>
                      <option value="30000">30 seconds</option>
                      <option value="60000">60 seconds</option>
                    </select>
                  </div>
                  <div style="display:flex;justify-content:space-between;align-items:center;padding:12px 0;border-bottom:1px solid rgb(var(--neutral-100))">
                    <div>
                      <div style="font-size:13px;font-weight:600;color:rgb(var(--neutral-900))">Theme</div>
                      <div style="font-size:12px;color:rgb(var(--neutral-500));margin-top:2px">Light or dark mode</div>
                    </div>
                    <select id="settings-theme" class="dash-select" onchange="saveSettings()">
                      <option value="light">Light</option>
                      <option value="dark" selected>Dark</option>
                    </select>
                  </div>
                  <div style="display:flex;justify-content:space-between;align-items:center;padding:12px 0">
                    <div>
                      <div style="font-size:13px;font-weight:600;color:rgb(var(--neutral-900))">Show Usage Heatmap</div>
                      <div style="font-size:12px;color:rgb(var(--neutral-500));margin-top:2px">Display hourly usage heatmap on dashboard</div>
                    </div>
                    <label style="position:relative;display:inline-block;width:44px;height:24px;cursor:pointer">
                      <input type="checkbox" id="settings-heatmap" checked onchange="saveSettings()" style="opacity:0;width:0;height:0">
                      <span style="position:absolute;top:0;left:0;right:0;bottom:0;background:rgb(59, 130, 246);border-radius:12px;transition:0.2s">
                        <span style="position:absolute;top:2px;left:22px;width:20px;height:20px;background:white;border-radius:50%;transition:0.2s"></span>
                      </span>
                    </label>
                  </div>
                </div>
              </div>
            </div>
            <div class="card">
              <div class="card-header">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2" ry="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>
                <span class="title">System Information</span>
              </div>
              <div class="card-body" id="settings-system-info">
                <p style="color:rgb(var(--neutral-500));text-align:center;padding:20px 0">Loading…</p>
              </div>
            </div>
          </div>
        `;
        // Note: initialization deferred until after appendChild in the common path below
      } else {
        // Generic placeholder for other views
        viewEl.className = 'view-container card';
        viewEl.innerHTML = `
          <div class="card-header">
            <span class="title">${view.charAt(0).toUpperCase() + view.slice(1)}</span>
          </div>
          <div class="card-body">
            <p style="color: rgb(var(--neutral-500)); text-align: center; padding: 40px 0;">
              ${view.charAt(0).toUpperCase() + view.slice(1)} view coming soon...
            </p>
          </div>
        `;
      }
      
      container.appendChild(viewEl);
      
      // Initialize logs view if it's the logs view
      if (view === 'logs') {
        initLogsView();
      }
      // Initialize models view if it's the models view
      if (view === 'models') {
        loadModelsView();
      }
      // Initialize settings view if it's the settings view
      if (view === 'settings') {
        loadSettingsView();
        monitorView.configure();
      }
    }
    viewEl.style.display = 'block';
    if (view === 'bench') {
      if (!document.querySelector('#lab-presets button')) {
        initBenchView();
        lab.mount();
      } else lab.load();
    }
  }
}

// Logs view functions
let logAutoRefreshInterval = null;

async function initLogsView() {
  // Load available log files
  try {
    const resp = await fetch('/api/logs/list');
    const data = await resp.json();
    const select = document.getElementById('log-file-select');
    if (select && data.files) {
      select.innerHTML = data.files.map(f => 
        `<option value="${escapeHtml(f)}" ${f === 'splash-prod-serve.log' ? 'selected' : ''}>${escapeHtml(f)}</option>`
      ).join('');
    }
  } catch (e) {
    console.error('Failed to load log files:', e);
  }
  
  // Load initial logs
  loadLogs();
  
  // Setup auto-refresh
  setupLogAutoRefresh();
}

function setupLogAutoRefresh() {
  // Clear existing interval
  if (logAutoRefreshInterval) {
    clearInterval(logAutoRefreshInterval);
    logAutoRefreshInterval = null;
  }
  
  const refreshSelect = document.getElementById('log-refresh-select');
  if (!refreshSelect) return;
  
  const interval = parseInt(refreshSelect.value);
  if (interval > 0) {
    logAutoRefreshInterval = setInterval(loadLogs, interval * 1000);
  }
}

async function loadLogs() {
  const fileSelect = document.getElementById('log-file-select');
  const linesSelect = document.getElementById('log-lines-select');
  const levelSelect = document.getElementById('log-level-select');
  const tbody = document.getElementById('logs-tbody');
  
  if (!tbody) return;
  
  const file = fileSelect ? fileSelect.value : 'splash-prod-serve.log';
  const lines = linesSelect ? linesSelect.value : '100';
  const level = levelSelect ? levelSelect.value : 'all';
  
  tbody.innerHTML = '<tr><td colspan="4" style="padding:20px;text-align:center;color:rgb(150, 150, 150)">Loading logs...</td></tr>';
  
  try {
    const resp = await fetch(`/api/logs?file=${encodeURIComponent(file)}&lines=${lines}&level=${level}`);
    const data = await resp.json();
    
    if (data.error) {
      tbody.innerHTML = `<tr><td colspan="4" style="padding:20px;text-align:center;color:rgb(239, 68, 68)">Error: ${escapeHtml(data.error)}</td></tr>`;
      return;
    }
    
    if (!data.lines || data.lines.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" style="padding:20px;text-align:center;color:rgb(150, 150, 150)">No log entries found.</td></tr>';
      return;
    }
    
    // Parse and render log lines as table rows. Parsed entries are kept in
    // window._logEntries and rows reference them by index, so log text never
    // ends up inside an inline event handler.
    window._logEntries = [];
    const html = data.lines.map(line => {
      const trimmed = line.trim();
      
      // Try to parse structured log format (timestamp level module: message)
      // Example: "00:14:07 Done · request 1045 · input 146,852..."
      // Or: "2024-01-01 12:00:00 INFO omlx.server: Chat completion..."
      
      let time = '';
      let levelText = 'INFO';
      let module = '';
      let message = trimmed;
      
      // Try common patterns
      const timeMatch = trimmed.match(/^(\\d{2}:\\d{2}:\\d{2})/);
      if (timeMatch) {
        time = timeMatch[1];
        message = trimmed.substring(time.length).trim();
      } else {
        const isoTimeMatch = trimmed.match(/^(\\d{4}-\\d{2}-\\d{2}\\s+\\d{2}:\\d{2}:\\d{2})/);
        if (isoTimeMatch) {
          time = isoTimeMatch[1].split(' ')[1]; // Just the time part
          message = trimmed.substring(isoTimeMatch[0].length).trim();
        }
      }
      
      // Try to extract level
      const levelMatch = message.match(/^(TRACE|DEBUG|INFO|WARNING|ERROR|CRITICAL)\\s+/i);
      if (levelMatch) {
        levelText = levelMatch[1].toUpperCase();
        message = message.substring(levelMatch[0].length).trim();
      }
      
      // Try to extract module (format: module.name:)
      const moduleMatch = message.match(/^([\\w.]+):\\s*/);
      if (moduleMatch) {
        module = moduleMatch[1];
        message = message.substring(moduleMatch[0].length).trim();
      }
      
      // Determine color based on level
      let levelColor = 'rgb(150, 150, 150)'; // default gray
      if (levelText === 'ERROR' || levelText === 'CRITICAL') {
        levelColor = 'rgb(239, 68, 68)'; // red
      } else if (levelText === 'WARNING') {
        levelColor = 'rgb(234, 179, 8)'; // yellow
      } else if (levelText === 'INFO') {
        levelColor = 'rgb(59, 130, 246)'; // blue
      } else if (levelText === 'DEBUG' || levelText === 'TRACE') {
        levelColor = 'rgb(100, 100, 100)'; // darker gray
      }
      
      const idx = window._logEntries.push({time, levelText, module, message}) - 1;
      return `
        <tr style="border-bottom:1px solid rgb(35, 35, 35);cursor:pointer" data-log-idx="${idx}" onclick="showLogEntry(this)">
          <td style="padding:6px 12px;color:rgb(150, 150, 150);white-space:nowrap">${escapeHtml(time)}</td>
          <td style="padding:6px 12px;color:${levelColor};font-weight:600;white-space:nowrap">${escapeHtml(levelText)}</td>
          <td style="padding:6px 12px;color:rgb(180, 180, 180);white-space:nowrap">${escapeHtml(module)}</td>
          <td style="padding:6px 12px;color:rgb(220, 220, 220);word-break:break-word">${escapeHtml(message)}</td>
        </tr>
      `;
    }).join('');
    
    tbody.innerHTML = html;
    
    // Also populate raw view
    const rawView = document.getElementById('logs-raw-view');
    if (rawView) {
      rawView.textContent = data.lines.join('');
    }
    
    // Auto-scroll to bottom to show most recent logs
    setTimeout(() => {
      const logsContent = document.getElementById('logs-content');
      if (logsContent) {
        logsContent.scrollTop = logsContent.scrollHeight;
      }
    }, 50);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="4" style="padding:20px;text-align:center;color:rgb(239, 68, 68)">Error loading logs: ${escapeHtml(e.message)}</td></tr>`;
  }
}

function escapeHtml(text) {
  const div = document.createElement('div');
  div.textContent = text == null ? '' : String(text);
  return div.innerHTML.split('"').join('&quot;').split("'").join('&#39;');
}

function showLogEntry(row) {
  const e = (window._logEntries || [])[Number(row.dataset.logIdx)];
  if (e) showLogDetail(row, e.time, e.levelText, e.module, e.message);
}

function showLogDetail(row, time, level, module, message) {
  // Highlight the selected row
  document.querySelectorAll('#logs-tbody tr').forEach(tr => {
    tr.style.background = '';
  });
  row.style.background = 'rgb(35, 45, 60)';
  
  // Build detail content
  const detailContent = document.getElementById('log-detail-content');
  const detailPanel = document.getElementById('log-detail-panel');
  
  if (!detailContent || !detailPanel) return;
  
  let html = `<div style="margin-bottom:6px"><strong style="color:rgb(150, 150, 150)">Time:</strong> ${escapeHtml(time)}</div>`;
  html += `<div style="margin-bottom:6px"><strong style="color:rgb(150, 150, 150)">Level:</strong> <span style="color:${level === 'ERROR' || level === 'CRITICAL' ? 'rgb(239, 68, 68)' : level === 'WARNING' ? 'rgb(234, 179, 8)' : level === 'INFO' ? 'rgb(59, 130, 246)' : 'rgb(150, 150, 150)'}">${escapeHtml(level)}</span></div>`;
  if (module) {
    html += `<div style="margin-bottom:6px"><strong style="color:rgb(150, 150, 150)">Module:</strong> ${escapeHtml(module)}</div>`;
  }
  html += `<div style="margin-top:8px;padding-top:8px;border-top:1px solid rgb(50, 50, 55)"><strong style="color:rgb(150, 150, 150)">Message:</strong><br>${escapeHtml(message)}</div>`;
  
  detailContent.innerHTML = html;
  detailPanel.style.display = 'block';
}

function hideLogDetail() {
  const detailPanel = document.getElementById('log-detail-panel');
  if (detailPanel) {
    detailPanel.style.display = 'none';
  }
  
  // Remove row highlighting
  document.querySelectorAll('#logs-tbody tr').forEach(tr => {
    tr.style.background = '';
  });
}

let logViewMode = 'table'; // 'table' or 'raw'

function setLogView(mode) {
  logViewMode = mode;
  const tableBtn = document.getElementById('log-table-btn');
  const rawBtn = document.getElementById('log-raw-btn');
  const tableView = document.getElementById('logs-table-view');
  const rawView = document.getElementById('logs-raw-view');
  
  // Update button styles
  if (tableBtn && rawBtn) {
    if (mode === 'table') {
      tableBtn.style.background = 'rgb(59, 130, 246)';
      tableBtn.style.borderColor = 'rgb(59, 130, 246)';
      tableBtn.style.color = 'white';
      tableBtn.style.fontWeight = '600';
      
      rawBtn.style.background = 'rgb(var(--neutral-50))';
      rawBtn.style.borderColor = 'rgb(var(--neutral-200))';
      rawBtn.style.color = 'rgb(var(--neutral-700))';
      rawBtn.style.fontWeight = 'normal';
    } else {
      rawBtn.style.background = 'rgb(59, 130, 246)';
      rawBtn.style.borderColor = 'rgb(59, 130, 246)';
      rawBtn.style.color = 'white';
      rawBtn.style.fontWeight = '600';
      
      tableBtn.style.background = 'rgb(var(--neutral-50))';
      tableBtn.style.borderColor = 'rgb(var(--neutral-200))';
      tableBtn.style.color = 'rgb(var(--neutral-700))';
      tableBtn.style.fontWeight = 'normal';
    }
  }
  
  // Show/hide views
  if (tableView && rawView) {
    if (mode === 'table') {
      tableView.style.display = 'block';
      rawView.style.display = 'none';
    } else {
      tableView.style.display = 'none';
      rawView.style.display = 'block';
    }
  }
}

function toggleLogView() {
  setLogView(logViewMode === 'table' ? 'raw' : 'table');
}

// Models view functions
async function loadModelsView() {
  const bodyEl = document.getElementById('models-body');
  const memEl = document.getElementById('models-memory-body');
  if (!bodyEl) return;

  try {
    const [statusResp, dataResp] = await Promise.all([
      fetch('/api/models'),
      fetch('/api/data')
    ]);
    const status = await statusResp.json();
    const data = await dataResp.json();

    if (status.error) {
      bodyEl.innerHTML = `<p style="color:rgb(239,68,68);text-align:center;padding:20px 0">Error: ${escapeHtml(status.error)}</p>`;
      return;
    }

    const model = (data.models && data.models[0]) || {};
    const identity = status.identity || {};
    const memPlan = status.memory_plan || {};
    const modelInfo = memPlan.model || {};
    const budget = memPlan.budget || {};
    const device = memPlan.device || {};

    // Helper for bytes -> human readable
    function fmtBytes(b) {
      if (!b) return '—';
      if (b >= 1073741824) return (b / 1073741824).toFixed(1) + ' GB';
      if (b >= 1048576) return (b / 1048576).toFixed(1) + ' MB';
      if (b >= 1024) return (b / 1024).toFixed(1) + ' KB';
      return b + ' B';
    }

    // Build model details
    let html = '<div style="display:grid;grid-template-columns:1fr 1fr;gap:0 32px">';

    // Left column — identity & capabilities
    html += '<div>';
    html += statRow('Model ID', escapeHtml(model.id || '—'));
    html += statRow('Context Length', (model.context_length || model.max_model_len || 0).toLocaleString() + ' tokens');
    html += statRow('Owned By', escapeHtml(model.owned_by || '—'));
    html += statRow('Vision', model.vision ? '✅ Yes' : '❌ No');
    html += statRow('Input Modalities', (model.input_modalities || []).map(m => `<span style="background:rgb(var(--neutral-100));padding:2px 8px;border-radius:4px;font-size:11px;margin:2px">${escapeHtml(m)}</span>`).join('') || '—');

    // Limits
    if (model.limits) {
      const lim = model.limits;
      html += statRow('Max Request', fmtBytes(lim.request_bytes));
      html += statRow('Max Images', lim.images || '—');
      html += statRow('Max Image Size', fmtBytes(lim.image_bytes));
      html += statRow('Max PDF Size', fmtBytes(lim.pdf_bytes));
      html += statRow('Max PDF Pages', lim.pdf_pages || '—');
    }
    html += '</div>';

    // Right column — architecture & quantization
    html += '<div>';
    const cache = identity.cache || {};
    const kv = identity.kv || {};
    html += statRow('DType', escapeHtml(cache.dtype || '—'));
    html += statRow('Cached States', escapeHtml(cache.cached_states || '—'));
    html += statRow('Activations', escapeHtml(cache.activations || '—'));
    html += statRow('Block Tokens', cache.block_tokens || '—');
    html += statRow('KV Format', escapeHtml(kv.format || '—'));
    html += statRow('KV Quantization', escapeHtml(kv.quantization || '—'));
    html += statRow('KV Scale Type', escapeHtml(kv.scale_type || '—'));
    html += statRow('Key Layout', escapeHtml(kv.key_layout || '—'));
    html += statRow('Value Layout', escapeHtml(kv.value_layout || '—'));
    html += statRow('Attention Layers', modelInfo.attention_layers || '—');
    html += statRow('KV Heads', modelInfo.kv_heads || '—');
    html += statRow('Head Dimension', modelInfo.head_dimension || '—');
    html += statRow('KV Page Tokens', modelInfo.kv_page_tokens || '—');
    html += statRow('State Format', escapeHtml(modelInfo.state_format || '—'));
    html += '</div>';
    html += '</div>';

    // Device info bar
    if (device.device_name) {
      html += `<div style="margin-top:16px;padding:12px 16px;background:rgb(var(--neutral-50));border-radius:8px;display:flex;gap:24px;flex-wrap:wrap;font-size:12px;color:rgb(var(--neutral-600))">
        <span>🖥️ ${escapeHtml(device.device_name)}</span>
        <span>🎮 ${device.gpu_core_count || '?'} GPU cores</span>
        <span>💾 ${fmtBytes(device.physical_memory_bytes)} RAM</span>
        <span>macOS ${escapeHtml(device.macos_version || '?')}</span>
        ${device.has_unified_memory ? '<span>⚡ Unified Memory</span>' : ''}
      </div>`;
    }

    bodyEl.innerHTML = html;

    // Memory breakdown card
    if (memEl) {
      const mem = modelInfo.memory || {};
      let memHtml = '<div style="display:grid;grid-template-columns:1fr 1fr;gap:0 32px">';

      // Left — model weights
      memHtml += '<div>';
      memHtml += '<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.08em;color:rgb(var(--neutral-500));margin-bottom:8px">Model Weights</div>';
      memHtml += statRow('Target Weights', fmtBytes(mem.target_weights_bytes));
      memHtml += statRow('Draft Weights', fmtBytes(mem.draft_weights_bytes));
      memHtml += statRow('Vision Weights', fmtBytes(mem.vision_weights_bytes));
      memHtml += statRow('Shared Prefill', fmtBytes(mem.shared_prefill_bytes));
      memHtml += statRow('Shared Decode', fmtBytes(mem.shared_decode_bytes));
      memHtml += statRow('Lane State', fmtBytes(mem.lane_state_bytes));
      memHtml += '</div>';

      // Right — runtime overhead
      memHtml += '<div>';
      memHtml += '<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.08em;color:rgb(var(--neutral-500));margin-bottom:8px">Runtime & Budget</div>';
      memHtml += statRow('Page Table', fmtBytes(mem.page_table_bytes));
      memHtml += statRow('Pipeline Reserve', fmtBytes(mem.pipeline_reserve_bytes));
      memHtml += statRow('Runtime Overhead', fmtBytes(mem.runtime_overhead_reserve_bytes));
      memHtml += statRow('Streamed Table', fmtBytes(mem.streamed_table_bytes));
      memHtml += statRow('State Staging', fmtBytes(mem.state_staging_bytes));
      memHtml += statRow('KV Page Bytes', fmtBytes(mem.kv_page_bytes));

      // Budget summary
      if (budget.hard_budget_bytes) {
        memHtml += `<div style="margin-top:12px;padding:10px 14px;background:rgb(var(--neutral-50));border-radius:8px">
          <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.08em;color:rgb(var(--neutral-500));margin-bottom:6px">Memory Budget</div>
          <div style="display:flex;gap:16px;flex-wrap:wrap;font-size:12px">
            <span>Hard limit: <strong>${fmtBytes(budget.hard_budget_bytes)}</strong></span>
            <span>KV capacity: <strong>${fmtBytes(budget.kv_capacity_bytes)}</strong></span>
            <span>KV tokens: <strong>${(budget.kv_capacity_tokens || 0).toLocaleString()}</strong></span>
          </div>
        </div>`;
      }
      memHtml += '</div>';
      memHtml += '</div>';

      memEl.innerHTML = memHtml;
    }

  } catch (e) {
    bodyEl.innerHTML = `<p style="color:rgb(239,68,68);text-align:center;padding:20px 0">Failed to load: ${escapeHtml(e.message)}</p>`;
  }
}

// Chat view functions
let chatHistory = [];

async function sendChatMessage() {
  const input = document.getElementById('chat-input');
  const messagesContainer = document.getElementById('chat-messages');
  const reasoningCheckbox = document.getElementById('chat-reasoning');
  
  if (!input || !messagesContainer) return;
  
  const message = input.value.trim();
  if (!message) return;
  
  // Clear input
  input.value = '';
  
  // Add user message to history and display
  chatHistory.push({ role: 'user', content: message });
  appendChatMessage('user', message);
  
  // Add placeholder for assistant response
  const assistantMsgId = 'assistant-' + Date.now();
  appendChatMessage('assistant', 'Thinking...', assistantMsgId);
  
  try {
    // Call the dashboard proxy endpoint (which forwards to Splash)
    const response = await cockpitPost('/api/chat', {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        model: 'qwen4-splash',
        messages: chatHistory,
        stream: false,
        reasoning_effort: reasoningCheckbox && reasoningCheckbox.checked ? 'medium' : 'none'
      })
    });
    
    const data = await response.json();
    
    if (data.error) {
      updateChatMessage(assistantMsgId, 'Error: ' + data.error.message);
      return;
    }
    
    const assistantMessage = data.choices[0].message.content;
    
    // Add to history and update display
    chatHistory.push({ role: 'assistant', content: assistantMessage });
    updateChatMessage(assistantMsgId, assistantMessage);
    
  } catch (error) {
    updateChatMessage(assistantMsgId, 'Error: ' + error.message);
  }
}

function appendChatMessage(role, content, id = null) {
  const container = document.getElementById('chat-messages');
  if (!container) return;
  
  // Remove welcome message if this is the first message
  const welcome = container.querySelector('div[style*="text-align:center"]');
  if (welcome && container.children.length === 1) {
    welcome.remove();
  }
  
  const msgDiv = document.createElement('div');
  msgDiv.style.cssText = `margin-bottom:16px;display:flex;flex-direction:column;align-items:${role === 'user' ? 'flex-end' : 'flex-start'}`;
  if (id) msgDiv.id = id;
  
  const bubble = document.createElement('div');
  bubble.style.cssText = `max-width:80%;padding:12px 16px;border-radius:12px;font-size:14px;line-height:1.5;white-space:pre-wrap;word-break:break-word;${
    role === 'user' 
      ? 'background:rgb(59, 130, 246);color:white;border-bottom-right-radius:4px'
      : 'background:rgb(var(--neutral-100));color:rgb(var(--neutral-900));border-bottom-left-radius:4px'
  }`;
  bubble.textContent = content;
  
  const label = document.createElement('div');
  label.style.cssText = `font-size:11px;color:rgb(var(--neutral-500));margin-top:4px;${role === 'user' ? 'text-align:right' : 'text-align:left'}`;
  label.textContent = role === 'user' ? 'You' : 'Assistant';
  
  msgDiv.appendChild(bubble);
  msgDiv.appendChild(label);
  container.appendChild(msgDiv);
  
  // Scroll to bottom
  container.scrollTop = container.scrollHeight;
}

function updateChatMessage(id, content) {
  const msgDiv = document.getElementById(id);
  if (!msgDiv) return;
  
  const bubble = msgDiv.querySelector('div[style*="border-radius"]');
  if (bubble) {
    bubble.textContent = content;
  }
  
  // Scroll to bottom
  const container = document.getElementById('chat-messages');
  if (container) {
    container.scrollTop = container.scrollHeight;
  }
}

// Bench view functions — comprehensive oMLX-style benchmark
let benchPollInterval = null;
let benchSelectedLengths = new Set([1024, 4096, 8192]);
let benchSelectedBatchSizes = new Set();

async function initBenchView() {
  // Load config options from server
  try {
    const resp = await fetch('/api/bench/config');
    const config = await resp.json();
    
    // Render prompt length checkboxes
    const lengthsContainer = document.getElementById('bench-prompt-lengths');
    if (lengthsContainer) {
      lengthsContainer.innerHTML = config.prompt_lengths.map(len => `
        <label style="display:flex;align-items:center;gap:4px;padding:6px 10px;border:1px solid rgb(var(--neutral-200));border-radius:6px;cursor:pointer;font-size:12px;background:${benchSelectedLengths.has(len) ? 'rgb(59, 130, 246)' : 'rgb(var(--white))'};color:${benchSelectedLengths.has(len) ? 'white' : 'rgb(var(--neutral-700))'}">
          <input type="checkbox" value="${len}" ${benchSelectedLengths.has(len) ? 'checked' : ''} 
                 onchange="toggleBenchLength(${len}, this.checked)" style="display:none">
          ${len.toLocaleString()}
        </label>
      `).join('');
    }
    
    // Render batch size checkboxes
    const batchContainer = document.getElementById('bench-batch-sizes');
    if (batchContainer) {
      batchContainer.innerHTML = config.batch_sizes.map(bs => `
        <label style="display:flex;align-items:center;gap:4px;padding:6px 10px;border:1px solid rgb(var(--neutral-200));border-radius:6px;cursor:pointer;font-size:12px;background:${benchSelectedBatchSizes.has(bs) ? 'rgb(59, 130, 246)' : 'rgb(var(--white))'};color:${benchSelectedBatchSizes.has(bs) ? 'white' : 'rgb(var(--neutral-700))'}">
          <input type="checkbox" value="${bs}" ${benchSelectedBatchSizes.has(bs) ? 'checked' : ''} 
                 onchange="toggleBenchBatchSize(${bs}, this.checked)" style="display:none">
          ${bs}
        </label>
      `).join('');
    }
    
    // Set context profile options
    const contextSelect = document.getElementById('bench-context');
    if (contextSelect) {
      const profile = contextSelect.value;
      contextSelect.innerHTML = config.context_profiles.map(p => 
        `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`
      ).join('');
      if (profile) contextSelect.value = profile;
    }
  } catch (e) {
    console.error('Failed to load bench config:', e);
  }
}

function toggleBenchLength(len, checked) {
  if (checked) {
    benchSelectedLengths.add(len);
  } else {
    benchSelectedLengths.delete(len);
  }
  initBenchView(); // Re-render to update visual state
}

function toggleBenchBatchSize(bs, checked) {
  if (checked) {
    benchSelectedBatchSizes.add(bs);
  } else {
    benchSelectedBatchSizes.delete(bs);
  }
  initBenchView(); // Re-render to update visual state
}

async function startBench() {
  const runBtn = document.getElementById('bench-run-btn');
  const progressCard = document.getElementById('bench-progress-card');
  const singleResultsCard = document.getElementById('bench-single-results-card');
  const batchResultsCard = document.getElementById('bench-batch-results-card');
  const summaryCard = document.getElementById('bench-summary-card');
  
  if (benchSelectedLengths.size === 0) {
    alert('Please select at least one prompt length');
    return;
  }
  
  const config = {
    prompt_lengths: Array.from(benchSelectedLengths).sort((a, b) => a - b),
    generation_length: parseInt(document.getElementById('bench-gen-length').value),
    trials: Number(document.getElementById('lab-trials').value),
    batch_sizes: Array.from(benchSelectedBatchSizes).sort((a, b) => a - b),
    context_profile: document.getElementById('bench-context').value,
    warmup_mode: document.getElementById('bench-warmup').value,
  };
  
  // Hide previous results
  singleResultsCard.style.display = 'none';
  batchResultsCard.style.display = 'none';
  summaryCard.style.display = 'none';
  progressCard.style.display = 'block';
  
  runBtn.disabled = true;
  runBtn.textContent = 'Running…';
  
  try {
    const resp = await cockpitPost('/api/bench/run', {
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(config)
    });
    
    const data = await resp.json();
    if (data.error) {
      throw new Error(data.error);
    }
    
    // Start polling for status
    pollBenchStatus(data.bench_id);
    
  } catch (e) {
    alert('Failed to start benchmark: ' + e.message);
    runBtn.disabled = false;
    runBtn.textContent = 'Run Benchmark';
    progressCard.style.display = 'none';
  }
}

function pollBenchStatus(benchId) {
  if (benchPollInterval) {
    clearInterval(benchPollInterval);
  }
  
  benchPollInterval = setInterval(async () => {
    try {
      const resp = await fetch('/api/bench/status?id=' + benchId);
      const status = await resp.json();
      
      if (status.error) {
        clearInterval(benchPollInterval);
        benchPollInterval = null;
        alert('Benchmark error: ' + status.error);
        resetBenchUI();
        return;
      }
      
      // Update progress
      const progressBar = document.getElementById('bench-progress-bar');
      const progressText = document.getElementById('bench-progress-text');
      const currentTest = document.getElementById('bench-current-test');
      
      const pct = status.total_tests > 0 ? Math.round((status.progress / status.total_tests) * 100) : 0;
      if (progressBar) progressBar.style.width = pct + '%';
      if (progressText) progressText.textContent = pct + '%';
      if (currentTest) currentTest.textContent = status.current_test || '';
      
      // Update results if available
      if (status.results && status.results.length > 0) {
        renderSingleResults(status.results);
      }
      
      if (status.batch_results && status.batch_results.length > 0) {
        renderBatchResults(status.batch_results);
      }
      
      // Check if done
      if (status.status === 'completed') {
        clearInterval(benchPollInterval);
        benchPollInterval = null;
        renderSummary(status.results, status.batch_results);
        lab.load();
        resetBenchUI();
      } else if (status.status === 'error') {
        clearInterval(benchPollInterval);
        benchPollInterval = null;
        alert('Benchmark failed: ' + status.error_message);
        resetBenchUI();
      }
      
    } catch (e) {
      console.error('Failed to poll bench status:', e);
    }
  }, 1000);
}

function resetBenchUI() {
  const runBtn = document.getElementById('bench-run-btn');
  if (runBtn) {
    runBtn.disabled = false;
    runBtn.textContent = 'Run Benchmark';
  }
}

function renderSingleResults(results) {
  const card = document.getElementById('bench-single-results-card');
  const tbody = document.getElementById('bench-single-tbody');
  
  if (!card || !tbody) return;
  
  card.style.display = 'block';
  
  tbody.innerHTML = results.map(r => {
    if (r.error) {
      return `<tr style="border-bottom:1px solid rgb(var(--neutral-100))">
        <td style="padding:8px 12px">PP${r.prompt_length}</td>
        <td colspan="8" style="padding:8px 12px;color:rgb(239, 68, 68)">Error: ${escapeHtml(r.error)}</td>
      </tr>`;
    }
    
    return `<tr style="border-bottom:1px solid rgb(var(--neutral-100))">
      <td style="padding:8px 12px;font-weight:600">PP${r.prompt_length.toLocaleString()}</td>
      <td style="padding:8px 12px">${r.generation_length}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums">${r.ttft_ms ? r.ttft_ms.toFixed(1) : '—'}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums">${r.tpot_ms ? r.tpot_ms.toFixed(2) : '—'}</td>
      <td style="padding:8px 12px;font-weight:600">${lab.fmt(r.wall_tps)}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums;color:rgb(34, 197, 94)">${r.gen_tps ? r.gen_tps.toFixed(1) : '—'}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums;color:rgb(59, 130, 246)">${r.pp_tps ? r.pp_tps.toFixed(1) : '—'}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums">${r.e2e_latency_s ? r.e2e_latency_s.toFixed(3) : '—'}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums">${r.total_throughput ? r.total_throughput.toFixed(1) : '—'}</td>
    </tr>`;
  }).join('');
}

function renderBatchResults(results) {
  const card = document.getElementById('bench-batch-results-card');
  const tbody = document.getElementById('bench-batch-tbody');
  
  if (!card || !tbody) return;
  
  card.style.display = 'block';
  
  tbody.innerHTML = results.map(r => {
    if (r.error) {
      return `<tr style="border-bottom:1px solid rgb(var(--neutral-100))">
        <td style="padding:8px 12px">Batch ${r.batch_size}</td>
        <td colspan="9" style="padding:8px 12px;color:rgb(239, 68, 68)">Error: ${escapeHtml(r.error)}</td>
      </tr>`;
    }
    
    return `<tr style="border-bottom:1px solid rgb(var(--neutral-100))">
      <td style="padding:8px 12px;font-weight:600">${r.batch_size}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums;color:rgb(59, 130, 246)">${r.pp_tps ? r.pp_tps.toFixed(1) : '—'}</td>
      <td style="padding:8px 12px;font-weight:600">${lab.fmt(r.wall_tps)}</td>
      <td style="padding:8px 12px">${lab.fmt(r.per_request_tps)}</td>
      <td style="padding:8px 12px">${r.scaling?lab.fmt(r.scaling,2)+'×':'—'}</td>
      <td style="padding:8px 12px">${lab.fmt(r.min_latency_s,3)} – ${lab.fmt(r.max_latency_s,3)}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums;color:inherit">${r.tg_tps ? r.tg_tps.toFixed(1) : '—'}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums">${r.avg_ttft_ms ? r.avg_ttft_ms.toFixed(1) : '—'}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums">${r.e2e_latency_s ? r.e2e_latency_s.toFixed(3) : '—'}</td>
      <td style="padding:8px 12px;font-variant-numeric:tabular-nums">${r.total_throughput ? r.total_throughput.toFixed(1) : '—'}</td>
    </tr>`;
  }).join('');
}

function renderSummary(singleResults, batchResults) {
  const card = document.getElementById('bench-summary-card');
  const summaryEl = document.getElementById('bench-summary');
  
  if (!card || !summaryEl) return;
  
  card.style.display = 'block';
  
  let html = '<div style="display:grid;grid-template-columns:repeat(auto-fit, minmax(200px, 1fr));gap:16px">';
  
  // Best/worst gen throughput
  const validResults = singleResults.filter(r => !r.error && r.gen_tps);
  if (validResults.length > 0) {
    const best = Math.max(...validResults.map(r => r.gen_tps));
    const worst = Math.min(...validResults.map(r => r.gen_tps));
    const avg = validResults.reduce((sum, r) => sum + r.gen_tps, 0) / validResults.length;
    
    html += `
      <div style="padding:16px;background:rgb(var(--neutral-50));border-radius:8px">
        <div style="font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:8px">Best Gen Throughput</div>
        <div style="font-size:24px;font-weight:600;color:rgb(34, 197, 94)">${best.toFixed(1)} <span style="font-size:14px;color:rgb(var(--neutral-500))">tok/s</span></div>
      </div>
      <div style="padding:16px;background:rgb(var(--neutral-50));border-radius:8px">
        <div style="font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:8px">Average Gen Throughput</div>
        <div style="font-size:24px;font-weight:600;color:rgb(var(--neutral-900))">${avg.toFixed(1)} <span style="font-size:14px;color:rgb(var(--neutral-500))">tok/s</span></div>
      </div>
      <div style="padding:16px;background:rgb(var(--neutral-50));border-radius:8px">
        <div style="font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:8px">Worst Gen Throughput</div>
        <div style="font-size:24px;font-weight:600;color:rgb(239, 68, 68)">${worst.toFixed(1)} <span style="font-size:14px;color:rgb(var(--neutral-500))">tok/s</span></div>
      </div>
    `;
  }
  
  // Batch throughput summary
  const validBatchResults = batchResults.filter(r => !r.error && r.wall_tps);
  if (validBatchResults.length > 0) {
    const bestBatch = Math.max(...validBatchResults.map(r => r.wall_tps));
    const bestBatchSize = validBatchResults.find(r => r.wall_tps === bestBatch)?.batch_size;
    
    html += `
      <div style="padding:16px;background:rgb(var(--neutral-50));border-radius:8px;grid-column:1 / -1">
        <div style="font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:rgb(var(--neutral-500));margin-bottom:8px">Best batch · wall throughput</div>
        <div style="font-size:24px;font-weight:600;color:rgb(34, 197, 94)">${bestBatch.toFixed(1)} <span style="font-size:14px;color:rgb(var(--neutral-500))">tok/s at batch size ${bestBatchSize}</span></div>
      </div>
    `;
  }
  
  html += '</div>';
  summaryEl.innerHTML = html;
}

// Settings view functions
async function saveUpstream() {
  const input = document.getElementById('settings-upstream');
  const status = document.getElementById('settings-upstream-status');
  if (!input || !status) return;
  status.style.color = 'rgb(var(--neutral-500))';
  status.textContent = 'Saving…';
  try {
    const resp = await cockpitPost('/api/settings', {
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({upstream: input.value}),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || ('HTTP ' + resp.status));
    input.value = data.upstream;
    if (data.reachable === false) {
      status.style.color = 'rgb(234, 179, 8)';
      status.textContent = 'Saved, but Splash is not answering at ' + data.upstream + ' yet. Reloading…';
    } else {
      status.style.color = 'rgb(34, 197, 94)';
      status.textContent = 'Saved. Connected to ' + data.upstream + '. Reloading…';
    }
    // Reload so the chat view and every panel pick up the new server.
    setTimeout(() => location.reload(), 1200);
  } catch (e) {
    status.style.color = 'rgb(239, 68, 68)';
    status.textContent = 'Not saved: ' + e.message;
  }
}

function loadSettingsView() {
  const upstreamInput = document.getElementById('settings-upstream');
  if (upstreamInput) upstreamInput.value = UPSTREAM_URL;

  // Load saved settings from localStorage
  const refreshSelect = document.getElementById('settings-refresh');
  const themeSelect = document.getElementById('settings-theme');
  const heatmapToggle = document.getElementById('settings-heatmap');
  
  if (refreshSelect) {
    const saved = localStorage.getItem('dashboardRefreshInterval');
    if (saved) refreshSelect.value = saved;
  }
  if (themeSelect) {
    const saved = localStorage.getItem('theme');
    if (saved) themeSelect.value = saved;
  }
  if (heatmapToggle) {
    const saved = localStorage.getItem('showHeatmap');
    if (saved !== null) heatmapToggle.checked = saved === 'true';
  }
  
  // Load system info
  loadSystemInfo();
}

function saveSettings() {
  const refreshSelect = document.getElementById('settings-refresh');
  const themeSelect = document.getElementById('settings-theme');
  const heatmapToggle = document.getElementById('settings-heatmap');
  
  if (refreshSelect) {
    localStorage.setItem('dashboardRefreshInterval', refreshSelect.value);
    scheduleRefresh();
  }
  if (themeSelect) {
    localStorage.setItem('theme', themeSelect.value);
    // Apply theme immediately
    document.documentElement.setAttribute('data-theme', themeSelect.value);
  }
  if (heatmapToggle) {
    localStorage.setItem('showHeatmap', heatmapToggle.checked);
  }
}

async function loadSystemInfo() {
  const infoEl = document.getElementById('settings-system-info');
  if (!infoEl) return;
  
  try {
    const [memResp, dataResp] = await Promise.all([
      fetch('/api/system-memory'),
      fetch('/api/data')
    ]);
    const mem = await memResp.json();
    const data = await dataResp.json();
    
    let html = '<div style="display:grid;grid-template-columns:1fr 1fr;gap:0 32px">';
    
    // Left column — system
    html += '<div>';
    html += '<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.08em;color:rgb(var(--neutral-500));margin-bottom:8px">System</div>';
    html += statRow('Platform', escapeHtml(mem.platform || '—'));
    html += statRow('Total Memory', (mem.total_gb || 0).toFixed(1) + ' GB');
    html += statRow('Used Memory', (mem.used_gb || 0).toFixed(1) + ' GB');
    html += statRow('Free Memory', (mem.free_gb || 0).toFixed(1) + ' GB');
    html += '</div>';
    
    // Right column — inference server
    html += '<div>';
    html += '<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.08em;color:rgb(var(--neutral-500));margin-bottom:8px">Inference Server</div>';
    html += statRow('Provider', escapeHtml(PROVIDER_NAME || '—'));
    html += statRow('Upstream', escapeHtml(UPSTREAM_URL || '—'));
    html += statRow('Model', escapeHtml(data.model || '—'));
    html += statRow('Uptime', formatUptime(data.uptime_s || 0));
    html += statRow('Ready', data.ready ? '✅ Yes' : '❌ No');
    html += '</div>';
    
    html += '</div>';
    
    infoEl.innerHTML = html;
    
  } catch (e) {
    infoEl.innerHTML = `<p style="color:rgb(239,68,68);text-align:center;padding:20px 0">Failed to load: ${escapeHtml(e.message)}</p>`;
  }
}

function formatUptime(seconds) {
  if (!seconds) return '—';
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${mins}m`;
  return `${mins}m`;
}

// Update nav status dot and uptime
function updateNavStatus(data) {
  const navDot = document.getElementById('nav-status-dot');
  const navUptime = document.getElementById('nav-uptime');
  
  if (navDot) {
    navDot.className = 'dot ' + (data.ready ? 'ok' : 'err');
  }
  
  if (navUptime && data.uptime_s) {
    const hours = Math.floor(data.uptime_s / 3600);
    const mins = Math.floor((data.uptime_s % 3600) / 60);
    navUptime.textContent = hours > 0 ? `${hours}h ${mins}m` : `${mins}m`;
  }
}

// Server control functions
async function restartServer() {
  if (!confirm('Restart the inference server? This will temporarily interrupt all active requests.')) {
    return;
  }
  
  const btn = document.getElementById('restart-btn');
  const originalText = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="animation: spin 1s linear infinite"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg> Restarting…';
  
  try {
    const resp = await cockpitPost('/api/server/restart');
    const data = await resp.json();
    
    if (data.success) {
      btn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> Restarted';
      btn.style.background = 'rgb(34, 197, 94)';
      btn.style.color = 'white';
      btn.style.borderColor = 'rgb(34, 197, 94)';
      
      // Refresh after 3 seconds
      setTimeout(() => location.reload(), 3000);
    } else {
      throw new Error(data.message || 'Restart failed');
    }
  } catch (e) {
    btn.innerHTML = originalText;
    btn.disabled = false;
    alert('Failed to restart server: ' + e.message);
  }
}

async function unloadModels() {
  if (!confirm('Unload all models from memory? The server will need to reload them on the next request.')) {
    return;
  }
  
  const btn = document.getElementById('unload-btn');
  const originalText = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="animation: spin 1s linear infinite"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/></svg> Unloading…';
  
  try {
    const resp = await cockpitPost('/api/server/unload');
    const data = await resp.json();
    
    if (data.success) {
      btn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> Unloaded';
      btn.style.background = 'rgb(34, 197, 94)';
      btn.style.color = 'white';
      btn.style.borderColor = 'rgb(34, 197, 94)';
      
      // Refresh after 2 seconds
      setTimeout(() => location.reload(), 2000);
    } else {
      throw new Error(data.message || 'Unload failed');
    }
  } catch (e) {
    btn.innerHTML = originalText;
    btn.disabled = false;
    alert('Failed to unload models: ' + e.message);
  }
}

// Update server status bar
function updateServerStatus(data) {
  const dot = document.getElementById('server-status-dot');
  const text = document.getElementById('server-status-text');
  
  if (!dot || !text) return;
  
  if (data.ready) {
    dot.style.background = 'rgb(34, 197, 94)';
    text.textContent = 'Splash Running';
    text.style.color = 'rgb(34, 197, 94)';
  } else {
    dot.style.background = 'rgb(239, 68, 68)';
    text.textContent = 'Splash Offline';
    text.style.color = 'rgb(239, 68, 68)';
  }
}

// Initialize navigation on load
document.addEventListener('DOMContentLoaded', initNavigation);

// Theme toggle
function initThemeToggle() {
  const toggle = document.getElementById('theme-toggle');
  if (!toggle) return;
  
  // Load saved theme or default to dark
  const savedTheme = localStorage.getItem('theme') || 'dark';
  document.documentElement.setAttribute('data-theme', savedTheme);
  
  toggle.addEventListener('click', () => {
    const current = document.documentElement.getAttribute('data-theme');
    const next = current === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('theme', next);
  });
}

document.addEventListener('DOMContentLoaded', initThemeToggle);

// UI Layout theme selector
function initUIThemeSelector() {
  const selector = document.getElementById('ui-theme-select');
  if (!selector) return;
  
  // Preserve explicit layout preferences; new browsers start in Graphite.
  const savedUITheme = localStorage.getItem('uiTheme') || 'graphite';
  selector.value = savedUITheme;
  applyUITheme(savedUITheme);
  
  selector.addEventListener('change', () => {
    const selectedTheme = selector.value;
    localStorage.setItem('uiTheme', selectedTheme);
    applyUITheme(selectedTheme);
  });
}

function applyUITheme(theme) {
  // Remove all existing theme classes
  document.body.classList.remove('ui-omlx-mod', 'ui-dense', 'ui-graphite');
  
  // Add the selected theme class
  document.body.classList.add('ui-' + theme);
  graphite.layout();
}

document.addEventListener('DOMContentLoaded', initUIThemeSelector);

// Scheduler details toggle
function toggleScheduler() {
  const details = document.getElementById('scheduler-details');
  const chevron = document.getElementById('scheduler-chevron');
  if (!details || !chevron) return;
  
  const isVisible = details.style.display !== 'none';
  details.style.display = isVisible ? 'none' : 'block';
  chevron.style.transform = isVisible ? 'rotate(0deg)' : 'rotate(180deg)';
}

function updateScopeButtons() {
  const sessionBtn = document.getElementById('scope-session');
  const alltimeBtn = document.getElementById('scope-alltime');
  const clearBtn = document.getElementById('clear-btn');
  if (window.usageScope === 'session') {
    sessionBtn.style.background = 'rgb(59, 130, 246)';  // blue-500
    sessionBtn.style.color = 'white';
    alltimeBtn.style.background = 'rgb(var(--neutral-50))';
    alltimeBtn.style.color = 'rgb(var(--neutral-700))';
    // Clear only resets the session counter, so show it only in Session scope.
    // In All Time scope there's nothing to clear (All Time is the permanent
    // history), so hide the button to avoid a no-op that looks broken.
    if (clearBtn) clearBtn.style.display = 'flex';
  } else {
    alltimeBtn.style.background = 'rgb(59, 130, 246)';  // blue-500
    alltimeBtn.style.color = 'white';
    sessionBtn.style.background = 'rgb(var(--neutral-50))';
    sessionBtn.style.color = 'rgb(var(--neutral-700))';
    if (clearBtn) clearBtn.style.display = 'none';
  }
}

function populateModelSelector(models) {
  const selector = document.getElementById('model-selector');
  if (!selector) return;
  
  // Save current selection
  const currentValue = selector.value;
  
  // Clear existing options except "All Models"
  selector.innerHTML = '<option value="">All Models</option>';
  
  // Add model options
  models.forEach(m => {
    const option = document.createElement('option');
    option.value = m.id;
    option.textContent = m.id;
    selector.appendChild(option);
  });
  
  // Restore selection if still valid
  if (currentValue && models.some(m => m.id === currentValue)) {
    selector.value = currentValue;
  }
  window.selectedModel = selector.value;
}

async function clearStats() {
  try {
    await cockpitPost('/api/clear-stats');
    tick(); // Refresh after clearing
  } catch(e) {
    console.error('Failed to clear stats:', e);
  }
}

// Copy text to clipboard with visual feedback. Handles secure-context issues:
// navigator.clipboard needs HTTPS/localhost; if unavailable or denied, fall back
// to execCommand, and if THAT fails, show the text in a prompt so the user can
// copy manually rather than silently failing.
function copyText(text, btn) {
  const feedback = (ok) => {
    if (!btn) return;
    const orig = btn.innerHTML;
    btn.innerHTML = ok ? '✓' : '✗';
    btn.style.color = ok ? 'rgb(var(--green-500))' : 'rgb(var(--red-500))';
    setTimeout(() => { btn.innerHTML = orig; btn.style.color = ''; }, 1200);
  };
  const fallback = () => {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch(e) { ok = false; }
    document.body.removeChild(ta);
    if (ok) { feedback(true); return; }
    // Last resort: show a prompt so the user can copy manually
    feedback(false);
    window.prompt('Copy failed — select and copy manually:', text);
  };
  if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(() => feedback(true)).catch(fallback);
  } else {
    fallback();
  }
}

async function tick(snapshot) {
  let respReceived = false;
  try {
    updateScopeButtons();
    const d = snapshot || await (await fetch('/api/data')).json();
    if (d.upstream && d.upstream !== UPSTREAM_URL) return location.reload();
    graphite.render(d.error ? null : d);
    respReceived = true;
    if (d.error) {
      document.getElementById('server-status-text').textContent = d.error;
      document.getElementById('server-status-dot').style.background = 'rgb(239, 68, 68)';
      return;
    }
    
    // Update nav bar status
    updateNavStatus(d);
    
    // Update server control bar status
    updateServerStatus(d);
    
    // Update server meta fields
    const uptime = d.uptime_s > 3600 ? (d.uptime_s/3600).toFixed(1)+'h' :
                   d.uptime_s > 60 ? (d.uptime_s/60).toFixed(0)+'m' :
                   d.uptime_s.toFixed(0)+'s';
    document.getElementById('meta-pid').textContent = `PID ${d.pid}`;
    document.getElementById('meta-model').textContent = d.model;
    document.getElementById('meta-uptime').textContent = `up ${uptime}`;
    document.getElementById('meta-requests').textContent = `${d.requests_active}/${d.requests_capacity} active`;
    
    // Loaded models and historical usage are independent inventories.
    populateModelSelector(d.usage_models || []);
    
    // Stat tiles - matching oMLX serving stats: Requests, Total Prefill Tokens, Cached Tokens, Cache Efficiency
    // Memory gauge: measure against full system RAM (fetched dynamically), but still show the governor limit
    const SYSTEM_RAM_GB = window.systemRamGb || 96;  // Fallback to 96 if not yet loaded
    const memPct = (d.mem_current_gb / SYSTEM_RAM_GB) * 100;
    const tm = d.token_metrics || {};
    
    // Get session or all-time stats based on toggle.
    // Use ?? (not ||) so a legitimate 0 delta is preserved; NEVER fall back to
    // d.requests_completed / tm.* because those are Splash's CUMULATIVE
    // since-server-start counters — mixing them in made the tiles "jump" between
    // the small session number and the large cumulative number (looked like a reset).
    const scope = window.usageScope==='alltime'?'alltime':'session';
    const usageStats = d.usage_models?.find(group=>group.id===window.selectedModel)?.periods[scope] || d.usage_periods[scope] || {};
    const requests = usageStats.requests ?? 0;
    const promptTokens = usageStats.prompt_tokens ?? 0;
    const cachedTokens = usageStats.cached_tokens ?? 0;
    const cacheEff = d.cache_hit_rate || 0;
    
    // Cache Efficiency is the server's true cache hit ratio (prefix hits / total
    // cache-reuse opportunities), read live from Splash. It is a server-health
    // metric, NOT session-scoped — so it does not reset with the Clear button.
    // The tooltip makes that explicit so it isn't mistaken for a session number.
    const tiles = [
      { label: 'Requests', value: fmt(requests, 0), unit: '' },
      { label: 'Total Prefill Tokens', value: fmt(promptTokens, 0), unit: '' },
      { label: 'Cached Tokens', value: fmt(cachedTokens, 0), unit: '' },
      { label: 'Server cache hit rate', value: cacheEff.toFixed(1), unit: '%',
        title: 'Server-wide cache hit rate (prefix hits / total cache reuse). Live from Splash — not session-scoped, so it does not reset with Clear.' },
    ];
    document.getElementById('stat-grid').innerHTML = tiles.map(t =>
      `<div class="stat-tile"${t.title ? ` title="${t.title}"` : ''}>
        <div class="label">${t.label}</div>
        <div class="value">${t.value}<span class="unit">${t.unit}</span></div>
      </div>`
    ).join('');
    
    // Speed stats - using rolling averages (oMLX-style)
    const avgPrefillTps = d.avg_prefill_tps || 0;
    const avgGenTps = d.avg_gen_tps || 0;
    document.getElementById('prefill-tps').textContent = avgPrefillTps > 0 ? avgPrefillTps.toFixed(1) + ' tok/s' : '—';
    document.getElementById('gen-tps').textContent = avgGenTps > 0 ? avgGenTps.toFixed(1) + ' tok/s' : '—';
    
    // Memory Pressure Gauge (integrated into Active Models section)
    const memCls = memPct < 60 ? 'ok' : memPct < 80 ? 'warn' : 'bad';
    
    // Populate memory breakdown sidebar (always visible, no toggle needed)
    const accounts = d.memory_accounts || [];
    
    // Friendly names for memory accounts
    const accountLabels = {
      'fixed': 'Model Weights',
      'kv': 'KV Cache',
      'states': 'Prefix Cache (PLE)',
      'state_staging': 'State Staging Buffer',
      'hot_kv': 'Hot KV Buffer',
      'kv_staging': 'KV Staging Buffer',
      'vision_arena': 'Vision Arena',
      'embeddings': 'Embeddings'
    };
    
    let sidebarHtml = '';
    if (accounts.length > 0) {
      // Filter out zero-capacity accounts and sort by current usage
      const relevantAccounts = accounts.filter(a => a.cap_bytes > 0).sort((a, b) => b.current_bytes - a.current_bytes);
      
      sidebarHtml += '<div style="display:flex;flex-direction:column;gap:8px;font-size:12px">';
      relevantAccounts.forEach(acc => {
        const current = acc.current_bytes / (1024**3);
        const cap = acc.cap_bytes / (1024**3);
        const label = accountLabels[acc.name] || acc.name;
        // Show as percentage of total Splash memory, with capacity note
        const totalMem = d.mem_current_gb || 1;
        const pctOfTotal = (current / totalMem * 100);
        
        sidebarHtml += `
          <div style="padding:6px 0;border-bottom:1px solid rgb(var(--neutral-200))">
            <div style="display:flex;justify-content:space-between;margin-bottom:2px">
              <span style="color:rgb(var(--neutral-600));font-weight:500">${label}</span>
              <span style="font-weight:600">${current.toFixed(2)} GB</span>
            </div>
            <div style="font-size:11px;color:rgb(var(--neutral-500))">
              ${pctOfTotal.toFixed(0)}% of total${cap !== current ? ` · cap: ${cap.toFixed(2)} GB` : ''}
            </div>
          </div>
        `;
      });
      sidebarHtml += '</div>';
    } else {
      sidebarHtml = '<div style="font-size:12px;color:rgb(var(--neutral-400))">No breakdown available</div>';
    }
    
    document.getElementById('memory-breakdown-content').innerHTML = sidebarHtml;
    
    document.getElementById('memory-pressure-gauge').innerHTML = `
      <div style="margin-bottom:12px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <span style="font-size:13px;font-weight:600;color:rgb(var(--neutral-700))">Splash Memory</span>
          <span style="font-size:13px;font-weight:600">${d.mem_current_gb.toFixed(2)} / ${d.gov_limit_gb.toFixed(1)} GB <span style="color:rgb(var(--neutral-500));font-weight:400">(of ${SYSTEM_RAM_GB} GB)</span></span>
        </div>
        <div class="gauge-track" style="margin-bottom:8px;position:relative">
          <div class="gauge-fill ${memCls}" style="width:${Math.min(100, memPct)}%"></div>
          <div class="gauge-fill-right" style="width:${window.systemNonSplashPct ? Math.min(100, window.systemNonSplashPct) : 0}%"></div>
          <div class="gauge-limit-marker" style="left:${(d.gov_limit_gb / SYSTEM_RAM_GB * 100)}%"></div>
          <div class="gauge-limit-label" style="left:${(d.gov_limit_gb / SYSTEM_RAM_GB * 100)}%">${d.gov_limit_gb.toFixed(0)}G limit</div>
        </div>
        <div style="display:flex;justify-content:space-between;font-size:11px;color:rgb(var(--neutral-500));margin-bottom:12px">
          <span>Splash: ${d.mem_current_gb.toFixed(1)} GB</span>
          <span>System (non-Splash): ${window.systemNonSplashGb ? window.systemNonSplashGb.toFixed(1) + ' GB' : '—'}</span>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:12px">
          <div><span style="color:rgb(var(--neutral-500))">Peak:</span> <span style="font-weight:600">${gb(d.mem_peak_gb)}</span></div>
          <div><span style="color:rgb(var(--neutral-500))">Charged:</span> <span style="font-weight:600">${gb(d.gov_charged_gb)}</span></div>
          <div><span style="color:rgb(var(--neutral-500))">Headroom:</span> <span class="${d.gov_headroom_gb > 10 ? 'ok' : 'warn'}" style="font-weight:600">${gb(d.gov_headroom_gb)}</span></div>
          <div><span style="color:rgb(var(--neutral-500))">KV Capacity:</span> <span style="font-weight:600">${gb(d.kv_capacity_gb)}</span></div>
        </div>
      </div>
    `;
    
    // Fetch system memory info asynchronously
    fetch('/api/system-memory')
      .then(r => r.json())
      .then(sysMem => {
        // Store total RAM for gauge calculations
        if (sysMem.total_gb) {
          window.systemRamGb = sysMem.total_gb;
          // Calculate non-Splash system memory (total used - Splash memory)
          window.systemNonSplashGb = Math.max(0, sysMem.used_gb - d.mem_current_gb);
          // Calculate percentage for the right-side fill
          window.systemNonSplashPct = (window.systemNonSplashGb / sysMem.total_gb) * 100;
        }
        const el = document.getElementById('system-memory-info');
        const headerEl = document.getElementById('system-memory-header');
        if (el && sysMem.total_gb) {
          // Update header with actual total
          if (headerEl) {
            headerEl.textContent = `System Memory (${sysMem.total_gb.toFixed(0)} GB total)`;
          }
          const usedPct = (sysMem.used_gb / sysMem.total_gb * 100);
          const usedCls = usedPct < 70 ? 'ok' : usedPct < 85 ? 'warn' : 'bad';
          const sysMemHtml = `
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
              <div>Used: <span class="${usedCls}" style="font-weight:600">${sysMem.used_gb.toFixed(1)} GB (${usedPct.toFixed(0)}%)</span></div>
              <div>Free: <span style="font-weight:600">${sysMem.free_gb.toFixed(1)} GB</span></div>
            </div>
            ${sysMem.platform === 'darwin' ? `
            <div style="margin-top:6px;font-size:11px;color:rgb(var(--neutral-400))">
              Note: Splash uses Metal unified memory (not visible in process RSS)
            </div>
            ` : ''}
          `;
          // Cache HTML to prevent jitter
          if (el.dataset.lastHtml !== sysMemHtml) {
            el.innerHTML = sysMemHtml;
            el.dataset.lastHtml = sysMemHtml;
          }
        } else if (el) {
          el.textContent = 'System memory info unavailable';
        }
      })
      .catch(() => {
        const el = document.getElementById('system-memory-info');
        if (el) el.textContent = 'System memory info unavailable';
      });
    
    // Active Models card - matching oMLX layout with lane display
    const models = d.models || [];
    const activeRequests = d.active_requests || [];
    // Use lane tracker's active lanes for status (Splash's active_request_count is unreliable)
    const activeLanes = d.active_lanes || [];
    // Count only lanes actually doing work — completed lanes linger briefly
    // (short "Done" flash) and were inflating the "N/8" indicator past max.
    const liveLanes = activeLanes.filter(l => l.status !== 'completed');
    const activeCount = liveLanes.length;
    const maxLanes = d.max_concurrent_requests || 8;
    const maxContext = d.max_context || 0;
    const kvCapacityTokens = d.kv_capacity_tokens || 0;
    
    // Current lanes = number of active requests (not historical batch widths)
    const currentLanes = activeCount;
    
    const modelsHtml = models.length > 0 ? models.map(m => {
      // Use activeCount from Splash for status (not tracker's parsed requests)
      const prefilling = 0;  // Splash doesn't expose per-request phase details
      const generating = activeCount;
      
      // Determine status indicator (matching oMLX)
      let statusIndicator = '';
      let statusText = '';
      if (generating > 0) {
        statusIndicator = '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:#22c55e"></span>';
        statusText = generating + ' req';
      } else {
        statusIndicator = '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:#d4d4d8"></span>';
        statusText = 'Idle';
      }
      
      let html = `
        <div style="padding:12px 0;border-bottom:1px solid rgb(var(--neutral-100))">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
            <div style="display:flex;align-items:center;gap:8px">
              ${statusIndicator}
              <span style="font-size:14px;font-weight:600;color:rgb(var(--neutral-900))">${escapeHtml(m.id)}</span>
            </div>
            <span style="font-size:12px;color:rgb(var(--neutral-500))">${statusText}</span>
          </div>
          <div style="font-size:12px;color:rgb(var(--neutral-500));margin-bottom:8px">
            Context: ${fmt(m.context_length || m.max_model_len || 0, 0)} tokens
            ${m.vision ? ' · Vision' : ''}
            ${maxContext > 0 ? ` · Max: ${fmt(maxContext, 0)}` : ''}
            ${kvCapacityTokens > 0 ? ` · KV: ${fmt(kvCapacityTokens, 0)} tok` : ''}
          </div>
          
          <!-- Lane usage display -->
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
            <span style="font-size:11px;color:rgb(var(--neutral-500))">Lanes:</span>
            <div style="display:flex;gap:3px">
      `;
      
      // Show lane indicators (filled = active, empty = available)
      for (let i = 1; i <= maxLanes; i++) {
        const isActive = (d.active_lanes || []).some(l=>l.slot===i && l.status!=='completed');
        const color = isActive ? 'rgb(var(--green-500))' : 'rgb(var(--neutral-200))';
        html += `<div style="width:12px;height:12px;border-radius:3px;background:${color}" title="Lane ${i}${isActive ? ' (active)' : ''}"></div>`;
      }
      
      html += `
            </div>
            <span style="font-size:11px;color:rgb(var(--neutral-500))">${currentLanes}/${maxLanes}</span>
          </div>
      `;
      
      for (const req of activeRequests) {
        const stage = req.status === 'prefilling' ? 'Prefill' : 'Generating';
        html += `<div style="display:flex;flex-wrap:wrap;gap:8px;font-size:12px;margin:8px 0">
          <b>#${escapeHtml(req.id)}</b><span>${stage}</span><span>${fmt(req.input_tokens,0)} input</span>
          <span>${fmt(req.cached_tokens,0)} cached</span><span>${req.elapsed_s.toFixed(1)}s</span>
        </div>`;
      }
      
      // Show active lanes attached to this model (from lane tracker)
      const activeLanes = d.active_lanes || [];
      // Live = actually working. Completed lanes are kept briefly for the
      // "Done" flash but must not drive the throughput readout or per-lane math.
      const liveLanes = activeLanes.filter(l => l.status !== 'completed');
      const batchTotal = d.batch_total_tps || 0;
      const batchWidth = d.batch_width || 0;
      
      // Always show the lanes area (even when empty)
      html += `<div style="margin-top:12px;margin-left:16px;padding-top:12px;border-top:1px solid rgb(var(--neutral-100))">`;
      html += `<div class="lane-layout" style="display:flex;justify-content:space-between;align-items:flex-start;gap:16px">`;
      
      // Left side: lane boxes
      html += `<div style="flex:1">`;
      html += `<div style="font-size:11px;font-weight:600;color:rgb(var(--neutral-600));margin-bottom:8px;min-height:14px">Active Lanes</div>`;
      
      // Fixed-height container to prevent reflow
      html += `<div style="min-height:80px;display:flex;gap:8px;flex-wrap:wrap;align-content:flex-start">`;
      
      if (activeLanes.length > 0) {
        activeLanes.forEach(lane => {
          const isCompleted = lane.status === 'completed';
          const statusColor = isCompleted ? '#6b7280' : (lane.status === 'decoding' ? '#22c55e' : '#3b82f6');
          const statusText = isCompleted ? 'Done' : (lane.status === 'decoding' ? 'Decoding' : 'Prefill');
          // Completed lanes show "Req N" — their slot may already be reused by
          // a new request, so "Lane N" would briefly show a duplicate number.
          const laneLabel = (!isCompleted && lane.slot) ? `Lane ${lane.slot}` : `Req ${lane.id}`;
          
          html += `
            <div style="
              background: ${isCompleted ? 'rgb(var(--neutral-50))' : 'rgb(var(--neutral-100))'};
              border: 1px solid ${isCompleted ? 'rgb(var(--neutral-200))' : statusColor};
              border-radius: 6px;
              padding: 8px 12px;
              font-size: 11px;
              min-width: 100px;
              height: 64px;
              box-sizing: border-box;
              display: flex;
              flex-direction: column;
              justify-content: center;
            ">
              <div style="display:flex;align-items:center;gap:6px;margin-bottom:3px;min-height:14px">
                <span style="width:6px;height:6px;border-radius:50%;background:${statusColor};flex-shrink:0"></span>
                <span style="font-weight:600;color:rgb(var(--neutral-700))">${laneLabel}</span>
              </div>
              <div style="color:rgb(var(--neutral-600));font-size:10px;min-height:13px;line-height:1.2">
                ${statusText} · ${lane.elapsed_s.toFixed(1)}s
              </div>
              <div style="color:rgb(var(--neutral-500));font-size:10px;margin-top:2px;min-height:13px;line-height:1.2">
                req ${lane.id}
              </div>
            </div>
          `;
        });
      } else {
        // Empty state - maintains same height
        html += `<div style="color:rgb(var(--neutral-400));font-size:11px;display:flex;align-items:center;height:64px">No active lanes</div>`;
      }
      
      html += `</div>`; // Close lane boxes container
      html += `</div>`; // Close left side
      
      // Right side: speed summary (always visible, static layout)
      html += `<div style="text-align:right;min-width:140px;padding-top:20px">`;
      html += `<div style="font-size:10px;color:rgb(var(--neutral-500));text-transform:uppercase;letter-spacing:0.5px;margin-bottom:4px">Throughput</div>`;
      
      // Fixed layout: always show the same structure, just update numbers
      // When no live lanes, show dash instead of last known total
      const hasActiveLanes = liveLanes.length > 0;
      const displayTotal = hasActiveLanes && batchTotal > 0 ? batchTotal.toFixed(0) : '—';
      
      html += `<div style="font-size:18px;font-weight:700;color:rgb(var(--neutral-700));min-height:22px">${displayTotal}</div>`;
      html += `<div style="font-size:11px;color:rgb(var(--neutral-500));min-height:14px">tok/s</div>`;
      
      // Per-lane line (only visible when multiple lanes)
      if (hasActiveLanes && batchTotal > 0 && liveLanes.length > 1) {
        // Divide by lanes ACTUALLY decoding (batch_width = scheduler.decoding) —
        // some live lanes may still be prefilling and generating no tokens.
        // Dividing by all live lanes understated per-lane speed during wave
        // transitions (stale residual rate ÷ a prefilling wave = tiny numbers).
        const decodeCount = (d.batch_width > 0) ? d.batch_width : liveLanes.length;
        const perLane = batchTotal / decodeCount;
        html += `<div style="font-size:12px;color:rgb(var(--neutral-600));margin-top:4px;min-height:16px">~${perLane.toFixed(0)} tok/s per lane</div>`;
      } else if (hasActiveLanes && batchTotal > 0 && liveLanes.length === 1) {
        html += `<div style="font-size:12px;color:rgb(var(--neutral-400));margin-top:4px;min-height:16px">single lane</div>`;
      } else {
        html += `<div style="font-size:12px;color:rgb(var(--neutral-400));margin-top:4px;min-height:16px">—</div>`;
      }
      
      html += `</div>`;
      
      html += `</div>`; // Close flex container
      html += `</div>`; // Close main container
      
      html += `</div>`;
      return html;
    }).join('') : '<div class="muted">No models loaded</div>';
    
    // Cache the HTML and only update if it changed (prevents jitter from DOM replacement)
    const activeModelsCard = document.getElementById('active-models-card');
    if (activeModelsCard.dataset.lastHtml !== modelsHtml) {
      activeModelsCard.innerHTML = modelsHtml;
      activeModelsCard.dataset.lastHtml = modelsHtml;
    }
    
    // Cache card
    const cr = d.cache_reuses || {};
    const totalCr = Object.values(cr).reduce((a,b) => a+b, 0);
    const prefixPct = totalCr > 0 ? (cr.prefix_end || 0) / totalCr * 100 : 0;
    document.getElementById('cache-card').innerHTML = `
      <div style="margin-bottom:16px">
        <div style="display:flex;justify-content:space-between;margin-bottom:8px">
          <span style="font-size:13px;color:rgb(var(--neutral-500))">Cache Hit Rate</span>
          <span style="font-size:13px;font-weight:600">${d.cache_hit_rate.toFixed(1)}%</span>
        </div>
        <div class="gauge-track">
          <div class="gauge-fill ok" style="width:${prefixPct}%"></div>
        </div>
      </div>
      <div class="row"><span class="k">Prefix Hits</span><span class="v ok">${fmt(cr.prefix_end || 0, 0)}</span></div>
      <div class="row"><span class="k">No Match</span><span class="v">${fmt(cr.nothing_matched || 0, 0)}</span></div>
      <div class="row"><span class="k">KV w/o State</span><span class="v">${fmt(cr.kv_without_state || 0, 0)}</span></div>
      <div class="row"><span class="k">Disk Read Failed</span><span class="v ${(cr.disk_read_failed || 0) > 0 ? 'bad' : 'ok'}">${fmt(cr.disk_read_failed || 0, 0)}</span></div>
    `;
    
    // Scheduler card
    const bd = d.batch_dist || {};
    const batchHtml = Object.entries(bd).sort((a,b) => parseInt(a[0]) - parseInt(b[0])).map(([k, v]) =>
      `<div class="batch-item"><div class="num">${fmt(v, 0)}</div><div class="lbl">Batch ${k}</div></div>`
    ).join('');
    document.getElementById('scheduler-card').innerHTML = `
      <div class="row"><span class="k">Queued</span><span class="v ${d.sched_queued > 0 ? 'warn' : 'ok'}">${d.sched_queued}</span></div>
      <div class="row"><span class="k">Prefilling</span><span class="v">${d.sched_prefilling}</span></div>
      <div class="row"><span class="k">Decoding</span><span class="v">${d.sched_decoding}</span></div>
      <div style="margin-top:16px">
        <div style="font-size:12px;color:rgb(var(--neutral-500));margin-bottom:8px">Batch Distribution</div>
        <div class="batch-grid">${batchHtml || '<span class="muted">No data</span>'}</div>
      </div>
    `;
    
    // Requests card
    document.getElementById('requests-card').innerHTML = `
      <div class="row"><span class="k">Submitted</span><span class="v">${fmt(d.requests_submitted, 0)}</span></div>
      <div class="row"><span class="k">Completed</span><span class="v ok">${fmt(d.requests_completed, 0)}</span></div>
      <div class="row"><span class="k">Failed</span><span class="v ${d.requests_failed > 0 ? 'bad' : 'ok'}">${fmt(d.requests_failed, 0)}</span></div>
      <div class="row"><span class="k">Cancelled</span><span class="v">${fmt(d.requests_cancelled, 0)}</span></div>
      <div class="row"><span class="k">Timed Out</span><span class="v">${fmt(d.requests_timed_out, 0)}</span></div>
    `;
    
    // Health card
    document.getElementById('health-card').innerHTML = `
      <div class="row"><span class="k">Ready</span><span class="v ${d.ready ? 'ok' : 'bad'}">${d.ready ? 'Yes' : 'No'}</span></div>
      <div class="row"><span class="k">Memory Pressure</span><span class="v ${d.memory_pressure === 'normal' ? 'ok' : 'warn'}">${d.memory_pressure}</span></div>
      <div class="row"><span class="k">Thermal State</span><span class="v ${d.thermal_state === 'nominal' ? 'ok' : 'warn'}">${d.thermal_state}</span></div>
      <div class="row"><span class="k">Max Tick</span><span class="v">${d.max_tick_ms.toFixed(1)} ms</span></div>
      <div class="row"><span class="k">Tick p99</span><span class="v">${d.tick_p99_ms.toFixed(2)} ms</span></div>
    `;
    
    // API Endpoints card
    const endpoints = [
      { path: '/v1/chat/completions', method: 'POST', desc: 'Chat completions (OpenAI-compatible)' },
      { path: '/v1/completions', method: 'POST', desc: 'Text completions' },
      { path: '/v1/models', method: 'GET', desc: 'List available models' },
      { path: '/status', method: 'GET', desc: 'Server status and metrics' },
      { path: '/metrics', method: 'GET', desc: 'Prometheus metrics' },
    ];
    const endpointsHtml = endpoints.map(e => `
      <div class="row">
        <span class="k"><code style="font-size:12px;background:rgb(var(--neutral-100));padding:2px 6px;border-radius:4px">${escapeHtml(e.method)} ${escapeHtml(e.path)}</code></span>
        <span class="v muted" style="font-size:12px;font-weight:400">${e.desc}</span>
      </div>
    `).join('');
    // API Endpoints card removed - not needed for current use case
    // document.getElementById('api-endpoints-card').innerHTML = endpointsHtml;
    
    // Engine Versions card
    const versions = [
      { name: d.engine_version ? 'Splash' : 'Splash schema', version: d.engine_version || d.schema_version || '—' },
      { name: 'Model', version: d.model || 'unknown', alignRight: true },
      { name: 'KV Format', version: d.kv_format || '—' },
      { name: 'Max Context', version: fmt(d.max_context, 0) + ' tokens' },
    ];
    const versionsHtml = versions.map(v => `
      <div class="row">
        <span class="k">${escapeHtml(v.name)}</span>
        <span class="v" ${v.alignRight ? 'style="text-align:right"' : ''}>${escapeHtml(v.version)}</span>
      </div>
    `).join('');
    document.getElementById('engine-versions-card').innerHTML = versionsHtml;
    
    // Usage History card (oMLX-style: period dropdown, stat tiles, model row, heatmap)
    const usagePeriods = d.usage_periods || {};
    const groups = d.usage_models || [];

    // Period options (default: Today, like oMLX). Matches oMLX: Today, Yesterday,
    // 7 Days, 30 Days, 90 Days, This Month (+ Session/All Time). Defined before
    // the header-dropdown sync below, which references it.
    const PERIOD_OPTIONS = [
      { id: 'today', label: 'Today' },
      { id: 'yesterday', label: 'Yesterday' },
      { id: '7d', label: '7 Days' },
      { id: '30d', label: '30 Days' },
      { id: '90d', label: '90 Days' },
      { id: 'month', label: 'This Month' },
      { id: 'session', label: 'Session' },
      { id: 'alltime', label: 'All Time' },
    ];

    // Keep the header period dropdown in sync with window.usagePeriod, and
    // populate the header model selector from the available models. Both live in
    // the static card header (not re-rendered here), so we update them in place.
    const periodSelectEl = document.getElementById('usage-period-select');
    if (periodSelectEl) {
      // Rebuild options only if needed, preserving the current selection.
      const desired = PERIOD_OPTIONS.map(p => p.id).join(',');
      const current = Array.from(periodSelectEl.options).map(o => o.value).join(',');
      if (desired !== current) {
        periodSelectEl.innerHTML = PERIOD_OPTIONS.map(p =>
          `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`).join('');
      }
      periodSelectEl.value = window.usagePeriod || 'today';
    }
    const usageModelEl = document.getElementById('usage-model-select');
    if (usageModelEl) {
      if (!groups.some(group=>group.id===window.usageModel)) window.usageModel='';
      if (JSON.stringify(groups.map(g=>g.id))!==usageModelEl.dataset.ids) {
        usageModelEl.replaceChildren(new Option('All Models',''),...groups.map(g=>new Option(g.id,g.id)));
        usageModelEl.dataset.ids=JSON.stringify(groups.map(g=>g.id));
      }
      usageModelEl.value=window.usageModel;
    }

    if (window.usagePeriod === undefined) window.usagePeriod = 'today';

    function renderUsageHistory() {
      const period = window.usagePeriod || 'today';
      const scoped = groups.find(group=>group.id===window.usageModel);
      const stats = (scoped?.periods || usagePeriods)[period] || {};
      const heatmap = scoped?.heatmap || d.usage_heatmap || [];
      const periodLabel = (PERIOD_OPTIONS.find(p => p.id === period) || {label: 'Today'}).label;

      // 5 stat tiles (oMLX order): Requests, Total Tokens, Prompt, Output, Cached
      const tiles = [
        { label: 'Requests', value: fmtCompact(stats.requests || 0) },
        { label: 'Total Tokens', value: fmtCompact(stats.total_tokens || 0) },
        { label: 'Prompt Tokens', value: fmtCompact(stats.prompt_tokens || 0) },
        { label: 'Output Tokens', value: fmtCompact(stats.output_tokens || 0) },
        { label: 'Cached Tokens', value: fmtCompact(stats.cached_tokens || 0) },
      ];
      const tilesHtml = `<div class="usage-tiles" style="display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:16px">` +
        tiles.map(t => `
          <div style="background:rgb(var(--neutral-50));border:1px solid rgb(var(--neutral-200));border-radius:12px;padding:12px 14px">
            <div style="font-size:11px;font-weight:600;color:rgb(var(--neutral-500));text-transform:uppercase;letter-spacing:0.04em;margin-bottom:4px">${t.label}</div>
            <div style="font-size:22px;font-weight:700;color:rgb(var(--neutral-900));font-variant-numeric:tabular-nums">${t.value}</div>
          </div>`).join('') + `</div>`;

      const modelRow = `<div style="overflow:auto;margin-bottom:18px"><table class="usage-table">
        <thead><tr><th>Model</th><th>Requests</th><th>Prompt</th><th>Output</th><th>Cached</th><th>Total</th></tr></thead>
        <tbody>${(scoped?[scoped]:groups).map(group=>{
          const record=group.periods[period];
          return `<tr><td>${escapeHtml(group.id)}</td>${['requests','prompt_tokens','output_tokens','cached_tokens','total_tokens'].map(k=>`<td>${fmtCompact(record[k])}</td>`).join('')}</tr>`;
        }).join('')}</tbody></table></div>`;

      // Heatmap: compute max across all hours for scaling, hour labels, day rows
      let heatmapHtml = '';
      if (heatmap.length > 0 && localStorage.getItem('showHeatmap') !== 'false') {
        let maxTokens = 0;
        heatmap.forEach(day => day.hours.forEach(h => { if (h.tokens > maxTokens) maxTokens = h.tokens; }));
        // Hour labels placed in their correct grid column (hour h -> column h+1),
        // left-aligned so each label marks the start of that hour's box. Empty
        // columns keep the 24-col grid so alignment matches the cells above.
        const labelHours = [0,3,6,9,12,15,18,21];
        const hourLabels = Array.from({length: 24}, (_, i) => {
          if (labelHours.includes(i)) {
            return `<div style="grid-column:${i+1};font-size:10px;color:rgb(var(--neutral-400));text-align:left">${String(i).padStart(2,'0')}</div>`;
          }
          return `<div style="grid-column:${i+1}"></div>`;
        }).join('');
        const dayRows = heatmap.map(day => {
          const cells = day.hours.map(h => {
            const intensity = maxTokens > 0 ? h.tokens / maxTokens : 0;
            const color = h.tokens > 0 ? `rgba(34, 197, 94, ${0.15 + intensity * 0.85})` : 'rgb(var(--neutral-100))';
            return `<div title="${day.day} ${String(h.hour).padStart(2,'0')}:00 — ${h.tokens.toLocaleString()} tokens" style="height:10px;background:${color};border-radius:2px;cursor:pointer"></div>`;
          }).join('');
          return `
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px">
              <div style="font-size:11px;color:rgb(var(--neutral-500));width:80px;flex-shrink:0;font-variant-numeric:tabular-nums">${day.day}</div>
              <div style="flex:1;display:grid;grid-template-columns:repeat(24,1fr);gap:2px">${cells}</div>
            </div>`;
        }).join('');

        // Bar overlay above the heatmap (oMLX style): vertical bars, one per hour
        // column, height proportional to token count. Aligned to the same 24-col
        // grid so each bar sits directly above its hour's box. Bars are anchored to
        // the bottom of a fixed-height track so they "grow up" from the boxes.
        const BAR_TRACK_PX = 56;
        const barCells = (heatmap[0] ? heatmap[0].hours : Array.from({length:24},(_,i)=>({hour:i,tokens:0}))).map(h => {
          const frac = maxTokens > 0 ? h.tokens / maxTokens : 0;
          const barH = Math.round(frac * BAR_TRACK_PX);
          const barColor = h.tokens > 0 ? 'rgb(var(--green-500))' : 'transparent';
          return `<div title="${String(h.hour).padStart(2,'0')}:00 — ${h.tokens.toLocaleString()} tokens"
                        style="display:flex;align-items:flex-end;height:${BAR_TRACK_PX}px" >
                        <div style="width:100%;height:${barH}px;background:${barColor};border-radius:2px 2px 0 0"></div>
                      </div>`;
        }).join('');
        const barRow = `
          <div style="display:flex;align-items:flex-end;gap:8px;margin-bottom:10px">
            <div style="width:80px;flex-shrink:0"></div>
            <div style="flex:1;display:grid;grid-template-columns:repeat(24,1fr);gap:2px;align-items:end">${barCells}</div>
          </div>`;

        heatmapHtml = `
          <div style="font-size:13px;font-weight:600;color:rgb(var(--neutral-900));margin-bottom:2px">Output tokens by hour · last 7 days</div>
          <div style="font-size:11px;color:rgb(var(--neutral-500));margin-bottom:10px">00–23 hours · more vivid green means more tokens</div>
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
            <span style="font-size:11px;color:rgb(var(--neutral-500))">Hourly trend</span>
            <span style="font-size:11px;color:rgb(var(--neutral-500));font-variant-numeric:tabular-nums">${maxTokens.toLocaleString()}</span>
          </div>
          ${barRow}
          ${dayRows}
          <div style="display:flex;gap:8px;margin-top:4px">
            <div style="width:80px;flex-shrink:0"></div>
            <div style="flex:1;display:grid;grid-template-columns:repeat(24,1fr);gap:2px">${hourLabels}</div>
          </div>`;
      }

      // The period + model dropdowns now live in the card header (static HTML),
      // so the body only renders the period label and the data sections.
      const html = `
        <div style="display:flex;justify-content:flex-start;align-items:center;margin-bottom:16px">
          <div style="font-size:11px;color:rgb(var(--neutral-500))">${periodLabel} · local aggregates</div>
        </div>
        ${tilesHtml}
        ${modelRow}
        ${heatmapHtml}
      `;

      document.getElementById('usage-history-card').innerHTML = html;
    }
    // Expose so the dropdown's inline onchange (global scope) can re-render.
    // Without this the handler throws ReferenceError since the function is
    // scoped inside tick().
    window.renderUsageHistory = renderUsageHistory;
    renderUsageHistory();
    
  } catch(e) {
    if (!respReceived) graphite.render(null);
    document.getElementById('server-status-text').textContent = 'Fetch error: ' + e.message;
    document.getElementById('server-status-dot').style.background = 'rgb(239, 68, 68)';
  }
}

__TRENDS_JS__
__MONITOR_JS__
__SERVERS_JS__
__GRAPHITE_JS__
__LAB_JS__
let refreshTimer, stream;
function scheduleRefresh() {
  clearInterval(refreshTimer);
  stream?.close();
  const delay = Number(localStorage.getItem('dashboardRefreshInterval')) || 2000;
  if (delay === 2000 && window.EventSource) {
    stream = new EventSource('/api/events');
    stream.onmessage = event => tick(JSON.parse(event.data));
    stream.onerror = () => {
      stream.close();
      tick();
      refreshTimer = setInterval(tick, 2000);
    };
  } else {
    tick();
    refreshTimer = setInterval(tick, [5000,10000,30000,60000].includes(delay) ? delay : 2000);
  }
}
scheduleRefresh();
</script>
</body>
</html>"""

# Ship the views inline without requiring a build step or a public static route.
for filename in ('graphite.html', 'graphite.css', 'graphite.js', 'trends.css', 'trends.js', 'lab.js', 'lab.css', 'monitor.js', 'servers.js'):
    asset = Path(__file__).with_name('static') / filename
    tag = filename.replace('.', '_').upper()
    PAGE = PAGE.replace(f'__{tag}__', asset.read_text(encoding='utf-8'))

PAGE = PAGE.replace('__COCKPIT_VERSION__', __version__)

ALLOWED_HOSTS = {f'127.0.0.1:{PORT}', f'localhost:{PORT}', f'[::1]:{PORT}'}
ALLOWED_ORIGINS = {f'http://{h}' for h in ALLOWED_HOSTS}
MAX_BODY_BYTES = 16 * 1024 * 1024  # chat requests can carry long contexts


class EndpointStorage:
    """Only the original local URL owns the legacy, unpartitioned files."""
    def __init__(self, root, upstream):
        from hashlib import sha256
        self.root = root
        namespace = None
        if upstream != cockpit_settings.DEFAULT_UPSTREAM:
            namespace = sha256(upstream.encode()).hexdigest()
            root = root / 'endpoints' / namespace
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        # Samples flush synchronously. Never register retired instances at exit:
        # a stale callback could overwrite newer history on switching back.
        self.usage = UsageHistory(namespace=namespace, flush_at_exit=False)
        self.agents = AgentMeter(Path.home() / '.hermes', upstream)
        self.archive = Archive(root / 'benchmarks.sqlite3')
        self.store = Store(str(root / 'telemetry.sqlite3'))


collector = storage = None
storage_lock = threading.RLock()
bench_lock = threading.Lock()
endpoint_epoch = os.urandom(16).hex()


class DashboardHandler(BaseHTTPRequestHandler):
    # StreamRequestHandler applies this before reading the request line. It limits
    # idle socket I/O, not the lifetime of an event stream or upstream operation.
    timeout = 15

    def _stream(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.connection.settimeout(10)
        source = collector
        seq = 0
        try:
            while not source.closed.is_set():
                new_seq, data = source.snapshot(seq, 10)
                payload = 'data: ' + json.dumps(data) if new_seq > seq else ': waiting'
                self.wfile.write((payload + '\n\n').encode())
                self.wfile.flush()
                seq = new_seq
        except (ConnectionError, OSError):
            pass  # client navigated away

    def _trends(self):
        params = query_params(urlsplit(self.path).query)
        try:
            seconds = int(params.get('seconds', ['900'])[0])
            if seconds not in (300, 900, 3600, 21600, 86400, 604800):
                raise ValueError
        except ValueError:
            return self._deny(400, 'Invalid time window')
        model = params.get('model', [None])[0]
        now = time.time()
        if 'at' in params:
            try:
                start = float(params['at'][0])
                if not now - 604860 <= start <= now:
                    raise ValueError
            except ValueError:
                return self._deny(400, 'Invalid sample timestamp')
            with storage_lock:
                rows = storage.store.range_requests(start, start + seconds / 180, model or None)
            return self._send_json(200, rows)
        try:
            with storage_lock:
                result = storage.store.query(seconds, now, model or None)
        except Exception:
            return self._deny(503, 'Telemetry storage unavailable')
        return self._send_json(200, result)

    def log_message(self, format, *args):
        pass  # Suppress request logging

    def _deny(self, code, message):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({'error': message}).encode())
        return False

    def _request_allowed(self):
        """Reject requests that did not come from the dashboard itself.

        - Host must be this dashboard's loopback address, which defeats DNS
          rebinding (an attacker's domain re-pointed at 127.0.0.1).
        - API calls from a browser must be same-origin: a foreign Origin or a
          cross-site Sec-Fetch-Site is refused, so other webpages cannot drive
          the dashboard (stop Splash, run benchmarks, use the model).
          Non-browser clients such as curl send neither header and pass.
        """
        if self.headers.get('Host', '') not in ALLOWED_HOSTS:
            return self._deny(403, 'Forbidden host')
        if self.path.startswith('/api/'):
            origin = self.headers.get('Origin')
            if origin is not None and origin not in ALLOWED_ORIGINS:
                return self._deny(403, 'Cross-origin request refused')
            site = self.headers.get('Sec-Fetch-Site')
            if site is not None and site not in ('same-origin', 'none'):
                return self._deny(403, 'Cross-site request refused')
        return True

    _STALE = (409, {'error': 'Server changed. Reload before retrying.'})

    def _endpoint_changed(self):
        # Caller holds storage_lock or collector.lock, both required for a switch.
        return getattr(self, '_target', None) not in (None, (PROVIDER.upstream, endpoint_epoch))

    def _start_run(self, config):
        # Return response data only: never write a client socket while locked.
        with bench_lock, collector.lock:
            if self._endpoint_changed():
                return self._STALE
            if get_active_run():
                return 409, {'error': 'Another benchmark is active'}
            data = collector.snapshot()[1]
            if not data.get('ready') or not data.get('model'):
                return 503, {'error': 'Model is not ready'}
            model_name = data['model']
            bench_id = start_benchmark(config, PROVIDER.upstream, model=model_name)
            try:
                storage.archive.watch(get_run(bench_id), model_name)
            except Exception:
                return 500, {'bench_id': bench_id, 'error': 'Benchmark started but archive tracking failed'}
            return 200, {'bench_id': bench_id}

    def do_POST(self):
        if not self._request_allowed():
            return
        if READ_ONLY:
            return self._deny(403, 'Cockpit is read-only')
        required = {'/api/server/restart': 'controls', '/api/server/unload': 'controls',
                    '/api/bench/run': 'benchmark', '/api/chat': 'chat'}.get(self.path)
        with storage_lock:
            upstream = PROVIDER.upstream
            browser = 'Origin' in self.headers or 'Sec-Fetch-Site' in self.headers
            self._target = (upstream, self.headers.get('X-Cockpit-Epoch', None if browser else endpoint_epoch))
            stale = self._endpoint_changed()
            unavailable = required and required not in PROVIDER.capabilities(READ_ONLY)
        if stale:
            return self._send_json(*self._STALE)
        if unavailable:
            return self._deny(403, 'Action unavailable for this provider')
        try:
            content_length = int(self.headers.get('Content-Length', 0) or 0)
        except ValueError:
            return self._deny(400, 'Bad Content-Length')
        if content_length < 0 or content_length > MAX_BODY_BYTES:
            return self._deny(413, 'Request body too large')
        if self.path == '/api/bench/run' and not 0 < content_length <= 65536:
            return self._deny(400, 'Invalid benchmark body length')
        if self.path in ('/api/settings', '/api/bench/run', '/api/chat'):
            # Never hold shared locks during uploads or accept a truncated JSON prefix.
            try:
                body = self.rfile.read(content_length)
            except OSError:
                self.close_connection = True
                return
            if len(body) != content_length:
                return self._deny(400, 'Incomplete request body')
        if self.path == '/api/settings':
            return self._save_settings(body)
        if self.path == '/api/clear-stats':
            with collector.lock:
                stale = self._endpoint_changed()
                if not stale:
                    storage.usage.clear_session()
                    collector.refresh()
            if stale:
                return self._send_json(*self._STALE)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'status': 'ok'}).encode())
        elif self.path == '/api/bench/run':
            # Start a benchmark run
            try:
                config = validate(json.loads(body))
            except (ValueError, RecursionError) as exc:
                return self._deny(400, str(exc))
            try:
                result = self._start_run(config)
            except Exception:
                return self._deny(500, 'Could not start benchmark')
            return self._send_json(*result)
        elif self.path == '/api/chat':
            # Proxy chat requests to Splash server
            with storage_lock:
                stale = self._endpoint_changed()
            if stale:
                return self._send_json(*self._STALE)
            try:
                # Forward to Splash API
                import urllib.request
                import urllib.error
                
                req = urllib.request.Request(
                    f'{upstream}/v1/chat/completions',
                    data=body,
                    headers={'Content-Type': 'application/json'},
                    method='POST'
                )
                
                with urllib.request.urlopen(req, timeout=60) as response:
                    response_data = response.read()
                    
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(response_data)
            except urllib.error.URLError as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': {'message': str(e)}}).encode())
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': {'message': str(e)}}).encode())
        elif self.path == '/api/server/restart':
            # Restart Splash via launchctl
            try:
                import subprocess
                result = subprocess.run(
                    ['launchctl', 'kickstart', '-k', f'gui/{os.getuid()}/com.vicstudio.splash'],
                    capture_output=True, text=True, timeout=10
                )
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    'success': result.returncode == 0,
                    'message': 'Server restart initiated' if result.returncode == 0 else result.stderr
                }).encode())
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': str(e)}).encode())
        elif self.path == '/api/server/unload':
            # Unload models by killing the Splash process (idle-release will handle it)
            try:
                import subprocess
                # Get PID from status endpoint
                import urllib.request
                with urllib.request.urlopen(f'{upstream}/status', timeout=5) as r:
                    status = json.loads(r.read())
                pid = status.get('instance', {}).get('pid')
                if type(pid) is not int or pid <= 1:
                    raise ValueError('Could not determine server PID')
                
                # Kill the process gracefully
                result = subprocess.run(['kill', str(pid)], capture_output=True, text=True, timeout=5)
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    'success': result.returncode == 0,
                    'message': 'Server process terminated' if result.returncode == 0 else result.stderr
                }).encode())
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': str(e)}).encode())
        else:
            self.send_error(404)
    
    def _send_json(self, code, obj):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode())

    def _save_settings(self, body):
        try:
            payload = json.loads(body or b'{}')
            upstream = cockpit_settings.normalize_upstream(payload.get('upstream'))
        except (ValueError, AttributeError) as e:
            return self._send_json(400, {'error': str(e)})
        return self._send_json(*self._apply_settings(upstream))

    def _apply_settings(self, upstream):
        global storage, endpoint_epoch
        # Switching requires all three locks in this order. Return before socket I/O.
        with bench_lock, collector.lock, storage_lock:
            if self._endpoint_changed():
                return self._STALE
            changing = upstream != PROVIDER.upstream
            if changing and get_active_run():
                return 409, {'error': 'Wait for the active benchmark to finish'}
            candidate = None
            try:
                if changing:
                    candidate = EndpointStorage(storage.root, upstream)
                cockpit_settings.save_upstream(upstream)
            except Exception:
                if candidate:
                    candidate.store.close()
                return 500, {'error': 'Could not prepare endpoint storage or save settings'}
            if changing:
                previous, storage = storage, candidate
                PROVIDER.upstream = upstream
                endpoint_epoch = os.urandom(16).hex()
                PROVIDER._speed_samples.clear()
                PROVIDER._decode_rate_window.clear()
                PROVIDER._last_decode_sample = None
                collector.invalidate(upstream)
                previous.store.close()
        reachable = bool(PROVIDER._fetch_json(upstream + '/status'))
        return 200, {'upstream': upstream, 'reachable': reachable}

    def do_GET(self):
        if not self._request_allowed():
            return
        if self.path == '/api/settings':
            return self._send_json(200, {'upstream': PROVIDER.upstream})
        if self.path in ('/api/server/restart', '/api/server/unload'):
            return self._deny(405, 'Use POST')
        if urlsplit(self.path).path == '/api/telemetry':
            return self._trends()
        if urlsplit(self.path).path == '/api/agents':
            params = query_params(urlsplit(self.path).query)
            window = params.get('hours', ['24'])[0]
            mode = params.get('mode', ['records'])[0]
            if window not in ('1', '24', '168') or mode not in ('records', 'observed'):
                return self._deny(400, 'Invalid time window or counting method')
            now = time.time()
            since = now - int(window) * 3600
            if mode == 'observed':
                meter = storage.agents
                meter.sample(now)
                return self._send_json(200, meter.report(since))
            return self._send_json(200, summarize(Path.home() / '.hermes', PROVIDER.upstream, since))
        if self.path == '/api/servers':
            with storage_lock:
                data = collector.snapshot()[1]
                splash = {key:data.get(key) for key in ('ready','model','requests_active','schema_version','uptime_s')}
                splash['capabilities'] = PROVIDER.capabilities(READ_ONLY)
            adapter = OllamaProvider()
            ollama = adapter.collect()
            ollama['capabilities'] = adapter.capabilities(READ_ONLY)
            return self._send_json(200, dict(splash=splash, ollama=ollama))
        if self.path == '/api/events':
            return self._stream()
        if self.path == '/api/bench/history':
            return self._send_json(200, storage.archive.history())
        if self.path == '/api/data':
            return self._send_json(200, collector.snapshot(0, 5)[1])
        elif self.path == '/api/system-memory':
            # Get system memory info — cross-platform
            import subprocess
            import platform
            try:
                sys_name = platform.system().lower()
                total_gb = 0
                used_gb = 0
                free_gb = 0
                pages_free = pages_active = pages_wired = 0
                
                if sys_name == 'darwin':
                    # macOS: vm_stat + sysctl hw.memsize
                    result = subprocess.run(['vm_stat'], capture_output=True, text=True, timeout=5)
                    lines = result.stdout.split('\n')
                    page_size = 16384  # Default for Apple Silicon
                    for line in lines:
                        if 'page size of' in line:
                            import re
                            m = re.search(r'page size of (\d+)', line)
                            if m:
                                page_size = int(m.group(1))
                        elif 'Pages free:' in line:
                            pages_free = int(line.split(':')[1].strip().replace('.', ''))
                        elif 'Pages active:' in line:
                            pages_active = int(line.split(':')[1].strip().replace('.', ''))
                        elif 'Pages wired down:' in line:
                            pages_wired = int(line.split(':')[1].strip().replace('.', ''))
                    try:
                        mem_result = subprocess.run(['sysctl', '-n', 'hw.memsize'], 
                                                   capture_output=True, text=True, timeout=5)
                        total_gb = int(mem_result.stdout.strip()) / (1024**3)
                    except:
                        total_gb = 0
                    used_gb = (pages_active + pages_wired) * page_size / (1024**3)
                    free_gb = pages_free * page_size / (1024**3)
                    
                elif sys_name == 'linux':
                    # Linux: /proc/meminfo
                    try:
                        with open('/proc/meminfo', 'r') as f:
                            meminfo = {}
                            for line in f:
                                parts = line.split(':')
                                if len(parts) == 2:
                                    key = parts[0].strip()
                                    val = parts[1].strip().split()[0]  # value in kB
                                    meminfo[key] = int(val)
                        total_gb = meminfo.get('MemTotal', 0) / (1024**2)  # kB -> GB
                        available_kb = meminfo.get('MemAvailable', 0)
                        free_gb = available_kb / (1024**2)
                        used_gb = total_gb - free_gb
                        pages_free = available_kb // 4  # approximate
                        pages_active = meminfo.get('Active', 0) // 4
                        pages_wired = meminfo.get('Unevictable', 0) // 4
                    except:
                        total_gb = 0
                        
                else:
                    # Windows/other: try psutil if available, else 0
                    try:
                        import psutil
                        mem = psutil.virtual_memory()
                        total_gb = mem.total / (1024**3)
                        used_gb = mem.used / (1024**3)
                        free_gb = mem.available / (1024**3)
                    except:
                        total_gb = 0
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    'total_gb': total_gb,
                    'used_gb': used_gb,
                    'free_gb': free_gb,
                    'pages_free': pages_free,
                    'pages_active': pages_active,
                    'pages_wired': pages_wired,
                    'platform': sys_name
                }).encode())
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': str(e)}).encode())
        elif self.path.startswith('/api/logs?') or self.path == '/api/logs':
            # Parse query parameters
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            
            log_file = params.get('file', ['splash-prod-serve.log'])[0]
            lines = int(params.get('lines', ['100'])[0])
            level = params.get('level', ['all'])[0]
            
            log_dir = os.path.expanduser('~/.omlx/staging')
            log_path = os.path.join(log_dir, log_file)
            
            try:
                # Only a bare *.log filename inside the staging dir: no paths, no traversal
                if os.path.basename(log_file) != log_file or not log_file.endswith('.log') or log_file.startswith('.'):
                    raise FileNotFoundError(f'Log file not allowed: {log_file}')
                if not os.path.exists(log_path):
                    raise FileNotFoundError(f'Log file not found: {log_path}')
                
                # Read last N lines
                with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                    all_lines = f.readlines()
                
                # Filter by level if specified
                if level != 'all':
                    level_keywords = {
                        'error': ['error', 'err', 'exception', 'failed', 'fatal'],
                        'warning': ['warn', 'warning'],
                        'info': ['info', 'notice'],
                        'debug': ['debug', 'trace']
                    }
                    keywords = level_keywords.get(level, [])
                    if keywords:
                        all_lines = [l for l in all_lines if any(kw in l.lower() for kw in keywords)]
                
                # Get last N lines
                recent_lines = all_lines[-lines:] if len(all_lines) > lines else all_lines
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    'file': log_file,
                    'lines': recent_lines,
                    'total_lines': len(all_lines),
                    'showing_lines': len(recent_lines)
                }).encode())
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': str(e)}).encode())
        elif self.path == '/api/logs/list':
            # List available log files
            try:
                log_dir = os.path.expanduser('~/.omlx/staging')
                if os.path.exists(log_dir):
                    log_files = [f for f in os.listdir(log_dir) if f.endswith('.log')]
                    log_files.sort(key=lambda f: os.path.getmtime(os.path.join(log_dir, f)), reverse=True)
                else:
                    log_files = []
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'files': log_files}).encode())
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': str(e)}).encode())
        elif self.path.startswith('/api/bench/status'):
            # Get benchmark run status
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            bench_id = params.get('id', [''])[0]
            
            run = get_run(bench_id) if bench_id else get_active_run()
            if not run or run.upstream != PROVIDER.upstream:
                self.send_response(404)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': 'Benchmark not found'}).encode())
            else:
                status_data = {
                    'bench_id': run.bench_id,
                    'status': run.status,
                    'progress': run.progress,
                    'total_tests': run.total_tests,
                    'current_test': run.current_test,
                    'results': run.results,
                    'batch_results': run.batch_results,
                    'error_message': run.error_message,
                    'config': run.config,
                }
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(status_data).encode())
        elif self.path == '/api/bench/config':
            # Return benchmark configuration options
            config_options = {
                'prompt_lengths': VALID_PROMPT_LENGTHS,
                'batch_sizes': VALID_BATCH_SIZES,
                'context_profiles': [
                    {'id': p.value, 'label': spec.label}
                    for p, spec in BENCHMARK_CONTEXT_PROFILES.items()
                ],
                'warmup_modes': [
                    {'id': 'quick', 'label': 'Quick (32 tokens)'},
                    {'id': 'ane_2048', 'label': 'Full (2049 tokens)'},
                ],
            }
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(config_options).encode())
        elif self.path == '/api/models':
            # Raw model status from provider
            try:
                import urllib.request
                url = f'{PROVIDER.upstream}/status'
                with urllib.request.urlopen(url, timeout=5) as r:
                    status = json.loads(r.read())
                
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(status).encode())
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': str(e)}).encode())
        elif self.path == '/' or self.path == '/index.html':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            # Replace placeholders with actual provider info
            with storage_lock:
                html = (PAGE.replace('__PROVIDER_NAME__', PROVIDER.name)
                        .replace('__UPSTREAM_URL_JSON__', json.dumps(PROVIDER.upstream))
                        .replace('__ENDPOINT_EPOCH_JSON__', json.dumps(endpoint_epoch))
                        .replace('__READ_ONLY__', json.dumps(READ_ONLY))
                        .replace('__CAPABILITIES__', json.dumps(PROVIDER.capabilities(READ_ONLY))))
            self.wfile.write(html.encode())
        else:
            self.send_response(404)
            self.end_headers()

def main():
    global collector, storage
    server = ThreadingHTTPServer(('127.0.0.1', PORT), DashboardHandler)
    folder = Path(os.getenv('COCKPIT_DATA_DIR', '~/.inference-cockpit')).expanduser()
    storage = EndpointStorage(folder, PROVIDER.upstream)
    collector = Collector(get_dashboard_data, lambda data, now: storage.store.record(data, now))
    collector.start()
    print(f"Inference Cockpit on http://127.0.0.1:{PORT}")
    print(f"Provider: {PROVIDER.name}  Upstream: {PROVIDER.upstream}")
    print("Press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down")
    finally:
        collector.stop()
        server.server_close()

if __name__ == '__main__':
    main()
