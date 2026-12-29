"""Tests for telemetry.Store (Bolt-owned).

Covers: WAL + schema/index init, persistence across restart, sample/record
whitelisting (no prompts or text content), dedupe across repeated snapshots,
stale-record guard on server change, 7-day retention purging, query window
filters (start/now inclusive), model filtering, <=180 evenly spaced bins with
only populated bins, per-bin aggregation (mean/max/min), nearest-rank TTFT
percentiles on completed-only, request list ordering/cap, and thread safety.
"""
import math
import os
import sqlite3
import tempfile
import threading
import unittest

from telemetry import RETENTION_SECONDS, Store


def make_req(rid, end_time, status='completed', ttft_ms=10.0, **over):
    r = {
        'id': rid,
        'start_time': None if end_time is None else end_time - 5.0,
        'end_time': end_time,
        'duration_s': 5.0,
        'status': status,
        'input_tokens': 100,
        'cached_tokens': 10,
        'output_tokens': 200,
        'tok_s': 40.0,
        'ttft_ms': ttft_ms,
    }
    r.update(over)
    return r


def make_snapshot(model='m1', pid=100, reqs=(), **over):
    data = {
        'model': model,
        'pid': pid,
        'batch_total_tps': 100,
        'sched_queued': 1,
        'requests_active': 2,
        'gov_headroom_gb': 4.0,
        'cache_hit_rate': 50.0,
        'recent_completed': list(reqs),
    }
    data.update(over)
    return data


class StoreBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'telemetry.db')
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def rows(self, sql, args=()):
        con = sqlite3.connect(self.path)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()


class TestSchemaAndWal(StoreBase):
    def test_wal_mode(self):
        con = sqlite3.connect(self.path)
        try:
            mode = con.execute('PRAGMA journal_mode').fetchone()[0]
        finally:
            con.close()
        self.assertEqual(mode, 'wal')

    def test_schema_and_indexes(self):
        tables = {r[0] for r in self.rows(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn('samples', tables)
        self.assertIn('requests', tables)
        sample_cols = {r[1] for r in self.rows('PRAGMA table_info(samples)')}
        self.assertEqual(sample_cols, {
            'ts', 'model', 'gen_tps', 'queue', 'active',
            'headroom_gb', 'cache_pct'})
        req_cols = {r[1] for r in self.rows('PRAGMA table_info(requests)')}
        self.assertEqual(req_cols, {
            'model', 'pid', 'id', 'status', 'end_time', 'duration_s',
            'ttft_ms', 'input_tokens', 'cached_tokens', 'output_tokens',
            'tok_s'})
        indexes = {r[0] for r in self.rows(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertTrue(any('samples' in i for i in indexes))
        self.assertTrue(any('requests' in i for i in indexes))

    def test_reopen_is_idempotent(self):
        # Re-opening the same file must not fail or duplicate schema.
        self.store.close()
        again = Store(self.path)
        again.record(make_snapshot(), 1000.0)
        q = again.query(3600, 1000.0)
        self.assertEqual(len(q['samples']), 1)
        again.close()
        self.store = again


class TestPersistenceAndDedupe(StoreBase):
    def test_persisted_restart(self):
        self.store.record(make_snapshot(reqs=[make_req(7, 990.0)]), 1000.0)
        self.store.record(make_snapshot(reqs=[make_req(8, 995.0)]), 1060.0)
        self.store.close()
        reopened = Store(self.path)
        q = reopened.query(3600, 1060.0)
        self.assertEqual(q['request_count'], 2)
        self.assertEqual({r['id'] for r in q['requests']}, {7, 8})
        self.assertEqual(len(q['samples']), 2)
        reopened.close()
        self.store = reopened

    def test_dedupe_across_repeated_snapshots(self):
        # The same completed request appears in every poll snapshot.
        for t in (1000.0, 1002.0, 1004.0):
            self.store.record(make_snapshot(reqs=[make_req(7, 990.0)]), t)
        q = self.store.query(3600, 1004.0)
        self.assertEqual(q['request_count'], 1)
        self.assertEqual(len(q['requests']), 1)
        # Samples are per-snapshot, so all three remain.
        self.assertEqual(len(self.rows('SELECT ts FROM samples')), 3)

    def test_skip_none_end_time(self):
        # Backfilled entries have end_time None: they must be skipped.
        self.store.record(make_snapshot(reqs=[
            make_req(1, None),
            make_req(2, None, duration_s=None),  # backfilled entry shape
        ]), 1000.0)
        q = self.store.query(3600, 1000.0)
        self.assertEqual(q['request_count'], 0)
        self.assertEqual(q['requests'], [])

    def test_stale_records_not_rerecorded_on_server_change(self):
        # Server pid 100 completes request 7.
        self.store.record(make_snapshot(pid=100, reqs=[make_req(7, 990.0)]),
                          1000.0)
        # Server restarts as pid 200; tracker backfill replays request 7 and
        # also reports a genuinely new request 8.
        self.store.record(make_snapshot(pid=200, reqs=[
            make_req(7, 990.0),
            make_req(8, 995.0),
        ]), 1000.0)
        q = self.store.query(3600, 1000.0)
        self.assertEqual(q['request_count'], 2)
        self.assertEqual({r['id'] for r in q['requests']}, {7, 8})
        # The replayed request keeps its original server pid.
        self.assertEqual(self.rows('SELECT pid FROM requests WHERE id=7'),
                         [(100,)])

    def test_error_and_invalid_snapshots_ignored(self):
        self.assertEqual(self.store.record({'error': 'boom'}, 1000.0), 0)
        self.assertEqual(self.store.record(None, 1000.0), 0)
        q = self.store.query(3600, 1000.0)
        self.assertEqual(q['models'], [])
        self.assertEqual(q['samples'], [])
        self.assertEqual(q['request_count'], 0)


class TestPrivacy(StoreBase):
    def test_no_prompts_or_text_content(self):
        sentinel = 'TOPSECRET_PROMPT_TEXT_9x2'
        data = make_snapshot(reqs=[make_req(
            7, 990.0, text=sentinel, prompt=sentinel)])
        data['prompt'] = sentinel
        data['messages'] = [{'role': 'user', 'content': sentinel}]
        data['last_error'] = sentinel
        self.store.record(data, 1000.0)
        self.store.close()
        for suffix in ('', '-wal', '-shm'):
            p = self.path + suffix
            if os.path.exists(p):
                with open(p, 'rb') as f:
                    self.assertNotIn(sentinel.encode(), f.read())
        self.store = Store(self.path)
        cols = [r[1] for r in self.rows('PRAGMA table_info(samples)')] + \
               [r[1] for r in self.rows('PRAGMA table_info(requests)')]
        for bad in ('prompt', 'text', 'messages', 'content', 'error'):
            self.assertNotIn(bad, cols)

    def test_non_numeric_fields_rejected(self):
        # Whitelisted numeric columns must not accept arbitrary strings.
        self.store.record(make_snapshot(batch_total_tps='12',
                                        sched_queued=['x']), 1000.0)
        q = self.store.query(3600, 1000.0)
        self.assertEqual(q['samples'][0]['gen_tps'], None)
        self.assertEqual(q['samples'][0]['queue'], None)


class TestRetention(StoreBase):
    def test_periodic_purge_on_record(self):
        later = 1000.0 + 8 * RETENTION_SECONDS
        self.store.record(make_snapshot(), 1000.0)
        self.store.record(make_snapshot(), later)
        # The second record triggered the periodic purge: only recent data
        # survives the 7-day retention.
        self.assertEqual(self.rows('SELECT COUNT(*) FROM samples'), [(1,)])
        q = self.store.query(30 * RETENTION_SECONDS, later)
        self.assertEqual(len(q['samples']), 1)
        self.assertGreaterEqual(q['samples'][0]['ts'],
                                later - 30 * RETENTION_SECONDS)
        self.assertLessEqual(q['samples'][0]['ts'], later)

    def test_purge_boundary_is_inclusive(self):
        t0 = 10_000_000.0
        self.store.record(make_snapshot(), t0)
        self.store.record(make_snapshot(), t0 - 1.0)
        self.store.purge(t0 + RETENTION_SECONDS)
        kept = {r[0] for r in self.rows('SELECT ts FROM samples')}
        self.assertIn(t0, kept)          # exactly 7d old: kept
        self.assertNotIn(t0 - 1.0, kept)  # older: purged


class TestQueryWindowAndBins(StoreBase):
    def test_window_bounds_inclusive(self):
        now = 1000.0
        seconds = 100.0
        start = now - seconds
        self.store.record(make_snapshot(), start)        # exactly at start
        self.store.record(make_snapshot(), now)          # exactly at now
        self.store.record(make_snapshot(), start - 0.5)  # before window
        self.store.record(make_snapshot(), now + 0.5)    # after now
        q = self.store.query(seconds, now)
        self.assertEqual(len(q['samples']), 2)
        # Bin timestamps are bin starts on a 1s grid; the sample at `now`
        # (right edge, inclusive) lands in the last bin.
        width = seconds / min(180, max(1, int(seconds)))
        self.assertEqual({s['ts'] for s in q['samples']},
                         {start, start + (min(180, max(1, int(seconds))) - 1) * width})

    def test_bins_at_most_180_evenly_spaced_populated_only(self):
        now = 100_000.0
        seconds = 86_400.0
        # 500 samples across the window -> far more raw samples than bins.
        for i in range(500):
            self.store.record(make_snapshot(), now - seconds + i * 100.0)
        q = self.store.query(seconds, now)
        self.assertLessEqual(len(q['samples']), 180)
        tss = [s['ts'] for s in q['samples']]
        self.assertEqual(tss, sorted(tss))
        # Bins are evenly spaced on a fixed grid anchored at window start.
        width = seconds / min(180, max(1, int(seconds)))
        start = now - seconds
        for ts in tss:
            self.assertGreaterEqual(ts, start)
            self.assertLessEqual(ts, now)
            offset = (ts - start) / width
            self.assertAlmostEqual(offset, round(offset), places=9)

    def test_bin_aggregation_and_spacing(self):
        now = 1000.0
        seconds = 180.0  # 180 bins of exactly 1.0s
        start = now - seconds
        # Two samples land in bin 177 (covering [T-3, T-2)).
        self.store.record(make_snapshot(batch_total_tps=10, sched_queued=1,
                                        requests_active=2,
                                        gov_headroom_gb=4.0,
                                        cache_hit_rate=50.0), start + 177.5)
        self.store.record(make_snapshot(batch_total_tps=20, sched_queued=3,
                                        requests_active=5,
                                        gov_headroom_gb=2.0,
                                        cache_hit_rate=70.0), start + 177.8)
        # One lone sample in a different bin.
        self.store.record(make_snapshot(), start + 130.0)
        q = self.store.query(seconds, now)
        self.assertEqual(len(q['samples']), 2)
        first, second = q['samples']
        self.assertAlmostEqual(first['ts'], start + 130.0)
        self.assertAlmostEqual(second['ts'], start + 177.0)
        self.assertAlmostEqual(second['gen_tps'], 15.0)   # mean
        self.assertAlmostEqual(second['queue'], 3.0)      # max
        self.assertAlmostEqual(second['active'], 5.0)     # max
        self.assertAlmostEqual(second['headroom_gb'], 2.0)  # min
        self.assertAlmostEqual(second['cache_pct'], 60.0)  # mean

    def test_invalid_window_rejected(self):
        with self.assertRaises(ValueError):
            self.store.query(0, 1000.0)
        with self.assertRaises(ValueError):
            self.store.query(-5, 1000.0)


class TestModelFilter(StoreBase):
    def test_models_list_unfiltered_requests_and_stats_filtered(self):
        now = 1000.0
        self.store.record(make_snapshot(model='alpha',
                                        reqs=[make_req(1, 990.0, ttft_ms=20.0)]),
                          now)
        self.store.record(make_snapshot(model='beta',
                                        reqs=[make_req(2, 991.0, status='cancelled',
                                                       ttft_ms=None)]),
                          now)
        q = self.store.query(3600, now, model='alpha')
        # models includes everything available in the interval, even filtered.
        self.assertEqual(q['models'], ['alpha', 'beta'])
        self.assertEqual(len(q['samples']), 1)
        self.assertEqual(q['request_count'], 1)
        self.assertEqual([r['id'] for r in q['requests']], [1])
        self.assertEqual(q['ttft']['count'], 1)
        self.assertAlmostEqual(q['ttft']['p50'], 20.0)

        q_all = self.store.query(3600, now)
        self.assertEqual(q_all['request_count'], 2)
        self.assertEqual(q_all['ttft']['count'], 1)  # cancelled excluded


class TestTtftPercentiles(StoreBase):
    def test_nearest_rank_on_completed_only(self):
        now = 100_000.0
        reqs = [make_req(i + 1, now - 1000.0 + i, ttft_ms=float(i + 1))
                for i in range(100)]
        # Excluded from percentiles: cancelled and missing TTFT.
        reqs.append(make_req(200, now - 500.0, status='cancelled',
                             ttft_ms=999.0))
        reqs.append(make_req(201, now - 400.0, ttft_ms=None))
        self.store.record(make_snapshot(reqs=reqs), now)
        q = self.store.query(3600, now)
        self.assertEqual(q['ttft'], {
            'count': 100, 'p50': 50.0, 'p95': 95.0, 'p99': 99.0})

    def test_small_sample_percentiles(self):
        now = 5000.0
        reqs = [make_req(1, now - 30.0, ttft_ms=10.0),
                make_req(2, now - 20.0, ttft_ms=20.0),
                make_req(3, now - 10.0, ttft_ms=30.0)]
        self.store.record(make_snapshot(reqs=reqs), now)
        q = self.store.query(3600, now)
        # nearest-rank: ceil(0.5*3)=2 -> 20; ceil(0.95*3)=3 -> 30
        self.assertEqual(q['ttft'], {
            'count': 3, 'p50': 20.0, 'p95': 30.0, 'p99': 30.0})

    def test_ttft_null_when_absent(self):
        now = 5000.0
        self.store.record(make_snapshot(reqs=[
            make_req(1, now - 10.0, status='cancelled', ttft_ms=None)]), now)
        q = self.store.query(3600, now)
        self.assertEqual(q['ttft'], {
            'count': 0, 'p50': None, 'p95': None, 'p99': None})


class TestRequestList(StoreBase):
    def test_order_newest_first_and_cap_200(self):
        now = 1_000_000.0
        reqs = [make_req(i + 1, now - 1000.0 + i * 3.0) for i in range(250)]
        self.store.record(make_snapshot(reqs=reqs), now)
        q = self.store.query(86_400, now)
        self.assertEqual(q['request_count'], 250)  # whole window, uncapped
        self.assertEqual(len(q['requests']), 200)  # list capped at 200
        ends = [r['end_time'] for r in q['requests']]
        self.assertEqual(ends, sorted(ends, reverse=True))
        self.assertEqual(ends[0], max(ends))
        self.assertEqual(ends[-1], now - 1000.0 + 50 * 3.0)

    def test_request_shape_and_nullability(self):
        now = 5000.0
        self.store.record(make_snapshot(reqs=[make_req(
            9, 4990.0, ttft_ms=None, duration_s=None, cached_tokens=None)]),
            now)
        q = self.store.query(3600, now)
        r = q['requests'][0]
        self.assertEqual(set(r), {
            'id', 'model', 'status', 'end_time', 'duration_s', 'ttft_ms',
            'input_tokens', 'cached_tokens', 'output_tokens', 'tok_s'})
        self.assertEqual(r['id'], 9)
        self.assertEqual(r['model'], 'm1')
        self.assertEqual(r['status'], 'completed')
        self.assertIsNone(r['ttft_ms'])
        self.assertIsNone(r['duration_s'])
        self.assertIsNone(r['cached_tokens'])
        self.assertAlmostEqual(r['end_time'], 4990.0)

    def test_unknown_status_skipped(self):
        self.store.record(make_snapshot(reqs=[
            make_req(1, 990.0, status='weird')]), 1000.0)
        q = self.store.query(3600, 1000.0)
        self.assertEqual(q['request_count'], 0)


class TestThreadSafety(StoreBase):
    def test_concurrent_records(self):
        errors = []

        def worker(tid):
            try:
                for i in range(20):
                    # end_time stays below now=1000 so all land in-window.
                    self.store.record(make_snapshot(
                        reqs=[make_req(tid * 100 + i, 900.0 + i)]), 1000.0)
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(t,))
                   for t in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        q = self.store.query(3600, 1000.0)
        self.assertEqual(q['request_count'], 80)
        self.assertEqual(len(self.rows('SELECT ts FROM samples')), 80)


if __name__ == '__main__':
    unittest.main()