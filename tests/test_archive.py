import tempfile
import unittest
from pathlib import Path
from archive import Archive, validate


class ArchiveTests(unittest.TestCase):
    def test_private_and_durable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'bench.sqlite'
            store = Archive(path)
            row = dict(bench_id='abc', status='completed', model='model', created=123,
                       config={'prompt_lengths':[1024]}, results=[{'wall_tps': 55, 'response': 'private'}],
                       batch_results=[{'batch_size':2, 'wall_tps':87, 'prompt':'private'}])
            store.save(row)
            store.save(row)
            items = Archive(path).history()
            self.assertEqual(len(items), 1)
            self.assertNotIn('private', str(items))
            self.assertEqual(items[0]['batch_results'][0]['wall_tps'], 87)

    def test_config(self):
        for bad in ([], {}, {'prompt_lengths':[]}, {'prompt_lengths':[True]},
                    {'prompt_lengths':[1024]*100}, {'prompt_lengths':[1024], 'batch_sizes':[2,2]},
                    {'prompt_lengths':[1024], 'generation_length':True}):
            with self.assertRaises(ValueError):
                validate(bad)
        self.assertEqual(validate({'prompt_lengths':[1024], 'prompt':'private'})['generation_length'],128)
        self.assertNotIn('prompt', validate({'prompt_lengths':[1024], 'prompt':'private'}))
