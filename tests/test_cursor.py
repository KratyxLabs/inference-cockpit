import unittest
from telemetry import Store


class Cursor(unittest.TestCase):
    def test_selected_bucket_includes_older_requests_and_p95(self):
        store=Store(':memory:')
        self.addCleanup(store.close)
        def row(i):
            return dict(id=i, end_time=100+i, status='completed',ttft_ms=10+i)
        for i in range(250):
            store.record(dict(model='m',pid=11,recent_completed=[row(i)]),100+i)
        q=store.query(900,999)
        self.assertEqual(q['samples'][0]['ttft_p95'],13)
        self.assertEqual(q['sample_count'],250)
        older=store.range_requests(99,104,'m')
        self.assertEqual([r['id'] for r in older['requests']],[3,2,1,0])
        self.assertEqual(store.range_requests(99,104,'unknown')['request_count'],0)
