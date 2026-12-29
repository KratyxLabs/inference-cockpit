"""Deterministic metric tests for bench_engine (Scout ownership).

Covers the telemetry milestone additions: wall_tps for singles and batch,
batch per_request_tps / min_latency_s / max_latency_s / scaling, legacy
tg_tps preservation, streaming-usage token timing, error wrapping, and
div-zero / incomplete-stream handling. No live calls: all network I/O and
clocks are faked with deterministic fixtures.
"""

import http.client
import json
import unittest
import urllib.error
from unittest import mock

import bench_engine


def _chunk_line(obj):
    return b"data: " + json.dumps(obj).encode() + b"\n"


_DONE = b"data: [DONE]\n"


def _content(text):
    return _chunk_line({"choices": [{"delta": {"content": text}}]})


class _FakeResponse:
    """Minimal context-managed iterable of SSE byte lines."""

    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._lines)


class _BrokenResponse:
    """Yields lines then raises mid-stream, like a dropped connection."""

    def __init__(self, lines, exc):
        self._lines = lines
        self._exc = exc

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for line in self._lines:
            yield line
        raise self._exc


def _req(start, first, end, prompt_tokens=1024, completion=100):
    """Fixture for one _stream_completion result dict."""
    return {
        "start_time": start,
        "first_token_time": first,
        "end_time": end,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion,
    }


class SingleMetricsTests(unittest.TestCase):
    def test_wall_tps_and_existing_fields_preserved(self):
        m = bench_engine._compute_single_metrics(
            prompt_tokens=1024,
            completion_tokens=128,
            start_time=0.0,
            first_token_time=1.0,
            end_time=4.0,
        )
        # New field: completion tokens over full elapsed seconds.
        self.assertEqual(m["wall_tps"], 32.0)
        # Existing output must not change.
        self.assertEqual(m["ttft_ms"], 1000.0)
        self.assertEqual(m["tpot_ms"], 23.62)
        self.assertEqual(m["gen_tps"], 42.7)
        self.assertEqual(m["pp_tps"], 1024.0)
        self.assertEqual(m["e2e_latency_s"], 4.0)
        self.assertEqual(m["total_throughput"], 288.0)
        self.assertEqual(m["prompt_tokens"], 1024)
        self.assertEqual(m["completion_tokens"], 128)
        self.assertEqual(
            set(m),
            {
                "ttft_ms", "tpot_ms", "gen_tps", "pp_tps", "e2e_latency_s",
                "total_throughput", "prompt_tokens", "completion_tokens",
                "wall_tps",
            },
        )

    def test_wall_tps_zero_elapsed_is_none_not_div_zero(self):
        m = bench_engine._compute_single_metrics(
            prompt_tokens=100, completion_tokens=64,
            start_time=5.0, first_token_time=5.0, end_time=5.0,
        )
        self.assertIsNone(m["wall_tps"])
        self.assertIsNone(m["gen_tps"])

    def test_wall_tps_zero_completion_is_zero(self):
        m = bench_engine._compute_single_metrics(
            prompt_tokens=100, completion_tokens=0,
            start_time=0.0, first_token_time=0.5, end_time=2.0,
        )
        self.assertEqual(m["wall_tps"], 0.0)
        self.assertIsNone(m["gen_tps"])

    def test_wall_tps_rounded(self):
        m = bench_engine._compute_single_metrics(
            prompt_tokens=100, completion_tokens=100,
            start_time=0.0, first_token_time=1.0, end_time=3.0,
        )
        self.assertEqual(m["wall_tps"], 33.3)


class BatchMetricsTests(unittest.TestCase):
    def test_batch_aggregate_math_and_legacy_tg_tps(self):
        results = [
            _req(0.0, 0.5, 2.0, 1024, 100),
            _req(0.1, 0.6, 2.6, 1024, 80),
            _req(0.2, 0.7, 1.7, 1024, 60),
        ]
        b = bench_engine._aggregate_batch_results(
            results,
            start_time=0.0,
            end_time=3.0,
            prompt_length=1024,
            generation_length=128,
            batch_size=3,
            single_wall_tps=40.0,
        )
        # New fields.
        self.assertEqual(b["wall_tps"], 80.0)  # 240 tokens / 3.0 s
        self.assertEqual(b["per_request_tps"], 40.7)  # mean(50, 32, 40)
        self.assertEqual(b["min_latency_s"], 1.5)
        self.assertEqual(b["max_latency_s"], 2.5)
        self.assertEqual(b["scaling"], 2.0)  # 80 / 40
        # Legacy estimate over the generation window is unchanged.
        self.assertEqual(b["tg_tps"], 126.3)  # 240 / 1.9
        # Existing fields preserved.
        self.assertEqual(b["total_prompt_tokens"], 3072)
        self.assertEqual(b["total_completion_tokens"], 240)
        self.assertEqual(b["pp_tps"], 4388.6)
        self.assertEqual(b["avg_ttft_ms"], 500.0)
        self.assertEqual(b["e2e_latency_s"], 3.0)
        self.assertEqual(b["total_throughput"], 1104.0)
        self.assertEqual(b["prompt_length"], 1024)
        self.assertEqual(b["generation_length"], 128)
        self.assertEqual(b["batch_size"], 3)
        self.assertEqual(
            set(b),
            {
                "prompt_length", "generation_length", "batch_size",
                "total_prompt_tokens", "total_completion_tokens",
                "pp_tps", "tg_tps", "avg_ttft_ms", "e2e_latency_s",
                "total_throughput", "wall_tps", "per_request_tps",
                "min_latency_s", "max_latency_s", "scaling",
            },
        )

    def test_scaling_none_without_usable_single_baseline(self):
        results = [_req(0.0, 0.5, 2.0, 1024, 100)]
        for baseline in (None, 0, -1.0):
            b = bench_engine._aggregate_batch_results(
                results, start_time=0.0, end_time=3.0,
                prompt_length=1024, generation_length=128, batch_size=1,
                single_wall_tps=baseline,
            )
            self.assertEqual(b["wall_tps"], 33.3)  # 100 tokens / 3.0 s, rounded
            self.assertIsNone(b["scaling"], f"baseline={baseline}")

    def test_zero_elapsed_request_excluded_from_per_request_mean(self):
        results = [
            _req(1.0, 1.0, 1.0, 1024, 10),   # zero elapsed: no rate
            _req(1.0, 2.0, 3.0, 1024, 30),   # 30 / 2.0 = 15 tps
        ]
        b = bench_engine._aggregate_batch_results(
            results, start_time=1.0, end_time=3.0,
            prompt_length=1024, generation_length=128, batch_size=2,
            single_wall_tps=10.0,
        )
        self.assertEqual(b["per_request_tps"], 15.0)
        self.assertEqual(b["min_latency_s"], 0.0)
        self.assertEqual(b["max_latency_s"], 2.0)
        self.assertEqual(b["wall_tps"], 20.0)  # 40 tokens / 2.0 s
        self.assertEqual(b["tg_tps"], 40.0)  # legacy window: 40 / 1.0
        self.assertEqual(b["scaling"], 2.0)

    def test_all_requests_zero_elapsed_no_crash(self):
        results = [_req(5.0, 5.0, 5.0, 100, 0)]
        b = bench_engine._aggregate_batch_results(
            results, start_time=5.0, end_time=5.0,
            prompt_length=1024, generation_length=128, batch_size=1,
            single_wall_tps=20.0,
        )
        self.assertIsNone(b["wall_tps"])
        self.assertIsNone(b["per_request_tps"])
        self.assertIsNone(b["tg_tps"])
        self.assertIsNone(b["scaling"])
        self.assertEqual(b["min_latency_s"], 0.0)
        self.assertEqual(b["max_latency_s"], 0.0)

    def test_empty_results_no_crash(self):
        b = bench_engine._aggregate_batch_results(
            [], start_time=0.0, end_time=2.0,
            prompt_length=1024, generation_length=128, batch_size=2,
            single_wall_tps=20.0,
        )
        self.assertEqual(b["total_completion_tokens"], 0)
        self.assertIsNone(b["wall_tps"])
        self.assertIsNone(b["per_request_tps"])
        self.assertIsNone(b["min_latency_s"])
        self.assertIsNone(b["max_latency_s"])
        self.assertIsNone(b["tg_tps"])
        self.assertIsNone(b["scaling"])
        self.assertEqual(b["avg_ttft_ms"], 0)


class StreamCompletionTests(unittest.TestCase):
    """Deterministic fixtures for _stream_completion; urlopen is faked."""

    def _call(self, lines=None, exc=None):
        if exc is not None:
            response = _BrokenResponse(lines or [], exc)
        else:
            response = _FakeResponse(lines or [])

        def fake_urlopen(request, timeout=None):
            return response

        with mock.patch("urllib.request.urlopen", new=fake_urlopen):
            return bench_engine._stream_completion(
                upstream="http://unused.invalid",
                model="m",
                prompt="p" * 40,
                max_tokens=8,
            )

    def test_usage_chunk_sets_token_counts_and_timing_order(self):
        r = self._call(lines=[
            _content("Hello"),
            _content(" world"),
            _chunk_line({"choices": [], "usage": {
                "prompt_tokens": 500, "completion_tokens": 77}}),
            _DONE,
        ])
        # Usage from the stream overrides the chunk approximation.
        self.assertEqual(r["completion_tokens"], 77)
        self.assertEqual(r["prompt_tokens"], 500)
        self.assertLessEqual(r["start_time"], r["first_token_time"])
        self.assertLessEqual(r["first_token_time"], r["end_time"])

    def test_chunk_counts_fallback_without_usage(self):
        r = self._call(lines=[_content("a"), _content("b"), _content("c"), _DONE])
        self.assertEqual(r["completion_tokens"], 3)
        self.assertEqual(r["prompt_tokens"], 40 // 4)  # estimate fallback

    def test_done_terminates_stream_early(self):
        r = self._call(lines=[_content("a"), _DONE, _content("ignored")])
        self.assertEqual(r["completion_tokens"], 1)

    def test_no_content_falls_back_first_token_to_end(self):
        r = self._call(lines=[
            _chunk_line({"choices": [], "usage": {
                "prompt_tokens": 10, "completion_tokens": 0}}),
            _DONE,
        ])
        self.assertEqual(r["first_token_time"], r["end_time"])
        self.assertEqual(r["completion_tokens"], 0)

    def test_empty_stream_is_not_a_valid_measurement(self):
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            self._call(lines=[])

    def test_malformed_json_chunk_skipped(self):
        r = self._call(lines=[b"data: {not json", _content("a"), _DONE])
        self.assertEqual(r["completion_tokens"], 1)

    def test_url_error_wrapped_as_runtime_error(self):
        def fake_urlopen(request, timeout=None):
            raise urllib.error.URLError("boom")

        with mock.patch("urllib.request.urlopen", new=fake_urlopen):
            with self.assertRaises(RuntimeError) as ctx:
                bench_engine._stream_completion(
                    upstream="http://unused.invalid", model="m",
                    prompt="p", max_tokens=8,
                )
        self.assertIn("Request failed", str(ctx.exception))

    def test_interrupted_stream_wrapped_as_runtime_error(self):
        for exc in (ConnectionResetError("reset"),
                    http.client.IncompleteRead(b"partial", 10)):
            with self.subTest(exc=type(exc).__name__):
                with self.assertRaises(RuntimeError) as ctx:
                    self._call(lines=[_content("a")], exc=exc)
                self.assertIn("Stream interrupted", str(ctx.exception))


class _FakeTime:
    """Deterministic replacement for the bench_engine time module."""

    def __init__(self, start=2000.0, step=1.0):
        self.t = start
        self._step = step

    def perf_counter(self):
        self.t += self._step
        return self.t


class RunBenchmarkWiringTests(unittest.TestCase):
    """End-to-end wiring with faked stream, corpus and clock."""

    CONFIG = {
        "prompt_lengths": [1024],
        "batch_sizes": [2],
        "generation_length": 128,
        "context_profile": "code_python",
        "warmup_mode": "quick",
    }

    # Single: 60 completion tokens over 3.0 s -> wall_tps 20.0
    SINGLE = _req(100.0, 101.0, 103.0, 100, 60)
    # Batch requests, consistent with the fake clock window 2001..2002.
    BATCH_A = _req(2001.0, 2001.5, 2003.0, 100, 40)  # 40 / 2.0 = 20 tps
    BATCH_B = _req(2001.0, 2002.0, 2006.0, 100, 60)  # 60 / 5.0 = 12 tps

    def _run(self, stream_side_effect):
        run = bench_engine.create_run(dict(self.CONFIG))
        with mock.patch.object(bench_engine, "_run_warmup"), \
                mock.patch.object(bench_engine, "_generate_prompt",
                                  return_value="prompt"), \
                mock.patch.object(bench_engine, "_stream_completion",
                                  side_effect=stream_side_effect), \
                mock.patch.object(bench_engine, "time", _FakeTime()):
            bench_engine.run_benchmark(
                run.bench_id, "http://unused.invalid", "m")
        return run

    def test_wiring_computes_wall_tps_and_scaling(self):
        responses = [self.SINGLE, self.BATCH_A, self.BATCH_B]
        calls = []

        def fake_stream(upstream=None, model=None, prompt=None,
                        max_tokens=0, temperature=0.0):
            calls.append(max_tokens)
            return responses.pop(0)

        run = self._run(fake_stream)
        self.assertEqual(run.status, "completed")
        self.assertEqual(calls, [128, 128, 128])  # warmup skipped, 1+2 calls

        single = run.results[0]
        self.assertEqual(single["wall_tps"], 20.0)

        b = run.batch_results[0]
        # Batch wall: 100 completion tokens over the 1.0 s batch window.
        self.assertEqual(b["wall_tps"], 100.0)
        self.assertEqual(b["per_request_tps"], 16.0)  # mean(20, 12)
        self.assertEqual(b["min_latency_s"], 2.0)
        self.assertEqual(b["max_latency_s"], 5.0)
        self.assertEqual(b["scaling"], 5.0)  # 100 / 20
        self.assertEqual(b["tg_tps"], 25.0)  # legacy: 100 / 4.0 s window
        self.assertEqual(b["e2e_latency_s"], 1.0)
        self.assertEqual(b["avg_ttft_ms"], 750.0)
        self.assertEqual(b["pp_tps"], 200.0)
        self.assertEqual(b["prompt_length"], 1024)

    def test_wiring_single_error_leaves_scaling_none(self):
        batch = [self.BATCH_A, self.BATCH_B]
        state = {"n": 0}

        def fake_stream(upstream=None, model=None, prompt=None,
                        max_tokens=0, temperature=0.0):
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("boom")
            return batch[state["n"] - 2]

        run = self._run(fake_stream)
        self.assertEqual(run.status, "completed")
        self.assertIn("error", run.results[0])
        self.assertNotIn("wall_tps", run.results[0])

        b = run.batch_results[0]
        self.assertIsNone(b["scaling"])  # no usable single baseline
        self.assertEqual(b["wall_tps"], 100.0)

    def test_wiring_batch_error_recorded(self):
        state = {"n": 0}

        def fake_stream(upstream=None, model=None, prompt=None,
                        max_tokens=0, temperature=0.0):
            state["n"] += 1
            if state["n"] == 1:
                return self.SINGLE
            raise RuntimeError("boom")

        run = self._run(fake_stream)
        self.assertEqual(run.status, "completed")
        self.assertEqual(run.results[0]["wall_tps"], 20.0)

        entry = run.batch_results[0]
        self.assertEqual(entry["batch_size"], 2)
        self.assertIn("error", entry)
        self.assertNotIn("scaling", entry)


if __name__ == "__main__":
    unittest.main()