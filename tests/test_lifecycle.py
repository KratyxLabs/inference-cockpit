import unittest
from request_tracker import RequestTracker


class LifecycleTests(unittest.TestCase):
    def test_reuse_while_done_visible(self):
        t = RequestTracker('unused')
        t.max_lanes = 1
        t.parse_log_line('Started · request 1 · input 500 · cached 0')
        t.parse_log_line('Cancelled · request 1 · input 500 · cached 0 · output 0')
        t.parse_log_line('Started · request 2 · input 900 · cached 0')
        t.parse_log_line('TTFT of request 2: 21.2 ms')
        lanes = t.get_active_lanes()
        self.assertEqual([(r['id'],r['slot']) for r in lanes if r['status']=='decoding'], [(2,1)])
        self.assertEqual(t.get_recent_completed()[0]['status'], 'cancelled')
        self.assertEqual(len(t.get_active_requests()), 1)

    def test_missing_start_has_no_guessed_timing(self):
        t = RequestTracker('unused')
        t.parse_log_line('Done · request 3 · input 1,200 · cached 0 · output 500 · 200 tok/s')
        self.assertIsNone(t.get_recent_completed()[0]['duration_s'])

    def test_long_decode_survives_active_server(self):
        t = RequestTracker('unused')
        t.parse_log_line('Started · request 4 · input 500 · cached 0')
        t.active_requests[4]['start_time'] -= 90
        t.reconcile(1)
        self.assertEqual(t.get_active_lanes()[0]['id'],4)
        t.reconcile(0)
        self.assertFalse(t.get_active_lanes())
