from pathlib import Path
import sqlite3
import tempfile
import unittest

import agent_usage


class DeltaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = sqlite3.connect(root / 'state.db')
        self.addCleanup(self.db.close)
        self.db.execute('''CREATE TABLE session_model_usage (session_id, model, billing_provider,
            billing_base_url, billing_mode, task, api_call_count, input_tokens, cache_read_tokens,
            output_tokens, reasoning_tokens, first_seen, last_seen)''')
        self.add('ongoing', 900, 50)
        self.meter = agent_usage.AgentMeter(root, 'http://127.0.0.1:8000')

    def add(self, key, value, start, port=8000):
        with self.db:
            self.db.execute("INSERT INTO session_model_usage VALUES (?, 'm', 'p', ?, '', '', 1, 2, 3, ?, 4, ?, ?)",
                            (key, f'http://localhost:{port}/v1', value, start, start))

    def test_only_observed_increases_and_new_rows(self):
        self.meter.sample(100)
        self.assertFalse(self.meter.report(0)['profiles'][0]['intervals'])
        with self.db:
            self.db.execute('UPDATE session_model_usage SET output_tokens=909, last_seen=120')
        self.add('new', 10, 123)
        self.add('elsewhere', 500, 125, 8001)
        self.meter.sample(160)
        result = self.meter.report(0)
        row = result['profiles'][0]
        self.assertEqual((row['output'], row['calls'], row['seconds']), (19, 1, 60))
        self.assertNotIn('ongoing', str(result))
        self.assertEqual(self.meter.report(101)['profiles'][0]['output'], 0)

    def test_reset_deletion_and_gap_do_not_import_old_counts(self):
        self.meter.sample(100)
        with self.db:
            self.db.execute('UPDATE session_model_usage SET output_tokens=3')
        self.meter.sample(160)
        with self.db:
            self.db.execute('DELETE FROM session_model_usage')
        self.add('existing', 800, 1)
        self.meter.sample(220)
        self.add('offline', 999, 250)
        self.meter.sample(900)
        self.assertEqual(self.meter.report(0)['profiles'][0]['output'], 0)
        with self.db:
            self.db.execute('DROP TABLE session_model_usage')
        self.meter.sample(960)
        self.assertEqual(self.meter.report(0)['unavailable'], 1)
