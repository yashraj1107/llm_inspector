import os
import time
import pytest
from dotenv import load_dotenv

import llm_inspector
from llm_inspector.config import configure, _config
from llm_inspector.redaction import redact_text, redact_event
from llm_inspector.storage import get_connection

load_dotenv()
llm_inspector.auto()

def test_redaction_pipeline():
    print("\n--- STARTING CONFIGURABLE PII & SECRETS REDACTION VERIFICATION ---")

    # 1. Tests redact_text() with email pattern
    print("\n[1] Verifying redact_text() with email pattern...")
    _config.clear()
    configure(redact_emails=True)
    text = "Contact us at user@example.com for help"
    redacted, was_redacted = redact_text(text)
    print(f"    Input:  {text}")
    print(f"    Output: {redacted}")
    assert "[REDACTED]" in redacted
    assert "user@example.com" not in redacted
    assert was_redacted is True
    print("    PASS: Emails are redacted when redact_emails=True.")

    # 2. Tests redact_text() with no active patterns
    print("\n[2] Verifying redact_text() with no active patterns...")
    _config.clear()
    text = "Contact us at user@example.com for help"
    redacted, was_redacted = redact_text(text)
    print(f"    Input:  {text}")
    print(f"    Output: {redacted}")
    assert redacted == text
    assert was_redacted is False
    print("    PASS: Text is unchanged when no patterns are active.")

    # 3. Tests redact_text() with credit card pattern
    print("\n[3] Verifying redact_text() with credit card pattern...")
    _config.clear()
    configure(redact_credit_cards=True)
    text = "Card number: 4111-1111-1111-1111 processed"
    redacted, was_redacted = redact_text(text)
    print(f"    Input:  {text}")
    print(f"    Output: {redacted}")
    assert "[REDACTED]" in redacted
    assert "4111-1111-1111-1111" not in redacted
    assert was_redacted is True
    print("    PASS: Credit cards are redacted when redact_credit_cards=True.")

    # 4. Tests redact_text() with api_key pattern
    print("\n[4] Verifying redact_text() with api_key pattern...")
    _config.clear()
    configure(redact_api_keys=True)
    text = "Using key sk-abcdefghijklmnopqrstuvwxyz12345"
    redacted, was_redacted = redact_text(text)
    print(f"    Input:  {text}")
    print(f"    Output: {redacted}")
    assert "[REDACTED]" in redacted
    assert "sk-abcdefghijklmnopqrstuvwxyz12345" not in redacted
    assert was_redacted is True
    print("    PASS: API keys are redacted when redact_api_keys=True.")

    # 5. Tests custom_redact_patterns
    print("\n[5] Verifying redact_text() with custom_redact_patterns...")
    _config.clear()
    configure(custom_redact_patterns=[r"ORDER-\d{6}"])
    text = "Your order ORDER-123456 has shipped"
    redacted, was_redacted = redact_text(text)
    print(f"    Input:  {text}")
    print(f"    Output: {redacted}")
    assert "[REDACTED]" in redacted
    assert "ORDER-123456" not in redacted
    assert was_redacted is True
    print("    PASS: Custom regex patterns are matched and redacted.")

    # 6. Tests redact_event()
    print("\n[6] Verifying redact_event() with a mock event dict...")
    _config.clear()
    configure(redact_emails=True)
    event = {
        "request_json": '{"prompt": "My email is user@example.com"}',
        "response_json": '{"choices": [{"message": "Email is user@example.com"}]}'
    }
    redacted_evt = redact_event(event)
    print(f"    Redacted event: {redacted_evt}")
    assert "user@example.com" not in redacted_evt["request_json"]
    assert "user@example.com" not in redacted_evt["response_json"]
    assert "[REDACTED]" in redacted_evt["request_json"]
    assert "[REDACTED]" in redacted_evt["response_json"]
    assert redacted_evt["redacted"] == 1
    print("    PASS: Events are correctly flagged and scrubbed.")

    # 7. Tests end-to-end with a REAL DeepSeek call (if API key set)
    print("\n[7] Verifying end-to-end redaction with a real DeepSeek call...")
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        print("    [SKIP] DEEPSEEK_API_KEY not configured. Skipping real endpoint call check.")
    else:
        _config.clear()
        configure(redact_emails=True)
        
        import openai
        client = openai.OpenAI(
            api_key=api_key,
            base_url="https://api.deepseek.com",
        )
        
        print("       Making call with test@example.com in user message...")
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": "My email is test@example.com, help me"}],
            max_tokens=5
        )
        time.sleep(2.5) # Wait for worker thread to flush
        
        # Check DB
        conn = get_connection()
        try:
            row = conn.execute("SELECT request_json, redacted FROM traces ORDER BY timestamp DESC LIMIT 1").fetchone()
            assert row is not None
            req_json, redacted_flag = row[0], row[1]
            print(f"       DB row request_json: {req_json}")
            print(f"       DB row redacted:     {redacted_flag}")
            assert "[REDACTED]" in req_json
            assert "test@example.com" not in req_json
            assert redacted_flag == 1
            print("       PASS: DB record was stored redacted before hitting disk.")
        finally:
            conn.close()

    # 8. Tests invalid regex in custom_redact_patterns does not crash
    print("\n[8] Verifying invalid regex in custom_redact_patterns...")
    _config.clear()
    configure(custom_redact_patterns=["[invalid"])
    try:
        redacted, was_redacted = redact_text("some normal text")
        print(f"    Output: {redacted}")
        assert redacted == "some normal text"
        assert was_redacted is False
        print("    PASS: Invalid regex parsed safely without crash.")
    except Exception as e:
        pytest.fail(f"Invalid regex crashed: {e}")

    print("\nALL PII REDACTION TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_redaction_pipeline()
