"""
Caller-side overhead benchmark for llm_inspector.

Measures per-call latency (mean, p50, p99 in microseconds) across:
1. Unpatched mocked OpenAI call (10,000 calls, no network)
2. Patched mocked OpenAI call with worker active (10,000 calls)
3. Patched mocked OpenAI call when the in-memory queue is full

Run:
    python benchmarks/overhead.py
"""

import argparse
import contextlib
import io
import statistics
import sys
import tempfile
import time
import types
from pathlib import Path

# Ensure repo root is importable when invoked as `python benchmarks/overhead.py`
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int((pct / 100.0) * (len(sorted_vals) - 1))))
    return sorted_vals[idx]


def _summarize(samples_us: list[float]) -> dict[str, float]:
    ordered = sorted(samples_us)
    return {
        "n": len(ordered),
        "mean_us": statistics.fmean(ordered),
        "p50_us": _percentile(ordered, 50),
        "p99_us": _percentile(ordered, 99),
    }


def _install_mocked_openai():
    """Install a minimal fast mocked OpenAI Completions class (no network)."""
    fake_resp = types.SimpleNamespace(
        choices=[
            types.SimpleNamespace(
                message=types.SimpleNamespace(content="ok", tool_calls=None, function_call=None)
            )
        ],
        usage=types.SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )

    openai_mod = types.ModuleType("openai")
    res_mod = types.ModuleType("openai.resources")
    chat_mod = types.ModuleType("openai.resources.chat")
    comp_mod = types.ModuleType("openai.resources.chat.completions")

    class Completions:
        def __init__(self):
            self._client = types.SimpleNamespace(base_url="https://api.openai.com/v1")

        def create(self, *args, **kwargs):
            return fake_resp

    class AsyncCompletions:
        def __init__(self):
            self._client = types.SimpleNamespace(base_url="https://api.openai.com/v1")

        async def create(self, *args, **kwargs):
            return fake_resp

    comp_mod.Completions = Completions
    comp_mod.AsyncCompletions = AsyncCompletions

    sys.modules["openai"] = openai_mod
    sys.modules["openai.resources"] = res_mod
    sys.modules["openai.resources.chat"] = chat_mod
    sys.modules["openai.resources.chat.completions"] = comp_mod
    return Completions


def _bench_calls(client, n_calls: int) -> list[float]:
    kwargs = {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "Hello benchmark"}],
    }
    # Warm up
    for _ in range(min(50, n_calls)):
        client.create(**kwargs)

    samples_us: list[float] = []
    for _ in range(n_calls):
        t0 = time.perf_counter_ns()
        client.create(**kwargs)
        t1 = time.perf_counter_ns()
        samples_us.append((t1 - t0) / 1000.0)
    return samples_us


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark llm_inspector caller-side overhead.")
    parser.add_argument("--calls", type=int, default=10_000, help="Calls for unpatched/patched runs (default: 10000)")
    parser.add_argument(
        "--full-calls",
        type=int,
        default=50,
        help="Calls for queue-full run (each call blocks up to _PUT_TIMEOUT=0.1s; default: 50)",
    )
    args = parser.parse_args()

    Completions = _install_mocked_openai()
    client = Completions()

    # 1. Unpatched baseline
    unpatched_stats = _summarize(_bench_calls(client, args.calls))

    with tempfile.TemporaryDirectory(prefix="llm_inspector_bench_") as tmp_dir:
        db_file = Path(tmp_dir) / "bench.db"

        import llm_inspector
        from llm_inspector import queue_worker
        import llm_inspector.patches.openai_patch as op

        llm_inspector.configure(db_path=db_file)
        op._patched = False
        llm_inspector.auto()

        # 2. Patched with worker active
        patched_stats = _summarize(_bench_calls(client, args.calls))
        llm_inspector.flush(timeout=10.0)

        # 3. Patched when queue is full (stop worker and saturate _event_queue)
        queue_worker.reset_worker()
        dummy_evt = {
            "id": "fill",
            "timestamp": 0,
            "provider": "openai",
            "model": "gpt-4o-mini",
            "request_json": "{}",
            "status": "ok",
        }
        while not queue_worker._event_queue.full():
            queue_worker._event_queue.put_nowait(dummy_evt)

        with contextlib.redirect_stderr(io.StringIO()):
            # Avoid 50 * 0.1s extra warmup waste: measure directly
            samples_full_us: list[float] = []
            kwargs = {
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "Hello queue full"}],
            }
            for _ in range(args.full_calls):
                t0 = time.perf_counter_ns()
                client.create(**kwargs)
                t1 = time.perf_counter_ns()
                samples_full_us.append((t1 - t0) / 1000.0)
        full_stats = _summarize(samples_full_us)

        queue_worker.reset_worker()

    print("=== llm_inspector Caller-Side Overhead Benchmark ===")
    print(
        f"Unpatched ({unpatched_stats['n']} calls): "
        f"mean={unpatched_stats['mean_us']:.2f} us  "
        f"p50={unpatched_stats['p50_us']:.2f} us  "
        f"p99={unpatched_stats['p99_us']:.2f} us"
    )
    print(
        f"Patched   ({patched_stats['n']} calls): "
        f"mean={patched_stats['mean_us']:.2f} us  "
        f"p50={patched_stats['p50_us']:.2f} us  "
        f"p99={patched_stats['p99_us']:.2f} us"
    )
    print(
        f"Overhead  (patched - unpatched): "
        f"mean=+{patched_stats['mean_us'] - unpatched_stats['mean_us']:.2f} us  "
        f"p50=+{patched_stats['p50_us'] - unpatched_stats['p50_us']:.2f} us  "
        f"p99=+{patched_stats['p99_us'] - unpatched_stats['p99_us']:.2f} us"
    )
    print(
        f"QueueFull ({full_stats['n']} calls, _PUT_TIMEOUT=0.1s): "
        f"mean={full_stats['mean_us']:.2f} us  "
        f"p50={full_stats['p50_us']:.2f} us  "
        f"p99={full_stats['p99_us']:.2f} us"
    )


if __name__ == "__main__":
    main()
