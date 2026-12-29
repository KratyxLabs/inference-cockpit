import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dashboard as app
import usage_history as usage


class EndpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ('USAGE_HISTORY_PATH', 'BASELINE_STATE_PATH', 'SESSION_STATE_PATH'):
            p = patch.object(usage, name, str(self.root / name))
            p.start()
            self.addCleanup(p.stop)

    def test_switch_invalidates_old_snapshot_and_rejects_busy(self):
        with patch.object(app.cockpit_settings, 'SETTINGS_PATH', str(self.root / 'settings.json')), \
                patch.object(app, 'PROVIDER', app.get_provider()), patch.object(app, 'storage', None), \
                patch.object(app, 'collector', app.Collector(lambda: {}, lambda d, t: None)), \
                patch.object(app, 'get_active_run') as active:
            a = app.cockpit_settings.DEFAULT_UPSTREAM
            b = 'http://127.0.0.1:8001'
            app.PROVIDER.upstream = a
            app.storage = app.EndpointStorage(self.root, a)
            self.addCleanup(app.storage.store.close)
            app.collector.collect_once()
            handler = app.DashboardHandler.__new__(app.DashboardHandler)
            handler._send_json = lambda code, payload: code
            with patch.object(app.PROVIDER, '_fetch_json', return_value={}):
                self.assertEqual(handler._save_settings(b'{"upstream":"8001"}'), 409)
                self.assertFalse((self.root / 'settings.json').exists())
                active.return_value = None
                with patch.object(app.cockpit_settings, 'save_upstream', side_effect=OSError):
                    self.assertEqual(handler._save_settings(b'{"upstream":"8001"}'), 500)
                self.assertEqual(app.PROVIDER.upstream, a)
                self.assertFalse((self.root / 'settings.json').exists())
                self.assertEqual(handler._save_settings(b'{"upstream":"8001"}'), 200)
                self.addCleanup(app.storage.store.close)
            self.assertEqual(app.collector.snapshot()[1]['upstream'], b)
            self.assertIn('error', app.collector.snapshot()[1])
            self.assertEqual(app.cockpit_settings.initial_upstream(), b)

    def test_independent_histories_and_baselines(self):
        a = app.cockpit_settings.DEFAULT_UPSTREAM
        b = 'http://127.0.0.1:8001'
        def open_endpoint(url):
            state = app.EndpointStorage(self.root, url)
            self.addCleanup(state.store.close)
            return state
        first = open_endpoint(a)
        first.usage.add_sample(100, 100, 100, 0, source=a)
        first.usage.add_sample(102, 102, 102, 0, source=a)
        first.archive.save(dict(bench_id='abc', model='test', created=1, status='completed',
                                config={'prompt_lengths': [1024]}, results=[], batch_results=[]))
        first.store.record({'model': 'test'}, 1000)
        other = open_endpoint(b)
        other.usage.add_sample(500, 500, 500, 0, source=b)
        other.usage.add_sample(505, 505, 505, 0, source=b)
        self.assertEqual(other.archive.history(), [])
        self.assertEqual(other.store.query(900, 1001)['sample_count'], 0)
        restored = open_endpoint(a)
        restored.usage.add_sample(103, 103, 103, 0, source=a)
        self.assertEqual(restored.usage.get_alltime_stats()['requests'], 3)
        self.assertEqual(restored.store.query(900, 1001)['sample_count'], 1)
        self.assertEqual(restored.archive.history()[0]['bench_id'], 'abc')
        self.assertEqual(open_endpoint(b).usage.get_session_stats()['requests'], 5)
        self.assertTrue(Path(usage.USAGE_HISTORY_PATH).exists())
