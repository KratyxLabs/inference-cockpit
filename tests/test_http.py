import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
import dashboard as app
from collector import Collector


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.DashboardHandler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path):
        conn = HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(conn.close)
        conn.request('GET', path, headers={'Host': '127.0.0.1:%d' % app.PORT})
        return conn.getresponse()

    def test_snapshots(self):
        c = Collector(lambda: {'ready': True}, lambda d,t: None)
        c.collect_once()
        with patch.object(app, 'collector', c):
            self.assertEqual(json.load(self.get('/api/data'))['sampled_at'], c.latest['sampled_at'])
            stream = self.get('/api/events')
            self.assertEqual(stream.getheader('Content-Type'), 'text/event-stream')
            self.assertEqual(json.loads(stream.readline()[6:]), c.latest)
            c.closed.set()
            c.refresh()

    def test_invalid_interval(self):
        self.assertEqual(self.get('/api/telemetry?seconds=99999999').status, 400)

    def test_read_only_denies_every_post(self):
        with patch.object(app, 'READ_ONLY', True):
            for path in ['/api/bench/run', '/api/settings', '/api/chat','/api/clear-stats']:
                conn = HTTPConnection(*self.server.server_address, timeout=3)
                conn.request('POST', path, body=b'{}', headers={'Host':'127.0.0.1:%d' % app.PORT})
                self.assertEqual(conn.getresponse().status, 403)
                conn.close()

    def test_benchmark_error_boundary(self):
        def post(body):
            conn = HTTPConnection(*self.server.server_address, timeout=3)
            self.addCleanup(conn.close)
            conn.request('POST', '/api/bench/run', body=body,
                         headers={'Host': '127.0.0.1:%d' % app.PORT})
            return conn.getresponse()

        c = Collector(lambda: {'ready': True, 'model': 'fixture'}, lambda d, t: None)
        c.collect_once()
        with patch.object(app, 'collector', c), patch.object(app, 'get_active_run', return_value=None), \
                patch.object(app, 'start_benchmark', return_value='fixture') as start, \
                patch.object(app, 'storage') as store:
            for body in (b'{', b'{}'):
                self.assertEqual(post(body).status, 400)
            start.assert_not_called()
            store.archive.watch.side_effect = ValueError('private path')
            response = post(b'{"prompt_lengths":[1024]}')
            self.assertEqual(response.status, 500)
            self.assertNotIn(b'private', response.read())

    def test_other_endpoint_run_is_not_visible(self):
        from bench_engine import BenchmarkRun
        run = BenchmarkRun('private', upstream='http://other.invalid:8000')
        with patch.object(app, 'get_run', return_value=run):
            self.assertEqual(self.get('/api/bench/status?id=private').status, 404)

    def test_observed_agents(self):
        with patch.object(app, 'storage') as storage:
            storage.agents.report.return_value = {'mode': 'observed', 'profiles': []}
            self.assertEqual(json.load(self.get('/api/agents?mode=observed'))['mode'], 'observed')
            storage.agents.sample.assert_called_once()
            self.assertEqual(self.get('/api/agents?mode=bad').status, 400)

    def test_inventory_only_rejects_inference(self):
        with patch.object(app, 'PROVIDER', app.OllamaProvider()), patch.object(app, 'READ_ONLY', False):
            conn = HTTPConnection(*self.server.server_address, timeout=3)
            self.addCleanup(conn.close)
            conn.request('POST', '/api/bench/run', body=b'{}', headers={'Host':'127.0.0.1:%d' % app.PORT})
            self.assertEqual(conn.getresponse().status, 403)

    def test_read_only_capabilities(self):
        with patch.object(app, 'READ_ONLY', True), patch.object(app, 'collector', app.Collector(None, None)), \
                patch.object(app.OllamaProvider, 'collect', return_value={'ready': False}):
            data = json.load(self.get('/api/servers'))
            self.assertEqual(data['splash']['capabilities'], ['inventory', 'telemetry'])
            self.assertEqual(data['ollama']['capabilities'], ['inventory'])
            self.assertTrue(b'const capabilities = new Set(["inventory", "telemetry"])' in self.get('/').read())

    def test_unload_rejects_invalid_process_identity(self):
        from providers.splash_provider import SplashProvider
        with patch.object(app, 'PROVIDER', SplashProvider('http://127.0.0.1:8000')), \
                patch('urllib.request.urlopen') as status, patch('subprocess.run') as run:
            status.return_value.__enter__.return_value.read.return_value = b'{"instance":{"pid":-1}}'
            conn = HTTPConnection(*self.server.server_address, timeout=3)
            self.addCleanup(conn.close)
            conn.request('POST', '/api/server/unload', headers={'Host':'127.0.0.1:%d' % app.PORT})
            self.assertEqual(conn.getresponse().status, 500)
            run.assert_not_called()

    def test_assets(self):
        page = self.get('/').read()
        for value in [b'g-trends', b'/api/events', b'/api/bench/history']:
            self.assertTrue(value in page, value)
