import json
import socket
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch
import dashboard as app
from collector import Collector


class HTTPTests(unittest.TestCase):
    def setUp(self):
        verified = patch.object(app.PROVIDER, 'verified_url', app.PROVIDER.upstream)
        verified.start()
        self.addCleanup(verified.stop)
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

    def test_idle_requests_expire_while_events_keep_streaming(self):
        # Scale the production idle limit down without enabling it if absent.
        limit = app.DashboardHandler.timeout
        self.assertIsNotNone(limit, 'unbounded client socket lifetime')
        self.assertGreater(limit, 0)
        self.assertLessEqual(limit, 30)
        c = Collector(lambda: {'sample': c.seq + 1}, lambda data, t: None)
        c.collect_once()
        with patch.object(app.DashboardHandler, 'timeout', 0.25), patch.object(app, 'collector', c), \
                patch.object(app, 'READ_ONLY', False), patch.object(app.DashboardHandler, '_save_settings') as save:
            try:
                stream = self.get('/api/events')
                self.assertEqual(json.loads(stream.readline()[6:])['sample'], 1)
                self.assertEqual(stream.readline(), b'\n')
                with socket.create_connection(self.server.server_address, timeout=2) as headers, \
                        socket.create_connection(self.server.server_address, timeout=2) as body:
                    headers.sendall(b'GET /api/data HTTP/1.1\r\nHost: ')
                    payload = b'{"upstream":"8000"}'
                    body.sendall((f'POST /api/settings HTTP/1.1\r\nHost: 127.0.0.1:{app.PORT}\r\n'
                                  f'Content-Length: {len(payload) + 1}\r\n\r\n').encode() + payload)
                    self.assertEqual(headers.recv(1), b'')
                    self.assertEqual(body.recv(1), b'')
                save.assert_not_called()
                c.collect_once()
                self.assertEqual(json.loads(stream.readline()[6:])['sample'], 2)
                self.assertEqual(json.load(self.get('/api/data'))['sample'], 2)
            finally:
                c.closed.set()
                with c.changed:
                    c.changed.notify_all()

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
        provider = SplashProvider('http://127.0.0.1:8000')
        provider.verified_url = provider.upstream
        with patch.object(app, 'PROVIDER', provider), \
                patch.object(SplashProvider, 'service_target', return_value='gui/1/example'), \
                patch.object(provider, '_fetch_json', return_value={'instance':{'pid':-1}}), \
                patch('subprocess.run') as run:
            conn = HTTPConnection(*self.server.server_address, timeout=3)
            self.addCleanup(conn.close)
            conn.request('POST', '/api/server/unload', headers={'Host':'127.0.0.1:%d' % app.PORT})
            self.assertEqual(conn.getresponse().status, 500)
            run.assert_not_called()

    def test_assets(self):
        page = self.get('/').read()
        for value in [b'g-trends', b'/api/events', b'/api/bench/history']:
            self.assertTrue(value in page, value)
