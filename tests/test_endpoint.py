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

    def test_switch_during_upload_rejects_inflight_request(self):
        from io import BytesIO
        from providers.splash_provider import SplashProvider
        provider = SplashProvider(app.cockpit_settings.DEFAULT_UPSTREAM)
        provider.verified_url = provider.upstream
        c = app.Collector(lambda: {'ready': True, 'model': 'fixture'}, lambda d, t: None)
        with patch.object(app, 'PROVIDER', provider), patch.object(app, 'collector', c), \
                patch.object(app, 'storage'), patch.object(app, 'get_active_run', return_value=None), \
                patch('urllib.request.urlopen') as send, patch.object(app, 'start_benchmark', return_value='fixture') as start, \
                patch.object(app.cockpit_settings, 'save_upstream') as save:
            send.return_value.__enter__.return_value.read.return_value = b'{}'
            for path, body in [('/api/chat', b'{}'), ('/api/bench/run', b'{"prompt_lengths":[1024]}'),
                               ('/api/settings', b'{"upstream":"8001"}')]:
                with self.subTest(path=path):
                    provider.upstream = app.cockpit_settings.DEFAULT_UPSTREAM
                    class Upload(BytesIO):
                        def read(self, n):
                            provider.upstream = 'http://127.0.0.1:8001'
                            c.collect_once()
                            return super().read(n)
                    h = app.DashboardHandler.__new__(app.DashboardHandler)
                    h.path, h.rfile, h.wfile = path, Upload(body), BytesIO()
                    h.headers = {'Host': '127.0.0.1:%d' % app.PORT, 'Content-Length': str(len(body))}
                    h.request_version, h.requestline, h.command = 'HTTP/1.1', 'POST ' + path, 'POST'
                    with patch.object(provider, '_fetch_json', return_value={}):
                        h.do_POST()
                    self.assertIn(b' 409 ', h.wfile.getvalue().splitlines()[0])
            send.assert_not_called()
            start.assert_not_called()
            save.assert_not_called()

    def test_two_tabs_reject_stale_save_even_after_round_trip(self):
        import json
        import re
        import threading
        from http.client import HTTPConnection
        from providers.splash_provider import SplashProvider

        server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.DashboardHandler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def request(epoch=None, port=None):
            conn = HTTPConnection(*server.server_address, timeout=3)
            headers = {'Host': '127.0.0.1:%d' % app.PORT}
            try:
                if port is None:
                    conn.request('GET', '/', headers=headers)
                    html = conn.getresponse().read().decode()
                    return re.search(r'const ENDPOINT_EPOCH = "(\w+)";', html)[1]
                headers['Sec-Fetch-Site'] = 'same-origin'
                if epoch is not None:
                    headers['X-Cockpit-Epoch'] = epoch
                conn.request('POST', '/api/settings', json.dumps({'upstream': port}), headers)
                return conn.getresponse().status
            finally:
                conn.close()

        a = app.cockpit_settings.DEFAULT_UPSTREAM
        provider = SplashProvider(a)
        with patch.object(app, 'PROVIDER', provider), patch.object(provider, '_fetch_json', return_value={}), \
                patch.object(app, 'collector', app.Collector(lambda: {}, lambda d, t: None)), \
                patch.object(app, 'storage', app.EndpointStorage(self.root, a)), \
                patch.object(app, 'endpoint_epoch', 'original'), patch.object(app, 'get_active_run', return_value=None), \
                patch.object(app.cockpit_settings, 'SETTINGS_PATH', str(self.root / 'settings.json')):
            try:
                first, second = request(), request()
                self.assertEqual(request(None, '8000'), 409)
                self.assertEqual(request(first, '8001'), 200)
                self.assertEqual(request(second, '8002'), 409)
                self.assertEqual(request(request(), '8000'), 200)
                self.assertEqual(request(second, '8002'), 409)
                self.assertEqual(app.cockpit_settings.initial_upstream(), a)
            finally:
                app.storage.store.close()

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
