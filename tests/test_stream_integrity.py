from io import BytesIO
import unittest
from unittest.mock import patch
from bench_engine import _stream_completion


class StreamIntegrity(unittest.TestCase):
    def stream(self, payload):
        with patch('urllib.request.urlopen', return_value=BytesIO(payload)), \
             patch('bench_engine.time.perf_counter', side_effect=[10, 11, 13]):
            return _stream_completion('http://localhost', 'fixture', 'abc', 1)

    def test_reasoning_is_a_real_token(self):
        row = self.stream(b'data: {"choices":[{"delta":{"reasoning_content":"hi"}}]}\n'
                          b'data: {"usage":{"completion_tokens":1,"prompt_tokens":4}}\n'
                          b'data: [DONE]\n')
        self.assertEqual(row['first_token_time'],11)
        self.assertEqual(row['end_time'],13)

    def test_truncated_stream_not_counted(self):
        with self.assertRaises(RuntimeError):
            self.stream(b'data: {"choices":[{"delta":{"content":"hi"}}]}\n')
