import time
import sqlite3
import unittest.mock as mock
import cohere
import llm_inspector

# Auto-initialize inspector
llm_inspector.auto()

# Mock response matching Cohere v2 shape
mock_response = mock.MagicMock()
mock_response.message.content = [
    mock.MagicMock(type='text', text='Paris is the capital of France.')
]
mock_response.message.tool_calls = None
mock_response.usage.tokens.input_tokens = 12
mock_response.usage.tokens.output_tokens = 8

with mock.patch('llm_inspector.patches.cohere_patch._real_chat', return_value=mock_response):
    client = cohere.ClientV2(api_key='fake')
    response = client.chat(
        model='command-r-plus',
        messages=[{'role': 'user', 'content': 'Capital of France?'}]
    )
    print('Response:', response.message.content[0].text)

from llm_inspector.storage import db_path
time.sleep(2)
conn = sqlite3.connect(str(db_path()))
row = conn.execute(
    'SELECT provider, model, prompt_tokens, completion_tokens, '
    'response_json, status FROM traces '
    'ORDER BY timestamp DESC LIMIT 1'
).fetchone()
conn.close()

print('Provider:', row[0])
print('Model:', row[1])
print('Prompt tokens:', row[2])
print('Completion tokens:', row[3])
print('Response JSON:', row[4])
print('Status:', row[5])

assert row[0] == 'cohere', f"Expected provider 'cohere', got {row[0]!r}"
assert row[5] == 'ok', f"Expected status 'ok', got {row[5]!r}"
assert row[4] is not None and "Paris" in row[4], f"Expected response_json containing 'Paris', got {row[4]!r}"
print('PASS')
