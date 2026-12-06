# llm_inspector

`llm_inspector` is a zero-config, local observability dashboard for LLM API calls. It monkey-patches the OpenAI, Anthropic, and Google Generative AI SDKs to capture every request and response — model, latency, token counts, cost, prompt, completion — into a local SQLite database with no code changes beyond a two-line setup. A built-in web dashboard lets you browse traces, filter by provider/model/status, replay any call with a different model or edited prompt, diff responses across versions, and run multi-model comparisons side by side.

## Installation

```bash
pip install llm-inspector
```

Or install from source:

```bash
git clone https://github.com/yashraj1107/llm_inspector.git
cd llm_inspector
pip install -e ".[dev,all]"
```

Copy `.env.example` to `.env` and add your API keys:

```bash
OPENAI_API_KEY=sk-...
DEEPSEEK_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
GEMINI_API_KEY=AIza...
```

## Usage

Add two lines to the top of any script that uses an LLM SDK:

```python
import llm_inspector
llm_inspector.auto()   # patches SDKs + starts background writer

# everything below is unchanged — llm_inspector captures it automatically
import openai
client = openai.OpenAI()
response = client.chat.completions.create(
    model="gpt-4o",
    messages=[{"role": "user", "content": "Hello!"}],
)
```

`auto()` is **idempotent** — safe to call multiple times, from any import order.

## Features

- **SDK Auto-Patching**: Captures model names, inputs, outputs, latency, tokens, and cost automatically for OpenAI, Anthropic, Gemini, and Cohere.
- **Asynchronous Client Support**: Native async support for `AsyncOpenAI` and `AsyncAnthropic` async completions and streaming calls, preserving active span nesting context across await boundaries.
- **AWS Bedrock Interception**: Dedicated client wrapping utility `wrap_bedrock(client)` to hook converse calls on dynamic boto3 BedrockRuntime instances.
- **Custom Provider Detection**: Automatically detects specific providers (`groq`, `mistral`, `perplexity`, `together`, `openrouter`, `fireworks`, `ollama`, `azure_openai`) based on SDK `base_url` patterns.
- **Plain-Text Prompt Management**: Register named, versioned prompt texts, retrieve them, and automatically tag subsequent LLM calls with their ID and version in a one-shot context.
- **Span Context & Nesting**: Build hierarchy chains manually using the `llm_inspector.span()` context manager/decorator (supports both synchronous and asynchronous contexts, including `asyncio.gather` and `asyncio.create_task`) to group multiple LLM calls under a parent span. Note: Python `contextvars` do **not** propagate across thread boundaries (`threading.Thread`, `ThreadPoolExecutor.submit`, `loop.run_in_executor`) by default; use `llm_inspector.copy_context(fn)` or `llm_inspector.ContextThreadPoolExecutor` when offloading work to threads.
- **Auto-Linking**: Patched SDK calls made inside a `span()` block automatically resolve and link their `parent_trace_id` and `root_trace_id` without any extra developer code.
- **Tool Call Capture**: Parses and stores structured tool/function call definitions and outputs in a dedicated searchable column.
- **Streaming Time-to-First-Token (TTFT)**: Purely observational capture of token arrival latency (TTFT) for streaming OpenAI/DeepSeek completions.
- **Interactive Waterfall Timeline**: Visualizes nested trace timelines in the dashboard detail panel with relative horizontal bars and TTFT markers.
- **Tree vs. Flat Toggle**: Visualizes parent-child span/completion hierarchies inside the dashboard list panel.
- **Version Diffs & Replay**: Edits and replays prompts directly in the UI, diffing responses across versions.

## Configuration

You can configure `llm_inspector` using either environment variables or by explicitly passing credentials in your code.

### Pattern 1: Environment Variables (Default)
Set environment variables directly or place them in a `.env` file in your project root:
```bash
OPENAI_API_KEY=sk-...
DEEPSEEK_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
GEMINI_API_KEY=AIza...
```

### Pattern 2: Explicit Programmatic Config
For environments where environment variables aren't preferred (e.g. CI/CD, container orchestrators, or code-injected secrets), configure the API keys explicitly:
```python
import llm_inspector

llm_inspector.configure(
    openai_api_key="sk-...",
    deepseek_api_key="sk-...",
    anthropic_api_key="sk-ant-...",
    gemini_api_key="AIza...",
    azure_openai_api_key="...",
    azure_openai_endpoint="https://...",
    azure_openai_api_version="2024-02-01",
    cohere_api_key="...",
    bedrock_region="us-east-1",
)
llm_inspector.auto()
```

> [!NOTE]
> `configure()` only affects prompt replay execution and the dashboard's provider availability checks. It does not affect active trace capture, which automatically inherits the configuration of the SDK clients you initialize in your application code.

## Dashboard

```bash
llm-inspector ui        # opens http://127.0.0.1:8765
```

To bind to a non-loopback interface, a token is required:

```bash
llm-inspector ui --host 0.0.0.0 --generate-token
```

## Security & privacy

- **Local capture vs. outbound actions**: Trace capture and SQLite storage run locally with zero telemetry. However, interactive features (**Prompt Replay**, **Side-by-Side Compare**, **LLM-as-a-Judge evaluations**, and configured **Budget / Anomaly webhooks**) intentionally send data outbound using your configured API keys or webhook URLs.
- **Loopback by default**: `llm-inspector ui` binds to `127.0.0.1` by default, validates `Host` and same-origin headers, requires `Content-Type: application/json` on mutations, and enforces bearer/session token auth (`--token`, `--generate-token`, or `LLM_INSPECTOR_TOKEN`) whenever bound to a non-loopback `--host`.
- **Best-effort redaction**: Known API key prefixes, auth headers, and JWTs are redacted in the caller thread before queueing, though regex redaction is defense-in-depth rather than a strict DLP guarantee.
- **Database permissions**: On POSIX systems, `llm_inspector_data/` is restricted to `0700` and `traces.db` to `0600`. Traces are stored unencrypted on disk.

See [SECURITY.md](SECURITY.md) for vulnerability reporting and the full threat model.

## CLI Commands

| Command | Description |
|---|---|
| `llm-inspector ui` | Start the local dashboard server (default port 8765) |
| `llm-inspector list` | Print the last N traces to stdout |
| `llm-inspector show <id>` | Print full detail for a single trace |
| `llm-inspector clear` | Delete all traces from the local database |

## Provider Support

See [docs/SUPPORT_MATRIX.md](docs/SUPPORT_MATRIX.md) for the tested sync, async, streaming, tool-call, and error-capture matrix across every provider.

| Provider | Status |
|---|---|
| **OpenAI** (and any OpenAI-compatible endpoint) | ✅ Fully tested |
| **DeepSeek** (via OpenAI SDK with custom base URL) | ✅ Fully tested |
| **OpenAI-Compatible Providers** | ✅ Automatically detected (`groq`, `mistral`, `perplexity`, `together`, `openrouter`, `fireworks`, `ollama`) |
| **Azure OpenAI** | ✅ Fully tested |
| **Anthropic** | ✅ Fully tested |
| **Google Gemini** | ✅ Fully tested |
| **Cohere** | ✅ Fully tested |
| **AWS Bedrock (Converse API)** | ✅ Fully tested |

## Sampling

For high-volume production use cases, you can configure capture sampling to only capture a percentage of successful traces while retaining visibility into errors.

```python
import llm_inspector

llm_inspector.configure(
    sample_rate=0.1,          # Capture 10% of successful calls
    error_sample_rate=1.0     # Capture 100% of failed calls (errors)
)
llm_inspector.auto()
```

- **`sample_rate`**: A float from `0.0` to `1.0` (default `1.0`) determining the probabilistic capture rate for successful (`"ok"`) calls.
- **`error_sample_rate`**: A float from `0.0` to `1.0` (default `1.0`) determining the probabilistic capture rate for failed (`"error"`) calls.

## Data

Traces are stored in `llm_inspector_data/traces.db` (SQLite) relative to the working directory where the server or your script is started. This directory is created automatically on first use.

Synthetic/demo data used in tests is always tagged 'demo'. To identify or exclude it at any time:
`SELECT * FROM traces WHERE tags LIKE '%demo%';`

To reset: `llm-inspector clear` or `rm llm_inspector_data/traces.db`.

## Tests

```bash
# No API key required — uses synthetic events
python tests/test_pipeline.py

# Requires DEEPSEEK_API_KEY (or exits cleanly with a skip message)
python tests/test_openai_patch.py
python tests/test_import_order.py
python tests/test_multi_provider.py
python tests/test_tool_calls.py
python tests/test_ttft.py
python tests/test_auto_link.py
python tests/test_spans.py
python tests/test_configure.py
python tests/test_provider_detection.py
python tests/test_async_patch.py
python tests/test_cohere_patch.py
python tests/test_bedrock_patch.py
python tests/test_prompts.py

# Docker volume-persistence smoke test
docker build -f docker/Dockerfile -t llm_inspector .
bash docker/docker_test.sh
```
