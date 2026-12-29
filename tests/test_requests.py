import io
import unittest
from request_tracker import RequestTracker


class RequestTests(unittest.TestCase):
    def test_terminal_lines(self):
        tracker = RequestTracker('unused')
        for n, state in enumerate(['Done', 'Cancelled']):
            detail = f'request {n} · input 12,215 · cached 0'
            tracker.parse_log_line(f'Started · {detail}')
            tracker.parse_log_line(f'{state} · {detail} · deduplicated 896 · output 2,048 · TTFT 1.0s · 298.1 tok/s')
        self.assertEqual(tracker.active_requests, {})
        self.assertEqual([(r['output_tokens'], r['status']) for r in tracker.get_recent_completed()],
                         [(2048, 'completed'), (2048, 'cancelled')])

    def test_backfill(self):
        tracker = RequestTracker('unused')
        log = io.BytesIO(('Started · request 5 · input 4 · cached 0\n'
                          'TTFT of request 5: 12.1 ms\n'
                          'Done · request 5 · input 4 · cached 0 · output 7 · 111.1 tok/s\n'
                          'Started · request 6 · input 1 · cached 0\n').encode())
        tracker.backfill(log)
        self.assertEqual(tracker.get_recent_completed()[0]['ttft_ms'], 12.1)
        self.assertIsNone(tracker.get_recent_completed()[0]['duration_s'])
        self.assertFalse(tracker.active_requests)
