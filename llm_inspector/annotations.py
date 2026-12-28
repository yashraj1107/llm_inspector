import uuid
import sqlite3
from llm_inspector._time import utcnow_naive
from llm_inspector.storage import get_connection

def annotate(trace_id: str, rating: int, note: str = None) -> dict:
    """
    Add or UPDATE an annotation for a trace.
    - rating must be 1 or -1 — raise ValueError otherwise
    - If an annotation already exists for this trace_id,
      UPDATE it (rating + note) and set updated_at to now
    - If no annotation exists, INSERT a new one
    - Returns {"annotation_id": ..., "trace_id": ...,
               "rating": ..., "note": ..., "updated_at": ...}
    """
    if rating not in (1, -1):
        raise ValueError("Annotation rating must be either 1 (thumbs up) or -1 (thumbs down)")
        
    conn = get_connection()
    now_iso = utcnow_naive().isoformat()
    
    try:
        # Check if annotation exists
        row = conn.execute(
            "SELECT id, created_at FROM annotations WHERE trace_id = ?",
            (trace_id,)
        ).fetchone()
        
        if row:
            annotation_id, created_at = row
            with conn:
                conn.execute(
                    "UPDATE annotations SET rating = ?, note = ?, updated_at = ? WHERE id = ?",
                    (rating, note, now_iso, annotation_id)
                )
            updated_at = now_iso
        else:
            annotation_id = str(uuid.uuid4())
            with conn:
                conn.execute(
                    "INSERT INTO annotations (id, trace_id, rating, note, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (annotation_id, trace_id, rating, note, now_iso, now_iso)
                )
            updated_at = now_iso
            
        return {
            "annotation_id": annotation_id,
            "trace_id": trace_id,
            "rating": rating,
            "note": note,
            "updated_at": updated_at
        }
    finally:
        conn.close()

def get_annotation(trace_id: str) -> dict | None:
    """
    Return the annotation for a trace, or None if none exists.
    """
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT id, trace_id, rating, note, created_at, updated_at FROM annotations WHERE trace_id = ?",
            (trace_id,)
        ).fetchone()
        if not row:
            return None
        return {
            "annotation_id": row[0],
            "trace_id": row[1],
            "rating": row[2],
            "note": row[3],
            "created_at": row[4],
            "updated_at": row[5]
        }
    finally:
        conn.close()

def delete_annotation(trace_id: str) -> None:
    """
    Delete the annotation for a trace if it exists.
    No-op if none exists (don't raise).
    """
    conn = get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM annotations WHERE trace_id = ?", (trace_id,))
    finally:
        conn.close()

def list_annotations(rating: int = None) -> list:
    """
    Return all annotations, optionally filtered by rating.
    [{"annotation_id": ..., "trace_id": ..., "rating": ...,
      "note": ..., "created_at": ..., "updated_at": ...}]
    Newest first (ordered by updated_at DESC).
    """
    conn = get_connection()
    try:
        if rating is not None:
            if rating not in (1, -1):
                raise ValueError("Annotation rating filter must be either 1 or -1")
            rows = conn.execute(
                "SELECT id, trace_id, rating, note, created_at, updated_at FROM annotations "
                "WHERE rating = ? ORDER BY updated_at DESC",
                (rating,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, trace_id, rating, note, created_at, updated_at FROM annotations "
                "ORDER BY updated_at DESC"
            ).fetchall()
            
        return [
            {
                "annotation_id": r[0],
                "trace_id": r[1],
                "rating": r[2],
                "note": r[3],
                "created_at": r[4],
                "updated_at": r[5]
            }
            for r in rows
        ]
    finally:
        conn.close()
