"""
prompts.py — Plain-text versioned prompt registry and retrieval capabilities.
"""

from contextvars import ContextVar
import uuid
from llm_inspector._time import utcnow_naive
from llm_inspector.storage import get_connection

_active_prompt: ContextVar = ContextVar(
    "llm_inspector_active_prompt", default=None
)

def register_prompt(name: str, text: str) -> dict:
    """
    Register a new prompt or add a new version to an existing one.
    - If 'name' doesn't exist yet: create a new prompt row + version 1.
    - If 'name' already exists: add a new version row (version = max existing version + 1).
    - Returns {"prompt_id": ..., "name": ..., "version": ..., "text": ...}
    - Never modifies existing versions — only appends new ones.
    """
    conn = get_connection()
    now_iso = utcnow_naive().isoformat()
    
    with conn:
        # Check if name exists
        row = conn.execute("SELECT id FROM prompts WHERE name = ?", (name,)).fetchone()
        if row:
            prompt_id = row[0]
            # Get max version
            max_v_row = conn.execute(
                "SELECT MAX(version) FROM prompt_versions WHERE prompt_id = ?",
                (prompt_id,)
            ).fetchone()
            next_version = (max_v_row[0] or 0) + 1
        else:
            prompt_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO prompts (id, name, created_at) VALUES (?, ?, ?)",
                (prompt_id, name, now_iso)
            )
            next_version = 1
        
        version_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO prompt_versions (id, prompt_id, version, text, created_at) VALUES (?, ?, ?, ?, ?)",
            (version_id, prompt_id, next_version, text, now_iso)
        )
        
    return {
        "prompt_id": prompt_id,
        "name": name,
        "version": next_version,
        "text": text,
    }

def get_prompt(name: str, version: int = None) -> dict:
    """
    Retrieve a prompt by name, optionally at a specific version.
    - If version is None: returns the latest version.
    - Returns {"prompt_id": ..., "name": ..., "version": ..., "text": ...}
    - Raises ValueError if name not found.
    - Sets a thread/context-local "active prompt" that the SDK patches will read.
    """
    conn = get_connection()
    prompt_row = conn.execute("SELECT id FROM prompts WHERE name = ?", (name,)).fetchone()
    if not prompt_row:
        raise ValueError(f"Prompt with name '{name}' not found.")
    
    prompt_id = prompt_row[0]
    if version is None:
        version_row = conn.execute(
            "SELECT version, text FROM prompt_versions WHERE prompt_id = ? ORDER BY version DESC LIMIT 1",
            (prompt_id,)
        ).fetchone()
    else:
        version_row = conn.execute(
            "SELECT version, text FROM prompt_versions WHERE prompt_id = ? AND version = ?",
            (prompt_id, version)
        ).fetchone()
        
    if not version_row:
        raise ValueError(f"Prompt '{name}' version {version} not found.")
        
    prompt_info = {
        "prompt_id": prompt_id,
        "name": name,
        "version": version_row[0],
        "text": version_row[1],
    }
    
    set_active_prompt(prompt_id, version_row[0])
    return prompt_info

def set_active_prompt(prompt_id: str, version: int) -> None:
    """
    Manually set the active prompt context for the next LLM call.
    Cleared automatically after ONE LLM call uses it.
    """
    _active_prompt.set({
        "prompt_id": prompt_id,
        "version": version,
    })

def clear_active_prompt() -> None:
    """Explicitly clear the active prompt context."""
    _active_prompt.set(None)

def list_prompts() -> list:
    """
    Return all registered prompts with their version count and latest version text.
    [{"prompt_id": ..., "name": ..., "latest_version": ..., "version_count": ..., "created_at": ...}]
    """
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT p.id, p.name, p.created_at, COUNT(v.id) as version_count
        FROM prompts p
        LEFT JOIN prompt_versions v ON p.id = v.prompt_id
        GROUP BY p.id
        ORDER BY p.name ASC
        """
    ).fetchall()
    
    res = []
    for r in rows:
        prompt_id, name, created_at, version_count = r
        # Get latest version text
        latest_text = ""
        latest_v = conn.execute(
            "SELECT text FROM prompt_versions WHERE prompt_id = ? ORDER BY version DESC LIMIT 1",
            (prompt_id,)
        ).fetchone()
        if latest_v:
            latest_text = latest_v[0]
            
        res.append({
            "prompt_id": prompt_id,
            "name": name,
            "latest_version": latest_text,
            "version_count": version_count,
            "created_at": created_at,
        })
    return res

def get_prompt_versions(name: str) -> list:
    """
    Return all versions of a named prompt, oldest first.
    [{"version": 1, "text": ..., "created_at": ...}, ...]
    Raises ValueError if name not found.
    """
    conn = get_connection()
    prompt_row = conn.execute("SELECT id FROM prompts WHERE name = ?", (name,)).fetchone()
    if not prompt_row:
        raise ValueError(f"Prompt with name '{name}' not found.")
        
    prompt_id = prompt_row[0]
    versions = conn.execute(
        "SELECT version, text, created_at FROM prompt_versions WHERE prompt_id = ? ORDER BY version ASC",
        (prompt_id,)
    ).fetchall()
    
    return [
        {"version": r[0], "text": r[1], "created_at": r[2]}
        for r in versions
    ]
