"""
datasets.py — Dataset creation, addition, list, delete, and expected output management.
"""

import json
import uuid
from llm_inspector._time import utcnow_naive
from llm_inspector.storage import get_connection

def create_dataset(name: str, description: str = None) -> dict:
    """
    Create a new named dataset.
    Returns {"dataset_id": ..., "name": ..., "created_at": ...}
    Raises ValueError if name already exists.
    """
    if not name or not name.strip():
        raise ValueError("Dataset name cannot be empty")
        
    conn = get_connection()
    now_iso = utcnow_naive().isoformat()
    
    with conn:
        # Check uniqueness
        exists = conn.execute("SELECT 1 FROM datasets WHERE name = ?", (name,)).fetchone()
        if exists:
            raise ValueError(f"Dataset with name '{name}' already exists.")
            
        dataset_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO datasets (id, name, description, created_at) VALUES (?, ?, ?, ?)",
            (dataset_id, name, description, now_iso)
        )
        
    return {
        "dataset_id": dataset_id,
        "name": name,
        "created_at": now_iso
    }

def add_to_dataset(dataset_name: str, trace_ids: list) -> dict:
    """
    Add one or more existing traces to a named dataset.
    """
    conn = get_connection()
    now_iso = utcnow_naive().isoformat()
    
    # Fetch dataset_id
    dataset_row = conn.execute("SELECT id FROM datasets WHERE name = ?", (dataset_name,)).fetchone()
    if not dataset_row:
        raise ValueError(f"Dataset with name '{dataset_name}' not found.")
    dataset_id = dataset_row[0]
    
    added_count = 0
    skipped_count = 0
    
    with conn:
        for t_id in trace_ids:
            # Fetch request_json from traces
            trace_row = conn.execute("SELECT request_json FROM traces WHERE id = ?", (t_id,)).fetchone()
            if not trace_row:
                skipped_count += 1
                continue
                
            input_json_str = trace_row[0]
            item_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO dataset_items (id, dataset_id, trace_id, input_json, expected_output, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (item_id, dataset_id, t_id, input_json_str, None, now_iso)
            )
            added_count += 1
            
    return {
        "dataset_name": dataset_name,
        "added": added_count,
        "skipped": skipped_count
    }

def set_expected_output(dataset_name: str, item_id: str, expected: str) -> None:
    """
    Set or update the expected_output for a specific dataset item.
    """
    conn = get_connection()
    # Validate dataset existence
    dataset_row = conn.execute("SELECT id FROM datasets WHERE name = ?", (dataset_name,)).fetchone()
    if not dataset_row:
        raise ValueError(f"Dataset with name '{dataset_name}' not found.")
    
    # Update
    with conn:
        res = conn.execute(
            "UPDATE dataset_items SET expected_output = ? WHERE id = ? AND dataset_id = ?",
            (expected, item_id, dataset_row[0])
        )
        if res.rowcount == 0:
            raise ValueError(f"Dataset item '{item_id}' not found in dataset '{dataset_name}'.")

def list_datasets() -> list:
    """
    Return all datasets with item count.
    """
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT d.id, d.name, d.description, d.created_at, COUNT(i.id) as item_count
        FROM datasets d
        LEFT JOIN dataset_items i ON d.id = i.dataset_id
        GROUP BY d.id
        ORDER BY d.created_at DESC
        """
    ).fetchall()
    
    return [
        {
            "dataset_id": r[0],
            "name": r[1],
            "description": r[2],
            "created_at": r[3],
            "item_count": r[4]
        }
        for r in rows
    ]

def get_dataset(name: str) -> dict:
    """
    Return a dataset and all its items.
    """
    conn = get_connection()
    dataset_row = conn.execute("SELECT id, description, created_at FROM datasets WHERE name = ?", (name,)).fetchone()
    if not dataset_row:
        raise ValueError(f"Dataset with name '{name}' not found.")
        
    dataset_id, description, created_at = dataset_row
    
    item_rows = conn.execute(
        "SELECT id, trace_id, input_json, expected_output FROM dataset_items WHERE dataset_id = ? ORDER BY created_at ASC",
        (dataset_id,)
    ).fetchall()
    
    items = []
    for r in item_rows:
        try:
            parsed_input = json.loads(r[2])
        except Exception:
            parsed_input = r[2]
            
        items.append({
            "item_id": r[0],
            "trace_id": r[1],
            "input_json": parsed_input,
            "expected_output": r[3]
        })
        
    return {
        "dataset_id": dataset_id,
        "name": name,
        "description": description,
        "items": items
    }

def delete_dataset(name: str) -> None:
    """
    Delete a dataset and all its items.
    """
    conn = get_connection()
    dataset_row = conn.execute("SELECT id FROM datasets WHERE name = ?", (name,)).fetchone()
    if not dataset_row:
        raise ValueError(f"Dataset with name '{name}' not found.")
        
    dataset_id = dataset_row[0]
    with conn:
        conn.execute("DELETE FROM dataset_items WHERE dataset_id = ?", (dataset_id,))
        conn.execute("DELETE FROM datasets WHERE id = ?", (dataset_id,))
