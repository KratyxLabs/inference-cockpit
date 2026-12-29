#!/usr/bin/env python3
"""Usage history accumulator for Splash dashboard.
Tracks requests/tokens over time with session and all-time scopes.

Design note (2026-12-10 rewrite):
  Splash exposes CUMULATIVE counters that RESET TO ZERO on server restart.
  We store per-poll DELTAS (what changed since the previous poll), not the raw
  cumulative snapshots. Deltas are always >= 0 by construction, so the stats can
  never go negative — even across restarts. A restart is detected by watching
  the raw counters drop; when that happens the delta for that poll is simply the
  fresh (small) counter value, and accumulation continues cleanly.
"""
import json
import os
import time
import threading
import atexit
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta

# Persistent storage location (NOT /tmp — macOS wipes that on reboot)
USAGE_HISTORY_PATH = os.path.expanduser('~/.omlx/staging/splash-usage-history.json')
SESSION_STATE_PATH = os.path.expanduser('~/.omlx/staging/splash-session-state.json')
BASELINE_STATE_PATH = os.path.expanduser('~/.omlx/staging/splash-counter-baseline.json')
LEGACY_USAGE_HISTORY_PATH = '/tmp/splash-usage-history.json'

# Counter fields tracked per poll
FIELDS = ('requests', 'prompt_tokens', 'output_tokens', 'cached_tokens')


def _write_json(path, obj):
    """Never expose a half-written file, even when a launchd restart interrupts a save."""
    with tempfile.NamedTemporaryFile(mode='w', dir=os.path.dirname(path), delete=False) as temp:
        try:
            json.dump(obj, temp)
            temp.flush()
            os.replace(temp.name, path)
        except BaseException:
            os.unlink(temp.name)
            raise


class UsageHistory:
    def __init__(self, max_samples=100000, *, namespace=None, flush_at_exit=True):
        def scoped(path):
            if namespace is None:
                return path
            return os.path.join(os.path.dirname(path), 'endpoints', namespace, os.path.basename(path))
        self.history_path = scoped(USAGE_HISTORY_PATH)
        self.session_path = scoped(SESSION_STATE_PATH)
        self.baseline_path = scoped(BASELINE_STATE_PATH)
        self.lock = threading.Lock()
        self.max_samples = max_samples

        # Raw cumulative counters from the previous poll (for restart detection).
        # Loaded from disk so the baseline survives dashboard restarts — without
        # this, a restart loses the reference point and the work done since the
        # last poll can never be attributed (the "numbers reset" bug).
        self._prev_raw = None
        self._source = None
        self._model_cache = (None, [])
        self.load_baseline()
        self._dirty = False

        # Session scope: accumulated deltas since dashboard/session start
        # Load persisted session state so it survives dashboard restarts
        self.session_start = time.time()
        self.session_totals = {f: 0 for f in FIELDS}
        self.session_requests = 0
        self.load_session_state()

        # All-time scope: persisted accumulated deltas
        self.alltime_samples = []   # {timestamp, requests, prompt_tokens, output_tokens, cached_tokens} = DELTAS
        self.load_alltime()

        # Flush on shutdown so nothing is lost when the dashboard is restarted.
        if flush_at_exit:
            atexit.register(self._flush)

    @staticmethod
    def _is_restart(prev_raw, raw):
        """True when Splash restarted: a counter that was >0 dropped to 0,
        OR all counters dropped sharply together (data gap / oMLX restart)."""
        zero_drop = any(prev_raw[f] > 0 and raw[f] == 0 for f in FIELDS)
        all_dropped = all(raw[f] < prev_raw[f] * 0.5 for f in FIELDS) and any(prev_raw[f] > 1000 for f in FIELDS)
        return zero_drop or all_dropped

    def add_sample(self, requests_completed, prompt_tokens, output_tokens, cached_tokens, model=None, source=None):
        """Add a usage sample of RAW cumulative counters (called every poll cycle).
        Converts to per-poll deltas internally so totals can never go negative."""
        now = time.time()
        raw = {
            'requests': requests_completed,
            'prompt_tokens': prompt_tokens,
            'output_tokens': output_tokens,
            'cached_tokens': cached_tokens,
        }

        with self.lock:
            # If we have a persisted baseline from a previous run, use it. This
            # lets us attribute work done between the last poll and a dashboard
            # restart. If the raw counters dropped vs. the baseline, Splash itself
            # restarted — treat the fresh counters as the delta (work since restart).
            if source is not None and self._source is not None and source != self._source:
                self._prev_raw = None  # never subtract counters from different servers
            self._source = source
            if self._prev_raw is None:
                # First sample ever (no baseline on disk): just record the baseline.
                self._prev_raw = raw
                self.save_baseline()
                return

            # Compute per-poll deltas. On a restart the raw counters reset, so a
            # naive delta would be negative; instead treat the fresh counters as
            # the delta (the work done since restart is exactly the new counter).
            if self._is_restart(self._prev_raw, raw):
                delta = dict(raw)
            else:
                delta = {f: max(0, raw[f] - self._prev_raw[f]) for f in FIELDS}

            self._prev_raw = raw

            # Accumulate session totals
            for f in FIELDS:
                self.session_totals[f] += delta[f]
            self.session_requests += delta['requests']

            has_activity = any(delta[f] > 0 for f in FIELDS)

            # Record the delta as an all-time sample ONLY when work happened.
            # Idle polls (all-zero deltas) would otherwise flood storage and make
            # the 20k-sample cap cover only hours instead of days — which is what
            # broke the 30/90-day views.
            if has_activity:
                sample = {'timestamp': now, 'model': model or 'Unattributed'}
                sample.update(delta)
                self.alltime_samples.append(sample)

            # Trim samples
            if len(self.alltime_samples) > self.max_samples:
                self.alltime_samples = self.alltime_samples[-self.max_samples:]
            # Retain 90 days so the 30/90-day period views have data. (Old code
            # trimmed to 7 days, which silently zeroed the longer ranges.)
            cutoff = now - (90 * 24 * 3600)
            self.alltime_samples = [s for s in self.alltime_samples if s['timestamp'] >= cutoff]

            # Persist whenever something real happened, or the baseline moved.
            # Saving on every idle poll would thrash the disk for no benefit, but
            # saving only every 100 samples (the old behavior) left the file stale
            # and lost real data on restart — that was the "numbers reset" bug.
            if has_activity:
                self._dirty = True

        # Flush outside the lock to avoid holding it during disk I/O.
        if self._dirty:
            self._flush()

    def get_session_stats(self):
        """Accumulated stats since session/dashboard start."""
        with self.lock:
            if not any(self.session_totals.values()) and not self.session_requests:
                return self._empty_stats()
            return {
                'start_time': self.session_start,
                'end_time': time.time(),
                'duration_s': time.time() - self.session_start,
                'requests': self.session_requests,
                'prompt_tokens': self.session_totals['prompt_tokens'],
                'output_tokens': self.session_totals['output_tokens'],
                'cached_tokens': self.session_totals['cached_tokens'],
                'total_tokens': self.session_totals['prompt_tokens'] + self.session_totals['output_tokens'],
            }

    def get_alltime_stats(self):
        """Aggregated stats over all retained samples (deltas summed)."""
        with self.lock:
            if not self.alltime_samples:
                return self._empty_stats()
            first = self.alltime_samples[0]
            last = self.alltime_samples[-1]
            totals = {f: sum(s[f] for s in self.alltime_samples) for f in FIELDS}
            return {
                'start_time': first['timestamp'],
                'end_time': last['timestamp'],
                'duration_s': last['timestamp'] - first['timestamp'],
                'requests': totals['requests'],
                'prompt_tokens': totals['prompt_tokens'],
                'output_tokens': totals['output_tokens'],
                'cached_tokens': totals['cached_tokens'],
                'total_tokens': totals['prompt_tokens'] + totals['output_tokens'],
            }

    def get_today_stats(self):
        """Aggregated stats for samples from today (local midnight onward)."""
        with self.lock:
            today_midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            recent = [s for s in self.alltime_samples if s['timestamp'] >= today_midnight]
            if not recent:
                return self._empty_stats()
            totals = {f: sum(s[f] for s in recent) for f in FIELDS}
            return {
                'start_time': recent[0]['timestamp'],
                'end_time': recent[-1]['timestamp'],
                'duration_s': recent[-1]['timestamp'] - recent[0]['timestamp'],
                'requests': totals['requests'],
                'prompt_tokens': totals['prompt_tokens'],
                'output_tokens': totals['output_tokens'],
                'cached_tokens': totals['cached_tokens'],
                'total_tokens': totals['prompt_tokens'] + totals['output_tokens'],
            }

    def get_period_stats(self, period):
        """Aggregated stats for an oMLX-style named period.

        Periods: today, yesterday, 7d, 30d, 90d, month, alltime, session.
        Returns the same dict shape as the other get_*_stats methods so the
        frontend can treat every period uniformly."""
        now_dt = datetime.now()
        if period == 'session':
            return self.get_session_stats()
        if period == 'alltime':
            return self.get_alltime_stats()
        if period == 'today':
            start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        elif period == 'yesterday':
            today_mid = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            start = today_mid - timedelta(days=1)
            end = today_mid
            return self._stats_between(start.timestamp(), end.timestamp())
        elif period == '7d':
            start = now_dt - timedelta(days=7)
        elif period == '30d':
            start = now_dt - timedelta(days=30)
        elif period == '90d':
            start = now_dt - timedelta(days=90)
        elif period == 'month':
            start = now_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)  # default today
        return self._stats_between(start.timestamp(), time.time())

    def _stats_between(self, start_ts, end_ts):
        """Sum deltas for samples in [start_ts, end_ts). Caller holds no lock."""
        with self.lock:
            recent = [s for s in self.alltime_samples if start_ts <= s['timestamp'] < end_ts]
            if not recent:
                return self._empty_stats()
            totals = {f: sum(s[f] for s in recent) for f in FIELDS}
            return {
                'start_time': recent[0]['timestamp'],
                'end_time': recent[-1]['timestamp'],
                'duration_s': recent[-1]['timestamp'] - recent[0]['timestamp'],
                'requests': totals['requests'],
                'prompt_tokens': totals['prompt_tokens'],
                'output_tokens': totals['output_tokens'],
                'cached_tokens': totals['cached_tokens'],
                'total_tokens': totals['prompt_tokens'] + totals['output_tokens'],
            }

    def by_model(self):
        """Group only recorded deltas. Never assign pre-upgrade samples to today's model."""
        now = time.time()
        today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        with self.lock:
            records = self.alltime_samples
            key = (self.session_start, int(now // 60), len(records), records[-1]['timestamp'] if records else None)
            if self._model_cache[0] == key:
                return self._model_cache[1]
            snapshot = list(records)
            session_start = self.session_start
        windows = dict(today=(today.timestamp(), now),
                       yesterday=((today-timedelta(days=1)).timestamp(), today.timestamp()),
                       month=(today.replace(day=1).timestamp(),now), session=(session_start,now),
                       alltime=(0,now))
        for days in (7,30,90):
            windows[f'{days}d'] = ((datetime.fromtimestamp(now)-timedelta(days=days)).timestamp(),now)
        groups = defaultdict(list)
        for row in snapshot:
            groups[row.get('model') or 'Unattributed'].append(row)
        results = []
        for model, rows in sorted(groups.items()):
            periods = {}
            for period, (start,end) in windows.items():
                selected = [r for r in rows if start <= r['timestamp'] < end]
                sums = {k:sum(r[k] for r in selected) for k in FIELDS}
                sums['total_tokens'] = sums['prompt_tokens'] + sums['output_tokens']
                periods[period] = sums
            hours = defaultdict(lambda: [0]*24)
            for r in rows:
                if r['timestamp'] >= now - 7*86400:
                    dt = datetime.fromtimestamp(r['timestamp'])
                    hours[dt.date().isoformat()][dt.hour] += r['output_tokens']
            heatmap = [dict(day=day,total=sum(values),hours=[dict(hour=i,tokens=n) for i,n in enumerate(values)])
                       for day,values in sorted(hours.items())]
            results.append(dict(id=model,periods=periods,heatmap=heatmap))
        self._model_cache = key, results
        return results

    def get_hourly_heatmap(self, days=7):
        """Get hourly token usage heatmap for last N days."""
        with self.lock:
            now = time.time()
            cutoff = now - (days * 24 * 3600)
            recent = [s for s in self.alltime_samples if s['timestamp'] >= cutoff]

            if not recent:
                return []

            heatmap = defaultdict(lambda: defaultdict(int))
            for sample in recent:
                dt = datetime.fromtimestamp(sample['timestamp'])
                day_key = dt.strftime('%Y-%m-%d')
                hour_key = dt.hour
                heatmap[day_key][hour_key] += sample['output_tokens']

            result = []
            for day in sorted(heatmap.keys()):
                hours = []
                for hour in range(24):
                    hours.append({
                        'hour': hour,
                        'tokens': heatmap[day].get(hour, 0)
                    })
                result.append({
                    'day': day,
                    'hours': hours,
                    'total': sum(h['tokens'] for h in hours)
                })
            return result

    def _empty_stats(self):
        return {
            'start_time': 0,
            'end_time': 0,
            'duration_s': 0,
            'requests': 0,
            'prompt_tokens': 0,
            'output_tokens': 0,
            'cached_tokens': 0,
            'total_tokens': 0,
        }

    @staticmethod
    def _ensure_parent_dir(path):
        """Create the parent directory for a state file if it doesn't exist.
        Keeps persistence working out-of-the-box even when the configured
        storage directory is absent on a fresh machine."""
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    def save_alltime(self):
        """Persist all-time delta samples to disk."""
        try:
            self._ensure_parent_dir(self.history_path)
            _write_json(self.history_path, self.alltime_samples)
        except Exception as e:
            print(f"Failed to save usage history: {e}")

    def save_baseline(self):
        """Persist the raw-counter baseline so a restart can attribute work
        done since the last poll instead of losing it.

        NOTE: caller must NOT hold self.lock (this is called both from inside
        add_sample's locked section and from _flush after the lock is released).
        We read _prev_raw without re-acquiring to avoid a self-deadlock on the
        non-reentrant lock."""
        try:
            if self._prev_raw is None:
                return
            payload = {'raw': dict(self._prev_raw), 'timestamp': time.time(), 'source': self._source}
            self._ensure_parent_dir(self.baseline_path)
            _write_json(self.baseline_path, payload)
        except Exception as e:
            print(f"Failed to save counter baseline: {e}")

    def load_baseline(self):
        """Restore the raw-counter baseline from disk (survives restarts)."""
        try:
            with open(self.baseline_path, 'r') as f:
                payload = json.load(f)
            raw = payload.get('raw')
            if isinstance(raw, dict) and all(f in raw for f in FIELDS):
                self._prev_raw = {f: raw[f] for f in FIELDS}
                self._source = payload.get('source')
        except Exception:
            pass  # No baseline yet — first run starts fresh

    def _flush(self):
        """Persist all mutable state to disk. Called on activity and at shutdown."""
        with self.lock:
            self._dirty = False
        self.save_alltime()
        self.save_session_state()
        self.save_baseline()

    def load_alltime(self):
        """Load all-time delta samples from disk.
        ONLY the new path is loaded. The legacy /tmp file stored cumulative
        snapshots (not deltas) and cannot be safely converted, so it is never
        loaded — we start all-time fresh rather than show phantom numbers."""
        try:
            with open(self.history_path, 'r') as f:
                data = json.load(f)
            if isinstance(data, list):
                self.alltime_samples = data
                return
        except Exception:
            pass
        self.alltime_samples = []

    def clear_session(self):
        """Clear session scope (reset accumulated deltas to zero)."""
        with self.lock:
            self.session_start = time.time()
            self.session_totals = {f: 0 for f in FIELDS}
            self.session_requests = 0
        self.save_session_state()

    def save_session_state(self):
        """Persist session totals so they survive dashboard restarts."""
        try:
            state = {
                'session_start': self.session_start,
                'session_totals': self.session_totals,
                'session_requests': self.session_requests,
            }
            self._ensure_parent_dir(self.session_path)
            _write_json(self.session_path, state)
        except Exception as e:
            print(f"Failed to save session state: {e}")

    def load_session_state(self):
        """Restore session totals from disk (survives dashboard restarts)."""
        try:
            with open(self.session_path, 'r') as f:
                state = json.load(f)
            self.session_start = state.get('session_start', time.time())
            self.session_totals = state.get('session_totals', {f: 0 for f in FIELDS})
            self.session_requests = state.get('session_requests', 0)
        except Exception:
            pass  # No persisted state — start fresh


# Global instance
_usage_history = None

def get_usage_history():
    global _usage_history
    if _usage_history is None:
        _usage_history = UsageHistory()
    return _usage_history