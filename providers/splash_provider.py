"""Splash inference-server provider.

Translates Splash's native `/status` JSON and `/metrics` Prometheus text into the
normalized `data` dict the dashboard renders. All Splash-specific knowledge
(metric names, JSON shape, counter-reset semantics) lives here — the dashboard
stays server-agnostic.

Splash exposes CUMULATIVE counters that reset to zero on server restart. The
usage-history module (separate) handles turning those into safe deltas; this
provider just reports the raw cumulative values plus parsed status.
"""
import json
import os
import re
import time
import urllib.request
from collections import deque

from .base import InferenceServerProvider
from .discovery import identify, _splash_result
from .ollama_provider import NoRedirect

# Rolling window for speed averaging (5 minutes = 300 seconds)
SPEED_WINDOW_S = 300


class SplashProvider(InferenceServerProvider):
    """Provider for the Splash inference server (:8000 /status + /metrics)."""

    name = "splash"
    supported = frozenset({'inventory', 'telemetry', 'benchmark', 'chat'})

    def service_target(self):
        from urllib.parse import urlsplit
        import sys
        label = os.getenv('COCKPIT_LAUNCHD_LABEL', '')
        if (sys.platform == 'darwin' and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', label)
                and self.upstream == os.getenv('COCKPIT_SERVICE_URL')
                and urlsplit(self.upstream).hostname in ('localhost', '127.0.0.1', '::1')):
            return f'gui/{os.getuid()}/{label}'
        return None

    def capabilities(self, read_only=False):
        if self.verified_url != self.upstream:
            return ['inventory']
        allowed = super().capabilities(read_only)
        if not read_only and self.service_target():
            allowed.append('controls')
        return allowed

    def __init__(self, upstream=None):
        self.verified_url = None
        self.upstream = upstream or os.environ.get('SPLASH_UPSTREAM', 'http://127.0.0.1:8000')
        # Rolling speed samples: (timestamp, prefill_tps, gen_tps)
        self._speed_samples = deque(maxlen=1000)
        # Live decode-rate derivation: previous cumulative token sample and a
        # short (delta, tokens) window for smoothing (see collect()).
        self._last_decode_sample = None
        self._decode_rate_window = deque(maxlen=16)

    # ---- low-level fetch helpers -------------------------------------------

    @staticmethod
    def _get(url, timeout=5):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(url, timeout=timeout) as response:
            return json.loads(response.read(2 * 1024 * 1024))

    def _fetch_json(self, url):
        try:
            return self._get(url)
        except (OSError, ValueError):
            return None

    def discover(self, status):
        url = self.upstream
        return identify(url, lambda path: status if path == url + '/status' else self._get(path, 1))

    def _fetch_text(self, url):
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                return r.read().decode('utf-8', errors='replace')
        except Exception:
            return ''

    # ---- metrics parsing ----------------------------------------------------

    def _parse_token_metrics(self, metrics_text):
        """Extract token counters + cache-reuse reasons from Prometheus text."""
        token_metrics = {}
        cache_reuses = {}
        for line in metrics_text.split('\n'):
            if line.startswith('#'):
                continue
            if 'splash_prefill_input_tokens_total' in line:
                m = re.search(r'splash_prefill_input_tokens_total\s+(\d+)', line)
                if m:
                    token_metrics['prompt_tokens'] = int(m.group(1))
            elif 'splash_decode_output_tokens_total' in line:
                m = re.search(r'splash_decode_output_tokens_total\s+(\d+)', line)
                if m:
                    token_metrics['output_tokens'] = int(m.group(1))
            elif 'splash_cache_reused_tokens_total' in line:
                m = re.search(r'splash_cache_reused_tokens_total\s+(\d+)', line)
                if m:
                    token_metrics['cached_tokens'] = int(m.group(1))
            elif 'splash_cache_prompt_tokens_total' in line:
                m = re.search(r'splash_cache_prompt_tokens_total\s+(\d+)', line)
                if m:
                    token_metrics['total_prompt_tokens'] = int(m.group(1))
            elif 'splash_prefill_tokens_per_second' in line:
                m = re.search(r'splash_prefill_tokens_per_second\s+([\d.]+)', line)
                if m:
                    token_metrics['prefill_tps'] = float(m.group(1))
            elif 'splash_decode_tokens_per_second' in line:
                m = re.search(r'splash_decode_tokens_per_second\s+([\d.]+)', line)
                if m:
                    token_metrics['gen_tps'] = float(m.group(1))
            elif 'splash_cache_reuse_ends_total' in line:
                m = re.search(r'reason="([^"]+)"\}\s+(\d+)', line)
                if m:
                    cache_reuses[m.group(1)] = int(m.group(2))
        return token_metrics, cache_reuses

    def _parse_batch_distribution(self, metrics_text):
        """Parse scheduler decode-batch-width distribution."""
        batch_dist = {}
        for line in metrics_text.split('\n'):
            if 'splash_scheduler_decode_b' in line and '_total' in line and not line.startswith('#'):
                m = re.search(r'decode_b(\d+)_total\s+(\d+)', line)
                if m:
                    batch_dist[int(m.group(1))] = int(m.group(2))
        return batch_dist

    def _parse_scheduler_counts(self, metrics_text):
        """Parse queued/prefilling/decoding scheduler gauges."""
        sched = {'sched_queued': 0, 'sched_prefilling': 0, 'sched_decoding': 0}
        for line in metrics_text.split('\n'):
            if line.startswith('splash_scheduler_queued '):
                sched['sched_queued'] = int(line.split()[-1])
            elif line.startswith('splash_scheduler_prefilling '):
                sched['sched_prefilling'] = int(line.split()[-1])
            elif line.startswith('splash_scheduler_decoding '):
                sched['sched_decoding'] = int(line.split()[-1])
        return sched

    def _parse_request_counters(self, metrics_text):
        """Parse submitted/completed/failed/cancelled/timed-out counters."""
        counters = {}
        for line in metrics_text.split('\n'):
            if line.startswith('splash_requests_submitted_total '):
                counters['requests_submitted'] = int(line.split()[-1])
            elif line.startswith('splash_requests_completed_total '):
                counters['requests_completed'] = int(line.split()[-1])
            elif line.startswith('splash_requests_failed_total '):
                counters['requests_failed'] = int(line.split()[-1])
            elif line.startswith('splash_requests_cancelled_total '):
                counters['requests_cancelled'] = int(line.split()[-1])
            elif line.startswith('splash_requests_timed_out_total '):
                counters['requests_timed_out'] = int(line.split()[-1])
        return counters

    def _rolling_speed(self, prefill_tps, gen_tps):
        """Sample current speed and return rolling-window averages."""
        now = time.time()
        if prefill_tps > 0 or gen_tps > 0:
            self._speed_samples.append((now, prefill_tps, gen_tps))
        cutoff = now - SPEED_WINDOW_S
        recent = [(t, p, g) for t, p, g in self._speed_samples if t >= cutoff]
        if recent:
            pf = [p for _, p, _ in recent if p > 0]
            gn = [g for _, _, g in recent if g > 0]
            return (sum(pf) / len(pf) if pf else 0, sum(gn) / len(gn) if gn else 0)
        return 0, 0

    # ---- main collection ----------------------------------------------------

    @staticmethod
    def gib(value):
        return value / (1024**3) if type(value) in (int, float) and value >= 0 else None

    def collect(self):
        """Fetch and normalize Splash state into the dashboard data dict."""
        status = self._fetch_json(f'{self.upstream}/status')
        if not _splash_result(status):
            self.verified_url = None
            inventory = self.discover(status)
            kind = 'Ollama' if inventory['engine'] == 'ollama' else 'OpenAI-compatible'
            detected = inventory['ready']
            return dict(error='Inventory only' if detected else 'No supported server detected',
                        provider=kind if detected else None, inventory=inventory['models'],
                        engine_version=inventory['version'], inventory_only=detected, ready=False)
        metrics_text = self._fetch_text(f'{self.upstream}/metrics')

        data = {'provider': 'Splash', 'kv_format': status.get('identity', {}).get('kv', {}).get('format'),
                'schema_version': status.get('schema_version'),
                'engine_version': status.get('version')}

        # Token metrics + cache reuse
        token_metrics, cache_reuses = self._parse_token_metrics(metrics_text)
        data['token_metrics'] = token_metrics
        data['prefill_tps'] = token_metrics.get('prefill_tps')
        data['gen_tps'] = token_metrics.get('gen_tps')

        # Rolling speed averages
        avg_prefill, avg_gen = self._rolling_speed(
            token_metrics.get('prefill_tps', 0), token_metrics.get('gen_tps', 0))
        data['avg_prefill_tps'] = avg_prefill
        data['avg_gen_tps'] = avg_gen

        # Cache hit rate (server-wide; prefix hits / total cache reuse)
        data['cache_reuses'] = cache_reuses
        total_cache = sum(cache_reuses.values())
        data['cache_total'] = total_cache
        data['cache_hit_rate'] = (cache_reuses.get('prefix_end', 0) / total_cache * 100) if total_cache > 0 else 0

        # Scheduler batch distribution
        data['batch_dist'] = self._parse_batch_distribution(metrics_text)

        # Server health
        data['ready'] = status.get('ready', False)
        data['memory_pressure'] = status.get('memory_pressure', 'unknown')
        data['thermal_state'] = status.get('thermal_state', 'unknown')
        data['max_context'] = status.get('maximum_context_tokens', 0)

        # Memory (actual usage)
        mem_actual = status.get('memory_actual', {})
        data['mem_current_gb'] = self.gib(mem_actual.get('current_bytes'))
        data['mem_peak_gb'] = self.gib(mem_actual.get('peak_bytes'))
        data['mem_allocated_gb'] = self.gib(mem_actual.get('allocated_bytes'))

        # Memory governor
        governor = status.get('memory_governor', {})
        data['gov_limit_gb'] = self.gib(governor.get('limit_bytes'))
        data['gov_charged_gb'] = self.gib(governor.get('charged_bytes'))
        data['gov_headroom_gb'] = self.gib(governor.get('headroom_bytes'))
        data['gov_denied'] = governor.get('denied_reservations', 0)
        data['gov_growth_allowed'] = governor.get('growth_allowed', True)
        data['memory_accounts'] = governor.get('accounts', [])

        # KV pool
        budget = status.get('memory_plan', {}).get('budget', {})
        data['kv_capacity_gb'] = budget.get('kv_capacity_bytes', 0) / (1024**3)
        data['kv_capacity_tokens'] = budget.get('kv_capacity_tokens', 0)
        data['max_concurrent_requests'] = budget.get('concurrent_requests')

        # Admission / queue
        admission = status.get('admission', {})
        data['waiting'] = admission.get('waiting', 0)
        data['waiting_memory'] = admission.get('waiting_memory', 0)
        data['waiting_concurrency'] = admission.get('waiting_concurrency', 0)
        data['oldest_wait_ms'] = admission.get('oldest_wait_ms', 0)

        # HTTP stats
        http = status.get('http', {})
        data['requests_active'] = http.get('requests', {}).get('active', 0)
        data['requests_capacity'] = http.get('requests', {}).get('capacity', 0)
        data['connections_active'] = http.get('connections', {}).get('active', 0)

        # Scheduler gauges + request counters
        data.update(self._parse_scheduler_counts(metrics_text))
        data.update(self._parse_request_counters(metrics_text))

        # Latency percentiles from /status histograms
        histograms = status.get('http_histograms', {})
        ttft_hist = histograms.get('http_ttft', {})
        data['ttft_count'] = ttft_hist.get('count', 0)
        data['ttft_sum'] = ttft_hist.get('sum', 0)
        data['ttft_mean'] = (ttft_hist.get('sum', 0) / ttft_hist.get('count', 1)) if ttft_hist.get('count', 0) > 0 else 0
        oi_hist = histograms.get('output_interval', {})
        data['decode_count'] = oi_hist.get('count', 0)
        data['decode_sum'] = oi_hist.get('sum', 0)
        data['decode_mean'] = (oi_hist.get('sum', 0) / oi_hist.get('count', 1)) if oi_hist.get('count', 0) > 0 else 0

        # Instance info
        instance = status.get('instance', {})
        data['pid'] = instance.get('pid', 0)
        data['model'] = instance.get('model', '')
        data['started_at'] = instance.get('started_at', 0)
        data['uptime_s'] = time.time() - data['started_at'] if data['started_at'] > 0 else 0

        # Models list — filter to the served model (fall back to all)
        try:
            models_data = self._fetch_json(f'{self.upstream}/v1/models') or {}
            all_models = models_data.get('data', [])
            served_model_name = instance.get('model', '')
            filtered = [m for m in all_models if m.get('id') == served_model_name]
            data['models'] = filtered if filtered else all_models
        except Exception:
            data['models'] = []

        # Lane / batch-width data from scheduler
        scheduler = status.get('scheduler', {})
        data['batch_widths'] = scheduler.get('decode_batches_by_width', {})
        data['active_request_count'] = len(status.get('active_requests', []))

        # Current decode throughput (for the Active Models card + lane baseline).
        # Splash's /status exposes NO live "current_decode_batch" object — only
        # cumulative counters. Derive the rate from deltas between collect()
        # calls (dashboard polls ~2s): Δdecode_output_tokens over Δdecode_wall_ms
        # — i.e. measured against ACTUAL decode time, so idle/prefill gaps
        # between polls are excluded at the source (no dilution, no guessing).
        # Samples are smoothed over a ~10s window. Returns 0 when nothing is
        # in the decode phase; the UI gates display on active lanes anyway.
        metrics = status.get('metrics', {})
        decode_tokens = metrics.get('decode_output_tokens', 0)
        decode_wall_ms = metrics.get('decode_wall_ms', 0)
        now = time.time()
        first_sample = self._last_decode_sample is None
        if not first_sample:
            prev_t, prev_tokens, prev_wall = self._last_decode_sample
            d_tokens = decode_tokens - prev_tokens
            d_wall_s = (decode_wall_ms - prev_wall) / 1000.0
            if d_tokens < 0 or d_wall_s < 0:
                # Counter reset (server restart) — drop stale samples
                self._decode_rate_window.clear()
            elif d_wall_s > 0 and d_tokens > 0:
                self._decode_rate_window.append((now, d_wall_s, d_tokens))
        self._last_decode_sample = (now, decode_tokens, decode_wall_ms)
        # Keep only the last ~5s of samples: enough to dampen jitter, short
        # enough that a wave transition doesn't mix the old wave's rate with
        # the new wave's decode count (overshoot artifact).
        self._decode_rate_window = deque(
            ((t, w, k) for t, w, k in self._decode_rate_window if t >= now - 5),
            maxlen=8)
        if self._decode_rate_window:
            win_wall = sum(w for _, w, _ in self._decode_rate_window)
            win_toks = sum(k for _, _, k in self._decode_rate_window)
            live_tps = win_toks / win_wall if win_wall > 0 else 0
        elif first_sample:
            # First sample since dashboard start: no delta yet — use the
            # cumulative decode average as a provisional value.
            live_tps = metrics.get('decode_tokens_per_second', 0)
        else:
            # No measurable decode activity in the window
            live_tps = 0
        # Nothing in the decode phase right now → no current decode throughput,
        # regardless of what the window remembers. Prefill generates no decode
        # tokens; a stale rate shown there divided by the new wave's lane count
        # is what produced "21 tok/s per lane" style artifacts.
        decode_count = int(scheduler.get('decoding', 0) or 0)
        if decode_count == 0:
            live_tps = 0
        data['_current_batch_tps'] = live_tps
        # Current decode batch width: requests in the decode phase are the only
        # live width signal /status exposes (decode_batches_by_width is history).
        data['_current_batch_width'] = max(1, decode_count)

        # Loop health
        loop = status.get('loop', {})
        data['max_tick_ms'] = loop.get('max_tick_ms', 0)
        tick_host = loop.get('tick_host_ms', {})
        data['tick_p99_ms'] = tick_host.get('p99', 0)

        self.verified_url = self.upstream
        return data


def get_provider():
    """Return the configured provider instance (Splash for now)."""
    return SplashProvider()