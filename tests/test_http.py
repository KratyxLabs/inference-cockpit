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

    def test_assets(self):
        page = self.get('/').read()
        for value in [b'g-trends', b'/api/events', b'/api/bench/history']:
            self.assertTrue(value in page, value)
