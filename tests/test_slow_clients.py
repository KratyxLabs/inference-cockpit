"""Regression checks for socket writes inside shared critical sections."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import threading
import unittest
from unittest.mock import patch

import dashboard as app
from providers.splash_provider import SplashProvider


class SlowClientTests(unittest.TestCase):
    def test_disconnected_browser_does_not_raise_during_json_write(self):
        handler = app.DashboardHandler.__new__(app.DashboardHandler)
        handler.request_version = 'HTTP/1.1'
        handler.requestline = 'GET /api/data HTTP/1.1'
        handler.wfile = BytesIO()
        with patch.object(handler.wfile, 'write', side_effect=BrokenPipeError):
            handler._send_json(200, {'ok': True})

    def test_short_upload_never_reaches_mutation(self):
        provider = SplashProvider(app.cockpit_settings.DEFAULT_UPSTREAM)
        provider.verified_url = provider.upstream
        with patch.object(app, 'PROVIDER', provider), patch.object(app, 'READ_ONLY', False), \
                patch('urllib.request.urlopen') as forward, patch.object(app, 'get_active_run', return_value=True), \
                patch.object(app, 'collector', app.Collector(None, None)), \
                patch.object(app.cockpit_settings, 'save_upstream', side_effect=OSError) as save:
            forward.return_value.__enter__.return_value.read.return_value = b'{}'
            for path, body in [('/api/chat', b'{}'), ('/api/settings', b'{"upstream":"8000"}'),
                               ('/api/bench/run', b'{"prompt_lengths":[1024]}')]:
                with self.subTest(path=path):
                    handler = app.DashboardHandler.__new__(app.DashboardHandler)
                    handler.path, handler.rfile, handler.wfile = path, BytesIO(body), BytesIO()
                    handler.command, handler.request_version = 'POST', 'HTTP/1.1'
                    handler.requestline = f'POST {path} HTTP/1.1'
                    handler.headers = {'Host': f'127.0.0.1:{app.PORT}', 'Content-Length': str(len(body) + 1)}
                    handler.do_POST()
                    self.assertIn(b' 400 ', handler.wfile.getvalue().splitlines()[0])
            forward.assert_not_called()
            save.assert_not_called()

    def test_blocked_response_leaves_shared_locks_free(self):
        provider = SplashProvider(app.cockpit_settings.DEFAULT_UPSTREAM)
        provider.verified_url = provider.upstream
        collector = app.Collector(lambda: {'ready': True, 'model': 'fixture'}, lambda *_: None)
        collector.collect_once()
        with patch.object(app, 'PROVIDER', provider), patch.object(app, 'collector', collector), \
                patch.object(app, 'storage') as storage, patch.object(app, 'get_active_run') as active, \
                patch.object(app, 'start_benchmark', return_value='fixture'), \
                patch.object(app, 'get_run'), patch.object(app.cockpit_settings, 'save_upstream', side_effect=OSError), \
                patch.object(app, 'READ_ONLY', False), ThreadPoolExecutor(max_workers=1) as pool:
            storage.archive.watch.side_effect = OSError
            for case, path, body, status in [
                ('stale', '/api/settings', b'{}', 409),
                ('busy settings', '/api/settings', b'{"upstream":"8001"}', 409),
                ('save failure', '/api/settings', b'{"upstream":"8000"}', 500),
                ('busy benchmark', '/api/bench/run', b'{"prompt_lengths":[1024]}', 409),
                ('archive failure', '/api/bench/run', b'{"prompt_lengths":[1024]}', 500),
            ]:
                with self.subTest(case=case):
                    active.return_value = case.startswith('busy')
                    writing, resume = threading.Event(), threading.Event()

                    class SlowSocket(BytesIO):
                        def write(self, data):
                            writing.set()
                            if not resume.wait(5):
                                raise TimeoutError('test writer was not released')
                            return super().write(data)

                    handler = app.DashboardHandler.__new__(app.DashboardHandler)
                    handler.path, handler.rfile, handler.wfile = path, BytesIO(body), SlowSocket()
                    handler.command, handler.request_version = 'POST', 'HTTP/1.1'
                    handler.requestline = f'POST {path} HTTP/1.1'
                    handler.headers = {'Host': f'127.0.0.1:{app.PORT}', 'Content-Length': str(len(body))}
                    if case == 'stale':
                        handler.headers['X-Cockpit-Epoch'] = 'old'
                    task = pool.submit(handler.do_POST)
                    try:
                        self.assertTrue(writing.wait(2))
                        blocked = []
                        for name, lock in [('benchmark', app.bench_lock), ('collector', collector.lock),
                                           ('storage', app.storage_lock)]:
                            if lock.acquire(blocking=False):
                                lock.release()
                            else:
                                blocked.append(name)
                        self.assertEqual(blocked, [])
                    finally:
                        resume.set()
                        task.result(timeout=2)
                    self.assertIn(f' {status} '.encode(), handler.wfile.getvalue().splitlines()[0])
