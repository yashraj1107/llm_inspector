# Contributing to llm_inspector

Thank you for your interest in contributing to `llm_inspector`!

## Development Setup

```bash
git clone https://github.com/yashraj1107/llm_inspector.git
cd llm_inspector
python -m venv .venv
# Activate venv, then install editable with dev + all provider extras:
python -m pip install -e ".[dev,all]"
```

If you only want to test core functionality without provider SDKs installed:

```bash
python -m pip install -e ".[dev]"
```

## Running Tests

Run the full offline test suite (uses isolated temporary SQLite databases and HTTP/botocore mocks):

```bash
pytest
```

Run tests without `DeprecationWarning` from `llm_inspector`:

```bash
pytest -W "error::DeprecationWarning:llm_inspector"
```

Verify packaging artifacts and clean-venv install:

```bash
python -m build
python -m twine check dist/*
python scripts/check_dist.py dist
python scripts/smoke_test.py --dist-dir dist
```

(Live API tests marked `@pytest.mark.live` are skipped by default; opt in with `pytest -m live` when provider API keys are set.)

## Pull Request Expectations

- Keep PRs focused and well-scoped; avoid unrelated formatting or refactors.
- Add or update tests for every bug fix, security fix, or new feature.
- Ensure `pytest` passes both with `.[dev]` only and `.[dev,all]`.
- Preserve `llm_inspector`'s fail-open capture guarantee: tracing code must never raise into or block user LLM calls.
- Never commit `.env` files, API keys, or `traces.db` files.
