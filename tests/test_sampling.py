import os
import time
import pytest
from dotenv import load_dotenv

import llm_inspector
from llm_inspector.config import configure, should_capture, get
from llm_inspector.storage import get_connection

load_dotenv()
llm_inspector.auto()

def get_trace_count() -> int:
    conn = get_connection()
    try:
        count = conn.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
        return count
    finally:
        conn.close()

def test_sampling_pipeline():
    print("\n--- STARTING CONFIGURABLE CAPTURE SAMPLING VERIFICATION ---")

    # 1. Tests should_capture() with sample_rate=1.0:
    print("\n[1] Verifying should_capture() with sample_rate=1.0...")
    configure(sample_rate=1.0)
    results_1 = [should_capture(status="ok") for _ in range(100)]
    assert all(results_1)
    print("    PASS: 100% of calls captured when sample_rate = 1.0.")

    # 2. Tests should_capture() with sample_rate=0.0:
    print("\n[2] Verifying should_capture() with sample_rate=0.0...")
    configure(sample_rate=0.0)
    results_2 = [should_capture(status="ok") for _ in range(100)]
    assert not any(results_2)
    print("    PASS: 0% of calls captured when sample_rate = 0.0.")

    # 3. Tests should_capture() with sample_rate=0.5:
    print("\n[3] Verifying should_capture() with sample_rate=0.5...")
    configure(sample_rate=0.5)
    results_3 = [should_capture(status="ok") for _ in range(1000)]
    capture_count = sum(results_3)
    rate = capture_count / 1000.0
    print(f"    Actual capture rate: {rate * 100:.1f}% (capture count: {capture_count}/1000)")
    assert 0.40 <= rate <= 0.60
    print("    PASS: Probabilistic capture rate is roughly 50% (40-60% range).")

    # 4. Tests error_sample_rate override:
    print("\n[4] Verifying error_sample_rate override...")
    configure(sample_rate=0.0, error_sample_rate=1.0)
    results_ok = [should_capture(status="ok") for _ in range(100)]
    results_err = [should_capture(status="error") for _ in range(100)]
    assert not any(results_ok)
    assert all(results_err)
    print("    PASS: Successful calls are suppressed (0% captured), errors are captured (100% captured).")

    # 5. Tests invalid rate clamping:
    print("\n[5] Verifying invalid rate clamping...")
    configure(sample_rate=2.0)
    assert all(should_capture(status="ok") for _ in range(100))
    configure(sample_rate=-1.0)
    assert not any(should_capture(status="ok") for _ in range(100))
    print("    PASS: Clamping ensures rate behaves correctly even with invalid inputs.")

    # 6. Tests real end-to-end sampling with a REAL DeepSeek call (if API key set)
    print("\n[6] Verifying end-to-end sampling with a real DeepSeek call...")
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        print("    [SKIP] DEEPSEEK_API_KEY not configured. Skipping real endpoint call check.")
    else:
        import openai
        client = openai.OpenAI(
            api_key=api_key,
            base_url="https://api.deepseek.com",
        )
        
        # A. Sample rate = 0.0 -> no trace enqueued
        print("    A. Testing with sample_rate = 0.0...")
        configure(sample_rate=0.0)
        count_before = get_trace_count()
        
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": "hello"}],
            max_tokens=5
        )
        print("       Real DeepSeek API call made.")
        time.sleep(2)
        count_after = get_trace_count()
        print(f"       Trace count before: {count_before}, after: {count_after}")
        assert count_after == count_before
        print("       PASS: Trace was not written to DB.")

        # B. Sample rate = 1.0 -> trace enqueued
        print("    B. Testing with sample_rate = 1.0...")
        configure(sample_rate=1.0)
        count_before2 = get_trace_count()
        
        response2 = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": "say test"}],
            max_tokens=5
        )
        print("       Real DeepSeek API call made.")
        time.sleep(2.5)  # Allow worker to flush batch
        count_after2 = get_trace_count()
        print(f"       Trace count before: {count_before2}, after: {count_after2}")
        assert count_after2 == count_before2 + 1
        print("       PASS: Trace was written to DB successfully.")

    print("\nALL CAPTURE SAMPLING TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_sampling_pipeline()
