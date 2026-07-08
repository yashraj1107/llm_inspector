import os
import time
import sqlite3
import openai
from dotenv import load_dotenv
import llm_inspector

load_dotenv()
API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
if not API_KEY:
    raise RuntimeError("DEEPSEEK_API_KEY is not configured in .env or environment")

# Auto-initialize inspector
llm_inspector.auto()

# 1. Calls register_prompt("greeting", "Hello, how can I help?")
print("[1] Registering first greeting prompt...")
p1 = llm_inspector.register_prompt("greeting", "Hello, how can I help?")
assert p1["version"] == 1, f"Expected version 1, got {p1['version']}"
assert p1["text"] == "Hello, how can I help?"
prompt_id = p1["prompt_id"]
print("    PASS: version 1 created successfully.")

# 2. Calls register_prompt("greeting", "Hi! How can I assist you today?")
print("[2] Registering second version of greeting prompt...")
p2 = llm_inspector.register_prompt("greeting", "Hi! How can I assist you today?")
assert p2["version"] == 2, f"Expected version 2, got {p2['version']}"
assert p2["text"] == "Hi! How can I assist you today?"
assert p2["prompt_id"] == prompt_id, f"Expected same prompt_id, got {p2['prompt_id']}"
print("    PASS: version 2 created successfully, version 1 unchanged.")

# 3. Calls get_prompt("greeting") -> returns version 2
print("[3] Retrieving latest version...")
g_latest = llm_inspector.get_prompt("greeting")
assert g_latest["version"] == 2, f"Expected version 2, got {g_latest['version']}"
assert g_latest["text"] == "Hi! How can I assist you today?"
print("    PASS: get_prompt('greeting') returns latest version (v2).")

# 4. Calls get_prompt("greeting", version=1) -> returns version 1
print("[4] Retrieving specific version (v1)...")
g_v1 = llm_inspector.get_prompt("greeting", version=1)
assert g_v1["version"] == 1, f"Expected version 1, got {g_v1['version']}"
assert g_v1["text"] == "Hello, how can I help?"
print("    PASS: get_prompt('greeting', version=1) returns v1.")

# 5. Makes a REAL DeepSeek call with active prompt set (from step 3, get_prompt set it to v2)
print("[5] Making real DeepSeek call with active prompt context set...")
client = openai.OpenAI(
    api_key=API_KEY,
    base_url="https://api.deepseek.com",
)

# Crucial: get_prompt("greeting") sets the active prompt context
prompt = llm_inspector.get_prompt("greeting")

response = client.chat.completions.create(
    model="deepseek-chat",
    messages=[{"role": "user", "content": prompt["text"]}],
    max_tokens=10,
    temperature=0
)
print("    Response:", response.choices[0].message.content)

# Sleep 2 seconds to let the worker flush
print("    Sleeping 2 seconds for worker flush...")
time.sleep(2)

# Query traces.db
from llm_inspector.storage import db_path
conn = sqlite3.connect(str(db_path()))
row = conn.execute(
    'SELECT prompt_id, prompt_version, model FROM traces '
    'ORDER BY timestamp DESC LIMIT 1'
).fetchone()

print("    DB row:", row)
assert row[0] == prompt_id, f"Expected prompt_id {prompt_id}, got {row[0]}"
assert row[1] == 2, f"Expected prompt_version 2, got {row[1]}"
print("    PASS: DB trace correctly tagged with prompt_id and prompt_version=2.")

# 6. Makes another LLM call WITHOUT setting a prompt
print("[6] Making another call without setting prompt to check one-shot clearing...")
# Ensure we don't call get_prompt
response2 = client.chat.completions.create(
    model="deepseek-chat",
    messages=[{"role": "user", "content": "Tell me a joke"}],
    max_tokens=10,
    temperature=0
)
print("    Response 2:", response2.choices[0].message.content)

print("    Sleeping 2 seconds for worker flush...")
time.sleep(2)

row2 = conn.execute(
    'SELECT prompt_id, prompt_version, model FROM traces '
    'ORDER BY timestamp DESC LIMIT 1'
).fetchone()

print("    DB row 2:", row2)
assert row2[0] is None, f"Expected prompt_id is None (NULL), got {row2[0]}"
assert row2[1] is None, f"Expected prompt_version is None (NULL), got {row2[1]}"
print("    PASS: prompt_id and prompt_version are NULL on second call (one-shot clearing works).")

# 7. Calls get_prompt_versions("greeting") and confirms 2 versions returned in order
print("[7] Verifying prompt versions listing order...")
versions = llm_inspector.get_prompt_versions("greeting")
assert len(versions) == 2, f"Expected 2 versions, got {len(versions)}"
assert versions[0]["version"] == 1
assert versions[1]["version"] == 2
print("    PASS: 2 versions returned oldest first.")

# 8. Tests ValueError is raised for get_prompt("nonexistent")
print("[8] Verifying get_prompt raises ValueError for nonexistent prompts...")
try:
    llm_inspector.get_prompt("nonexistent")
    assert False, "Expected ValueError to be raised"
except ValueError as e:
    print("    ValueError (expected):", e)
    print("    PASS: ValueError raised successfully.")

conn.close()
print("\nALL 8 TESTS PASSED SUCCESSFULLY!")
