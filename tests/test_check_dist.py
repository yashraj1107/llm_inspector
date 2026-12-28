"""Unit tests for scripts/check_dist.py artifact verification."""

import importlib.util
import tarfile
import zipfile
from pathlib import Path


def _load_check_dist():
    script_path = Path(__file__).resolve().parent.parent / "scripts" / "check_dist.py"
    spec = importlib.util.spec_from_file_location("check_dist", str(script_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


check_dist = _load_check_dist()


def _make_clean_wheel(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        for req in check_dist.REQUIRED_WHEEL_STATIC:
            zf.writestr(req, "ok")
        zf.writestr("llm_inspector-0.5.0.dist-info/licenses/LICENSE", "MIT")


def _make_clean_sdist(path: Path) -> None:
    import io

    with tarfile.open(path, "w:gz") as tf:
        for rel in ("LICENSE", "README.md", *check_dist.REQUIRED_WHEEL_STATIC):
            data = b"ok"
            info = tarfile.TarInfo(name=f"llm_inspector-0.5.0/{rel}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


def test_check_dist_passes_clean_artifacts(tmp_path: Path):
    _make_clean_wheel(tmp_path / "llm_inspector-0.5.0-py3-none-any.whl")
    _make_clean_sdist(tmp_path / "llm_inspector-0.5.0.tar.gz")
    assert check_dist.check_wheel(tmp_path / "llm_inspector-0.5.0-py3-none-any.whl") == []
    assert check_dist.check_sdist(tmp_path / "llm_inspector-0.5.0.tar.gz") == []


def test_check_dist_flags_db_env_and_missing_static(tmp_path: Path):
    bad_whl = tmp_path / "bad.whl"
    with zipfile.ZipFile(bad_whl, "w") as zf:
        zf.writestr("llm_inspector/__init__.py", "")
        zf.writestr("llm_inspector/traces.db", "sqlite")
        zf.writestr(".env", "SECRET=1")
        zf.writestr("tests/test_x.py", "")

    errs = check_dist.check_wheel(bad_whl)
    joined = "\n".join(errs)
    assert "missing required file: llm_inspector/static/app.js" in joined
    assert "database file present" in joined
    assert "secret/env file present" in joined
    assert "forbidden top-level path tests/" in joined
