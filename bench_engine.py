"""Benchmark engine for Inference Cockpit.

Implements oMLX-style benchmark methodology:
- Multiple prompt lengths (1024 to 200000 tokens)
- Batch testing (2, 4, 8 concurrent)
- Proper TTFT, TPOT, gen_tps, pp_tps metrics
- UUID prefix to prevent cache hits
- Warmup phase
- Context profiles (code, novel)

Measures via streaming from Splash's /v1/chat/completions endpoint.
"""

import json
import os
import time
import uuid
import threading
import urllib.request
import urllib.error
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Callable
from enum import Enum

# Valid prompt lengths for single request tests
VALID_PROMPT_LENGTHS = [1024, 4096, 8192, 16384, 32768, 65536, 131072, 200000]

# Default token generation length
DEFAULT_GENERATION_LENGTH = 128

# Valid batch sizes for continuous batching tests
VALID_BATCH_SIZES = [2, 4, 8]

# Below this, decode span is mostly back-to-back emission bursts
_MIN_TG_TOKENS = 16

# Module-level storage for active benchmark runs
_benchmark_runs: dict[str, "BenchmarkRun"] = {}
_runs_lock = threading.Lock()


class BenchmarkContextProfile(Enum):
    """Stable identifiers for the bundled throughput-benchmark corpora."""
    CODE_PYTHON = "code_python"
    NOVEL_EN = "novel_en"


class BenchmarkWarmupMode(Enum):
    """How much of the local inference path to compile before measurement."""
    QUICK = "quick"
    ANE_2048 = "ane_2048"


@dataclass(frozen=True)
class BenchmarkCorpusSpec:
    """Metadata needed to build prompts."""
    filename: str
    label: str
    chars_per_token: float
    start_marker: Optional[str] = None


BENCHMARK_CONTEXT_PROFILES: dict[BenchmarkContextProfile, BenchmarkCorpusSpec] = {
    BenchmarkContextProfile.CODE_PYTHON: BenchmarkCorpusSpec(
        "code_python.txt", "Code (Python)", 4.0
    ),
    BenchmarkContextProfile.NOVEL_EN: BenchmarkCorpusSpec(
        "novel_en.txt", "Novel (English)", 4.0, "Call me Ishmael."
    ),
}


def _warmup_prompt_tokens(mode: BenchmarkWarmupMode) -> int:
    """Return prompt length needed to execute the selected prefill warm-up."""
    return 2049 if mode is BenchmarkWarmupMode.ANE_2048 else 32


def _load_bench_corpus(profile: BenchmarkContextProfile) -> str:
    """Load a benchmark corpus file."""
    spec = BENCHMARK_CONTEXT_PROFILES[profile]
    corpus_dir = Path(__file__).parent / "bench_corpora"
    path = corpus_dir / spec.filename
    corpus = path.read_text(encoding="utf-8")
    if spec.start_marker:
        start = corpus.find(spec.start_marker)
        if start >= 0:
            corpus = corpus[start:]
    if not corpus:
        raise RuntimeError(f"Benchmark corpus at {path} is empty")
    return corpus


def _generate_prompt(
    target_tokens: int,
    context_profile: BenchmarkContextProfile = BenchmarkContextProfile.CODE_PYTHON,
) -> str:
    """Generate an approximately target_tokens-long prompt.

    Uses a unique UUID prefix so prefix caches cannot skew results.
    Returns text prompt (no tokenizer available in stdlib-only mode).
    """
    unique_prefix = f"BENCH-{uuid.uuid4().hex} "
    spec = BENCHMARK_CONTEXT_PROFILES[context_profile]
    corpus = _load_bench_corpus(context_profile)
    
    target_chars = max(
        0,
        round(target_tokens * spec.chars_per_token) - len(unique_prefix),
    )
    repeats = (target_chars + len(corpus) - 1) // len(corpus) if corpus else 1
    return unique_prefix + (corpus * repeats)[:target_chars]


def _compute_single_metrics(
    prompt_tokens: int,
    completion_tokens: int,
    start_time: float,
    first_token_time: float,
    end_time: float,
) -> dict:
    """Compute all metrics for a single request benchmark."""
    ttft_s = first_token_time - start_time
    gen_duration = end_time - first_token_time
    e2e_duration = end_time - start_time

    ttft_ms = ttft_s * 1000
    
    if completion_tokens >= _MIN_TG_TOKENS and gen_duration > 0:
        tpot_ms = (gen_duration / (completion_tokens - 1)) * 1000
        gen_tps = completion_tokens / gen_duration
    else:
        tpot_ms = None
        gen_tps = None
    
    # Prefill time is approximately TTFT (first token delay includes prefill)
    processing_tps = prompt_tokens / max(ttft_s, 1e-9) if ttft_s > 0 else None
    total_throughput = (prompt_tokens + completion_tokens) / max(e2e_duration, 1e-9)

    return {
        "ttft_ms": round(ttft_ms, 1),
        "tpot_ms": round(tpot_ms, 2) if tpot_ms is not None else None,
        "gen_tps": round(gen_tps, 1) if gen_tps is not None else None,
        "pp_tps": round(processing_tps, 1) if processing_tps is not None else None,
        "e2e_latency_s": round(e2e_duration, 3),
        "total_throughput": round(total_throughput, 1),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }


@dataclass
class BenchmarkRun:
    """Tracks the state of a running benchmark."""
    bench_id: str
    status: str = "pending"  # pending, running, completed, cancelled, error
    progress: int = 0
    total_tests: int = 0
    current_test: str = ""
    events: list = field(default_factory=list)
    results: list = field(default_factory=list)
    batch_results: list = field(default_factory=list)
    error_message: str = ""
    config: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _done_event: threading.Event = field(default_factory=threading.Event)


def create_run(config: dict) -> BenchmarkRun:
    """Create and register a new benchmark run."""
    bench_id = f"bench-{uuid.uuid4().hex[:12]}"
    run = BenchmarkRun(bench_id=bench_id, config=config)
    
    # Calculate total tests
    prompt_lengths = config.get("prompt_lengths", [])
    batch_sizes = config.get("batch_sizes", [])
    run.total_tests = len(prompt_lengths) + len(batch_sizes)
    
    with _runs_lock:
        _benchmark_runs[bench_id] = run
    return run


def get_run(bench_id: str) -> Optional[BenchmarkRun]:
    """Get a benchmark run by ID."""
    with _runs_lock:
        return _benchmark_runs.get(bench_id)


def get_active_run() -> Optional[BenchmarkRun]:
    """Return the currently-running benchmark, if any."""
    with _runs_lock:
        for run in _benchmark_runs.values():
            if run.status == "running":
                return run
    return None


def cleanup_old_runs(max_runs: int = 10) -> None:
    """Remove old completed runs to prevent memory leaks."""
    with _runs_lock:
        completed = [
            (bid, r)
            for bid, r in _benchmark_runs.items()
            if r.status in ("completed", "cancelled", "error")
        ]
        if len(completed) > max_runs:
            for bid, _ in completed[:-max_runs]:
                del _benchmark_runs[bid]


def _stream_completion(
    upstream: str,
    model: str,
    prompt: str,
    max_tokens: int,
    temperature: float = 0.0,
) -> dict:
    """Stream a completion from the server and measure timing.
    
    Returns dict with timing metrics and token counts.
    """
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    
    req = urllib.request.Request(
        f"{upstream}/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    
    start_time = time.perf_counter()
    first_token_time = None
    completion_tokens = 0
    prompt_tokens = 0
    
    try:
        with urllib.request.urlopen(req, timeout=300) as response:
            for line in response:
                line = line.decode("utf-8").strip()
                if not line.startswith("data: "):
                    continue
                data_str = line[6:]
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                    choices = chunk.get("choices", [])
                    if choices:
                        delta = choices[0].get("delta", {})
                        content = delta.get("content", "")
                        if content and first_token_time is None:
                            first_token_time = time.perf_counter()
                        if content:
                            completion_tokens += 1  # Approximate: 1 chunk ~= 1 token
                    
                    # Get usage if available
                    usage = chunk.get("usage")
                    if usage:
                        prompt_tokens = usage.get("prompt_tokens", 0)
                        completion_tokens = usage.get("completion_tokens", completion_tokens)
                except json.JSONDecodeError:
                    continue
    except urllib.error.URLError as e:
        raise RuntimeError(f"Request failed: {e}")
    
    end_time = time.perf_counter()
    
    if first_token_time is None:
        first_token_time = end_time
    
    # If we didn't get usage, estimate prompt tokens from prompt length
    if prompt_tokens == 0:
        # Rough estimate: ~4 chars per token
        prompt_tokens = len(prompt) // 4
    
    return {
        "start_time": start_time,
        "first_token_time": first_token_time,
        "end_time": end_time,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }


def _run_single_test(
    upstream: str,
    model: str,
    prompt_length: int,
    generation_length: int,
    context_profile: BenchmarkContextProfile,
) -> dict:
    """Run a single request benchmark test and return metrics."""
    prompt = _generate_prompt(prompt_length, context_profile)
    
    result = _stream_completion(
        upstream=upstream,
        model=model,
        prompt=prompt,
        max_tokens=generation_length,
    )
    
    metrics = _compute_single_metrics(
        prompt_tokens=result["prompt_tokens"],
        completion_tokens=result["completion_tokens"],
        start_time=result["start_time"],
        first_token_time=result["first_token_time"],
        end_time=result["end_time"],
    )
    
    metrics["prompt_length"] = prompt_length
    metrics["generation_length"] = generation_length
    
    return metrics


def _run_batch_test(
    upstream: str,
    model: str,
    prompt_length: int,
    generation_length: int,
    batch_size: int,
    context_profile: BenchmarkContextProfile,
) -> dict:
    """Run a batch benchmark test with concurrent requests."""
    import concurrent.futures
    
    prompts = [
        _generate_prompt(prompt_length, context_profile)
        for _ in range(batch_size)
    ]
    
    start_time = time.perf_counter()
    results = []
    
    # Submit all requests concurrently
    with concurrent.futures.ThreadPoolExecutor(max_workers=batch_size) as executor:
        futures = []
        for prompt in prompts:
            future = executor.submit(
                _stream_completion,
                upstream=upstream,
                model=model,
                prompt=prompt,
                max_tokens=generation_length,
            )
            futures.append(future)
        
        # Wait for all to complete
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())
    
    end_time = time.perf_counter()
    
    # Aggregate metrics
    total_prompt_tokens = sum(r["prompt_tokens"] for r in results)
    total_completion_tokens = sum(r["completion_tokens"] for r in results)
    
    # Find when all requests started generating (first token across all)
    first_token_times = [r["first_token_time"] for r in results]
    all_prefill_done = max(first_token_times) if first_token_times else start_time
    
    # Generation window: from last prefill done to last completion
    gen_window_start = all_prefill_done
    gen_window_end = max(r["end_time"] for r in results)
    gen_window_time = gen_window_end - gen_window_start
    
    # Calculate aggregate metrics
    e2e_duration = end_time - start_time
    avg_ttft_ms = (
        sum((r["first_token_time"] - r["start_time"]) * 1000 for r in results) / len(results)
        if results else 0
    )
    
    pp_tps = total_prompt_tokens / max(all_prefill_done - start_time, 1e-9)
    tg_tps = total_completion_tokens / max(gen_window_time, 1e-9) if gen_window_time > 0 else None
    
    return {
        "prompt_length": prompt_length,
        "generation_length": generation_length,
        "batch_size": batch_size,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "pp_tps": round(pp_tps, 1),
        "tg_tps": round(tg_tps, 1) if tg_tps else None,
        "avg_ttft_ms": round(avg_ttft_ms, 1),
        "e2e_latency_s": round(e2e_duration, 3),
        "total_throughput": round((total_prompt_tokens + total_completion_tokens) / max(e2e_duration, 1e-9), 1),
    }


def _run_warmup(
    upstream: str,
    model: str,
    warmup_mode: BenchmarkWarmupMode,
    context_profile: BenchmarkContextProfile,
) -> None:
    """Run warmup request to compile kernels."""
    warmup_tokens = _warmup_prompt_tokens(warmup_mode)
    prompt = _generate_prompt(warmup_tokens, context_profile)
    
    try:
        _stream_completion(
            upstream=upstream,
            model=model,
            prompt=prompt,
            max_tokens=8,  # Just generate a few tokens
        )
    except Exception:
        pass  # Ignore warmup errors


def run_benchmark(bench_id: str, upstream: str, model: str) -> None:
    """Run the benchmark in a background thread.
    
    This is the main entry point for running benchmarks.
    """
    run = get_run(bench_id)
    if not run:
        return
    
    run.status = "running"
    run.progress = 0
    
    config = run.config
    prompt_lengths = config.get("prompt_lengths", [1024])
    generation_length = config.get("generation_length", DEFAULT_GENERATION_LENGTH)
    batch_sizes = config.get("batch_sizes", [])
    context_profile = BenchmarkContextProfile(config.get("context_profile", "code_python"))
    warmup_mode = BenchmarkWarmupMode(config.get("warmup_mode", "quick"))
    
    try:
        # Warmup
        _run_warmup(upstream, model, warmup_mode, context_profile)
        
        # Single request tests
        total_tests = len(prompt_lengths) + len(batch_sizes)
        for i, prompt_length in enumerate(prompt_lengths):
            run.current_test = f"PP{prompt_length} (single)"
            run.progress = i + 1
            
            try:
                result = _run_single_test(
                    upstream=upstream,
                    model=model,
                    prompt_length=prompt_length,
                    generation_length=generation_length,
                    context_profile=context_profile,
                )
                with run._lock:
                    run.results.append(result)
            except Exception as e:
                with run._lock:
                    run.results.append({
                        "prompt_length": prompt_length,
                        "error": str(e),
                    })
        
        # Batch tests
        base_idx = len(prompt_lengths)
        for i, batch_size in enumerate(batch_sizes):
            run.current_test = f"Batch {batch_size}"
            run.progress = base_idx + i + 1
            
            try:
                result = _run_batch_test(
                    upstream=upstream,
                    model=model,
                    prompt_length=prompt_lengths[0] if prompt_lengths else 1024,
                    generation_length=generation_length,
                    batch_size=batch_size,
                    context_profile=context_profile,
                )
                with run._lock:
                    run.batch_results.append(result)
            except Exception as e:
                with run._lock:
                    run.batch_results.append({
                        "batch_size": batch_size,
                        "error": str(e),
                    })
        
        run.status = "completed"
        run.current_test = ""
        
    except Exception as e:
        run.status = "error"
        run.error_message = str(e)
    finally:
        run._done_event.set()


def start_benchmark(config: dict, upstream: str, model: str) -> str:
    """Start a benchmark run and return the bench_id."""
    run = create_run(config)
    
    thread = threading.Thread(
        target=run_benchmark,
        args=(run.bench_id, upstream, model),
        daemon=True,
    )
    thread.start()
    
    return run.bench_id