"""Tests asserting docs, CLI help, Python API symbols, and markdown links agree."""

import importlib.util
from pathlib import Path


def _load_check_docs():
    script_path = Path(__file__).resolve().parent.parent / "scripts" / "check_docs.py"
    spec = importlib.util.spec_from_file_location("check_docs", str(script_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_docs_cli_api_and_links_consistent():
    mod = _load_check_docs()
    errors = mod.run_all_checks()
    assert errors == [], "Documentation inconsistencies found:\n" + "\n".join(errors)
