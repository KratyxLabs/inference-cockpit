import tempfile
import unittest
from pathlib import Path
from archive import Archive


class ResultFlags(unittest.TestCase):
    def test_flags_survive_reopening_without_response_text(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'archive.sqlite'
            Archive(path).save(dict(bench_id='flags', status='completed', model='m',
                                    created=1, config={'prompt_lengths': [1024]}, results=[{'estimated': False}],
                                    batch_results=[{'estimated': True, 'error': 'private'}]))
            row = Archive(path).history()[0]
            self.assertEqual(row['results'], [{'estimated': False, 'failed': False}])
            self.assertEqual(row['batch_results'], [{'estimated': True, 'failed': True}])
