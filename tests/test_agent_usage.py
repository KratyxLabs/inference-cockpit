from pathlib import Path
import sqlite3
import tempfile
import unittest
from agent_usage import summarize


class UsageTests(unittest.TestCase):
    def test_specific_endpoint_and_profile_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            db = sqlite3.connect(p/'state.db')
            db.execute('CREATE TABLE session_model_usage (billing_base_url, api_call_count, input_tokens, cache_read_tokens, output_tokens, reasoning_tokens, last_seen)')
            db.executemany('INSERT INTO session_model_usage VALUES (?,3,15,90,20,4,?)',[
                ('http://localhost:8000/v1',90),('http://localhost:8001/v1',90),('http://localhost:8000/v1',1),('http://remote:8000',90)])
            db.commit()
            db.close()
            rows = summarize(p, 'http://127.0.0.1:8000', 50)['profiles']
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['calls'],3)
            self.assertEqual(rows[0]['cached'],90)
            self.assertEqual(rows[0]['reasoning'],4)
            self.assertNotIn('localhost',str(rows))
            self.assertFalse((p/'profiles').exists())
