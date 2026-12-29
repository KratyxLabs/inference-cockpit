#!/usr/bin/env python3
"""SQLite-backed telemetry store for the cockpit trends view.

Store(path) persists the normalized dashboard snapshots produced by
dashboard.get_dashboard_data() so the trends UI can answer historical
questions across restarts. Design rules (see CONTRACT.md):

  * stdlib only (sqlite3 + threading), Python 3.9+, no external I/O;
  * WAL journal mode, short write transactions guarded by one lock;
  * explicit column whitelists — prompt text, messages or any other
    free-form content is never read from the snapshot, so it can never
    reach the database;
  * 7-day retention, purged periodically as new records arrive;
  * requests are deduped across repeated snapshots by
    (model, pid, id, end_time), and a replayed request under a *new*
    server pid (server change → tracker backfill) is treated as stale
    and dropped instead of double-counted;
  * entries with end_time None (log backfill without real timing) are
    skipped — unknowns stay unknown.

No collector thread and no HTTP server live here; the orchestrator
wires record() into the dashboard poll loop and query() into the
telemetry endpoint.

Usage:
    from telemetry import Store
    store = Store('telemetry.db')
    store.record(get_dashboard_data(), time.time())
    payload = store.query(900, time.time(), model=None)  # JSON-serializable
"""
import math
import os
import sqlite3
import threading

#: Records older than this are purged (7 days).
RETENTION_SECONDS = 7 * 86400
#: Retention purge runs at most this often (seconds of record-time).
PURGE_INTERVAL_SECONDS = 3600
#: Sample series are aggregated into at most this many evenly spaced bins.
MAX_BINS = 180
#: The recent-requests list is capped at this many entries (newest first).
MAX_RECENT_REQUESTS = 200

# Explicit column whitelists. Only these keys are ever read from a snapshot
# or a recent_completed entry; anything else (prompts, messages, errors) is
# ignored by construction.
_SAMPLE_COLUMNS = ('ts', 'model', 'gen_tps', 'queue', 'active',
                   'headroom_gb', 'cache_pct')
_REQUEST_COLUMNS = ('model', 'pid', 'id', 'status', 'end_time', 'duration_s',
                    'ttft_ms', 'input_tokens', 'cached_tokens',
                    'output_tokens', 'tok_s')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    ts          REAL NOT NULL,
    model       TEXT NOT NULL,
    gen_tps     REAL,
    queue       REAL,
    active      REAL,
    headroom_gb REAL,
    cache_pct   REAL
);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples (ts);
CREATE INDEX IF NOT EXISTS idx_samples_model_ts ON samples (model, ts);

CREATE TABLE IF NOT EXISTS requests (
    model         TEXT NOT NULL,
    pid           INTEGER,
    id            INTEGER NOT NULL,
    status        TEXT NOT NULL,
    end_time      REAL NOT NULL,
    duration_s    REAL,
    ttft_ms       REAL,
    input_tokens  INTEGER,
    cached_tokens INTEGER,
    output_tokens INTEGER,
    tok_s         REAL,
    UNIQUE (model, pid, id, end_time)
);
CREATE INDEX IF NOT EXISTS idx_requests_end ON requests (end_time);
CREATE INDEX IF NOT EXISTS idx_record_seen ON requests (id, end_time);
CREATE INDEX IF NOT EXISTS idx_requests_model_end ON requests (model, end_time);
"""

_REQUEST_KEYS = ('id', 'model', 'status', 'end_time', 'duration_s', 'ttft_ms',
                 'input_tokens', 'cached_tokens', 'output_tokens', 'tok_s')


def _as_float(value):
    """Finite float for int/float input, else None (whitelist coercion)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _as_int(value):
    """Int for integral numeric input, else None (whitelist coercion)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = int(value)
    return result if math.isfinite(float(value)) else None


def _percentile(sorted_values, pct):
    """Nearest-rank percentile: ceil(pct/100 * n)-th smallest value."""
    n = len(sorted_values)
    if n == 0:
        return None
    rank = max(1, math.ceil(pct / 100.0 * n))
    return float(sorted_values[rank - 1])


class Store:
    """Thread-safe SQLite telemetry store with retention and windowed query."""

    def __init__(self, path):
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        # isolation_level=None → manual transaction control (short txns);
        # check_same_thread=False because one lock guards the connection.
        self._conn = sqlite3.connect(path, check_same_thread=False,
                                     isolation_level=None)
        self._conn.execute('PRAGMA journal_mode=WAL')
        self._conn.execute('PRAGMA synchronous=NORMAL')
        self._conn.execute('PRAGMA busy_timeout=5000')
        self._conn.executescript(_SCHEMA)
        self._last_purge = None

    def close(self):
        with self._lock:
            self._conn.close()

    # -- writing ----------------------------------------------------------

    def record(self, data, now):
        """Persist one dashboard snapshot. Returns number of new requests.

        `data` is the flat dict from dashboard.get_dashboard_data(); `now`
        is Unix seconds (float). Snapshots with an 'error' key (server
        unreachable) are ignored. Only whitelisted numeric/identity fields
        are stored — never prompt or message content.
        """
        if not isinstance(data, dict) or data.get('error'):
            return 0
        now = _as_float(now)
        if now is None:
            raise ValueError('now must be a finite Unix timestamp')
        model = str(data.get('model') or '')
        pid = _as_int(data.get('pid'))
        sample = (now, model,
                  _as_float(data.get('batch_total_tps')),   # gen_tps
                  _as_float(data.get('sched_queued')),      # queue
                  _as_float(data.get('requests_active')),   # active
                  _as_float(data.get('gov_headroom_gb')),   # headroom_gb
                  _as_float(data.get('cache_hit_rate')))    # cache_pct
        requests = self._coerce_requests(data.get('recent_completed'),
                                         model, pid)
        inserted = 0
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute('BEGIN IMMEDIATE')
                cur.execute(
                    'INSERT INTO samples ({0}) VALUES (?, ?, ?, ?, ?, ?, ?)'
                    .format(', '.join(_SAMPLE_COLUMNS)), sample)
                self._purge_if_due(cur, now)
                for req in requests:
                    # Stale-record guard: the same request (model, id,
                    # end_time) may reappear under a new server pid after a
                    # server change (tracker backfill replays old log lines).
                    # It was already recorded under its original pid — skip.
                    seen = cur.execute(
                        'SELECT 1 FROM requests'
                        ' WHERE id = ? AND end_time = ?',
                        (req['id'], req['end_time'])).fetchone()
                    if seen:
                        continue
                    cur.execute(
                        'INSERT OR IGNORE INTO requests ({0})'
                        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                        .format(', '.join(_REQUEST_COLUMNS)),
                        tuple(req[col] for col in _REQUEST_COLUMNS))
                    if cur.rowcount:
                        inserted += 1
                cur.execute('COMMIT')
            except BaseException:
                cur.execute('ROLLBACK')
                raise
        return inserted

    @staticmethod
    def _coerce_requests(recent_completed, model, pid):
        """Whitelist-coerce recent_completed entries; drop unusable ones."""
        result = []
        for entry in recent_completed or []:
            if not isinstance(entry, dict):
                continue
            end_time = _as_float(entry.get('end_time'))
            req_id = _as_int(entry.get('id'))
            status = entry.get('status')
            if end_time is None or req_id is None:
                # end_time None means log backfill without real timing:
                # unknowns stay unknown, we do not invent timestamps.
                continue
            if status not in ('completed', 'cancelled'):
                continue
            result.append({
                'model': model,
                'pid': pid,
                'id': req_id,
                'status': status,
                'end_time': end_time,
                'duration_s': _as_float(entry.get('duration_s')),
                'ttft_ms': _as_float(entry.get('ttft_ms')),
                'input_tokens': _as_int(entry.get('input_tokens')),
                'cached_tokens': _as_int(entry.get('cached_tokens')),
                'output_tokens': _as_int(entry.get('output_tokens')),
                'tok_s': _as_float(entry.get('tok_s')),
            })
        return result

    # -- retention ----------------------------------------------------------

    def _purge_if_due(self, cur, now):
        """Delete records older than the retention window (periodically)."""
        if self._last_purge is not None and \
                now - self._last_purge < PURGE_INTERVAL_SECONDS:
            return
        cutoff = now - RETENTION_SECONDS
        cur.execute('DELETE FROM samples WHERE ts < ?', (cutoff,))
        cur.execute('DELETE FROM requests WHERE end_time < ?', (cutoff,))
        self._last_purge = now

    def purge(self, now):
        """Explicit retention purge: drop records older than 7 days."""
        now = _as_float(now)
        if now is None:
            raise ValueError('now must be a finite Unix timestamp')
        cutoff = now - RETENTION_SECONDS
        with self._lock:
            self._conn.execute('DELETE FROM samples WHERE ts < ?', (cutoff,))
            self._conn.execute('DELETE FROM requests WHERE end_time < ?',
                               (cutoff,))

    # -- reading ----------------------------------------------------------

    def query(self, seconds, now, model=None):
        """JSON-serializable window summary: [now-seconds, now] inclusive.

        Returns {models, samples, requests, ttft, request_count}. Sample
        rows are aggregated into at most MAX_BINS evenly spaced time bins
        (only populated bins are returned); ttft percentiles use nearest
        rank over completed requests only; requests are the newest MAX_RECENT_REQUESTS
        matching the window (cancellations included), newest first.
        """
        seconds = _as_float(seconds)
        now = _as_float(now)
        if seconds is None or seconds <= 0:
            raise ValueError('seconds must be a positive finite number')
        if now is None:
            raise ValueError('now must be a finite Unix timestamp')
        start = now - seconds
        n_bins = min(MAX_BINS, max(1, int(seconds)))
        width = seconds / n_bins
        with self._lock:
            models = [row[0] for row in self._conn.execute(
                'SELECT model FROM samples WHERE ts >= ? AND ts <= ?'
                ' UNION'
                ' SELECT model FROM requests WHERE end_time >= ? AND end_time <= ?'
                ' ORDER BY 1', (start, now, start, now))]
            samples = self._query_samples(start, now, model, n_bins, width)
            requests, request_count = self._query_requests(start, now, model)
            buckets = {}
            ttft_values = []
            for ts, latency in self._conn.execute(
                    "SELECT end_time, ttft_ms FROM requests WHERE end_time >= ? AND end_time <= ? "
                    "AND status = 'completed' AND ttft_ms IS NOT NULL" +
                    (' AND model = ?' if model is not None else ''),
                    (start, now, model) if model is not None else (start, now)):
                idx = min(n_bins - 1, int((ts-start)/width))
                buckets.setdefault(idx, []).append(latency)
                ttft_values.append(latency)
            ttft_values.sort()
            for sample in samples:
                index = round((sample['ts']-start)/width)
                sample['ttft_p95'] = _percentile(sorted(buckets.get(index, [])), 95)
        return {
            'models': models,
            'samples': samples,
            'bin_seconds': width,
            'sample_count': sum(s['n'] for s in samples),
            'requests': requests,
            'ttft': {
                'count': len(ttft_values),
                'p50': _percentile(ttft_values, 50),
                'p95': _percentile(ttft_values, 95),
                'p99': _percentile(ttft_values, 99),
            },
            'request_count': request_count,
        }

    def _query_samples(self, start, now, model, n_bins, width):
        """Aggregate raw sample rows into populated, evenly spaced bins."""
        sql = ("SELECT min(?, CAST((ts-?)/? AS INTEGER)) AS bucket, COUNT(*), "
               "AVG(gen_tps), MAX(queue), MAX(active), MIN(headroom_gb), AVG(cache_pct) "
               "FROM samples WHERE ts >= ? AND ts <= ?")
        args = [n_bins - 1, start, width, start, now]
        if model is not None:
            sql += ' AND model = ?'
            args.append(model)
        sql += ' GROUP BY bucket ORDER BY bucket'
        return [dict(ts=start + idx * width, n=n, gen_tps=gen, queue=queued,
                     active=active, headroom_gb=head, cache_pct=cache)
                for idx,n,gen,queued,active,head,cache in self._conn.execute(sql, args)]

    def range_requests(self, start, end, model=None):
        """Select one half-open interval, independent of the overall 200-row limit."""
        with self._lock:
            rows, count = self._query_requests(start, math.nextafter(end, -math.inf), model)
        return dict(requests=rows, request_count=count)

    def _query_requests(self, start, now, model):
        """Newest-first request list (capped) and the uncapped window count."""
        where = ' WHERE end_time >= ? AND end_time <= ?'
        args = [start, now]
        if model is not None:
            where += ' AND model = ?'
            args.append(model)
        rows = self._conn.execute(
            'SELECT {0} FROM requests{1}'
            ' ORDER BY end_time DESC, rowid DESC LIMIT ?'.format(
                ', '.join(_REQUEST_KEYS), where),
            args + [MAX_RECENT_REQUESTS]).fetchall()
        requests = [dict(zip(_REQUEST_KEYS, row)) for row in rows]
        request_count = self._conn.execute(
            'SELECT COUNT(*) FROM requests' + where, args).fetchone()[0]
        return requests, request_count