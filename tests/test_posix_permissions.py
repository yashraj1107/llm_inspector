"""Tests for POSIX directory/file permissions on SQLite storage (Task 5)."""

from pathlib import Path

from llm_inspector import storage


def test_posix_chmod_called_with_0700_and_0600(tmp_path: Path, monkeypatch):
    db_dir = tmp_path / "secure_data"
    db_path = db_dir / "traces.db"
    resolved_dir = str(db_dir.resolve())
    resolved_db = str(db_path.resolve())
    chmod_calls: list[tuple[str, int]] = []

    def spy_chmod(path, mode):
        chmod_calls.append((str(path), mode))

    monkeypatch.setattr(storage, "_DB_PATH", db_path)
    monkeypatch.setattr(storage.os, "name", "posix")
    monkeypatch.setattr(storage.os, "chmod", spy_chmod)

    conn = storage.get_connection()
    conn.close()

    assert (resolved_dir, 0o700) in chmod_calls
    assert (resolved_db, 0o600) in chmod_calls


def test_non_posix_skips_chmod_silently(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "win_data" / "traces.db"
    chmod_calls: list[tuple[Path, int]] = []

    def spy_chmod(path, mode):
        chmod_calls.append((Path(path), mode))

    monkeypatch.setattr(storage, "_DB_PATH", db_path)
    monkeypatch.setattr(storage.os, "name", "nt")
    monkeypatch.setattr(storage.os, "chmod", spy_chmod)

    conn = storage.get_connection()
    conn.close()

    assert chmod_calls == []
