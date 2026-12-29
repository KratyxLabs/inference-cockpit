import threading
import unittest
from collector import Collector


class CollectorTests(unittest.TestCase):
    def test_shared_snapshot_and_persistence(self):
        seen = []
        def record(data, now):
            seen.append((data, now))
        c = Collector(lambda: {'pid': 42}, record, interval=60)
        c.start()
        try:
            seq, data = c.snapshot(0, 2)
            self.assertEqual(seq, 1)
            self.assertEqual(data['pid'], 42)
            self.assertEqual(c.snapshot(), (seq, data))
            self.assertEqual(len(seen), 1)
            c.refresh()
            self.assertEqual(c.snapshot(seq, 2)[0], 2)
        finally:
            c.stop()
        self.assertEqual(len(seen), 2)

    def test_recovery_and_failed_storage(self):
        errors = iter([{'error':'offline'}, {'ready':True}])
        def fail(data, now):
            raise OSError('disk')
        c = Collector(lambda: next(errors), fail)
        c.collect_once()
        self.assertEqual(c.snapshot()[1]['error'], 'offline')
        with self.assertLogs('collector', level='ERROR'):
            c.collect_once()
        self.assertTrue(c.snapshot()[1]['ready'])
        self.assertTrue(c.snapshot()[1]['storage_error'])
