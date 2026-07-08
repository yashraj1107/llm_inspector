import unittest.mock as mock
import json
import llm_inspector

# Auto-initialize inspector
llm_inspector.auto()

# Mock boto3 client
mock_client = mock.MagicMock()
mock_client.converse.return_value = {
    'output': {
        'message': {
            'content': [{'type': 'text', 'text': 'London is the capital.'}]
        }
    },
    'usage': {
        'inputTokens': 10,
        'outputTokens': 5
    },
    'stopReason': 'end_turn'
}

wrapped = llm_inspector.wrap_bedrock(mock_client)
response = wrapped.converse(
    modelId='anthropic.claude-3-5-sonnet-20241022-v2:0',
    messages=[{
        'role': 'user',
        'content': [{'type': 'text', 'text': 'Capital of UK?'}]
    }]
)
print('Response:', response['output']['message']['content'][0]['text'])

import time, sqlite3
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

assert row[0] == 'bedrock', f"Expected provider 'bedrock', got {row[0]!r}"
assert row[1] == 'anthropic.claude-3-5-sonnet-20241022-v2:0', f"Expected model 'anthropic.claude-3-5-sonnet-20241022-v2:0', got {row[1]!r}"
assert row[2] == 10, f"Expected prompt tokens 10, got {row[2]!r}"
assert row[3] == 5, f"Expected completion tokens 5, got {row[3]!r}"
assert row[4] is not None and "London" in row[4], f"Expected response_json containing 'London', got {row[4]!r}"
assert row[5] == 'ok', f"Expected status 'ok', got {row[5]!r}"
print('PASS')
