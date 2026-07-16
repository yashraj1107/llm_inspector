import time
import datetime
from llm_inspector.storage import get_connection

def get_retention_days() -> int:
    """
    Read retention_days from the settings table.
    Returns int. Default 90 if not set or unparseable.
    Returns 0 to mean "keep forever" (no purge).
    """
    conn = get_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'retention_days'").fetchone()
        if not row:
            return 90
        try:
            days = int(row[0])
            if days < 0:
                return 90
            return days
        except (ValueError, TypeError):
            return 90
    finally:
        conn.close()

def set_retention_days(days: int) -> None:
    """
    Set retention_days in the settings table.
    days must be >= 0. Raises ValueError if negative.
    0 means keep forever.
    """
    if days < 0:
        raise ValueError("Retention days must be non-negative (>= 0)")
        
    import datetime
    now_iso = datetime.datetime.utcnow().isoformat()
    
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) "
                "VALUES ('retention_days', ?, ?)",
                (str(days), now_iso)
            )
    finally:
        conn.close()

def purge_old_traces(dry_run: bool = False, days_override: int = None) -> dict:
    """
    Delete traces older than retention_days.
    """
    retention_days = days_override if days_override is not None else get_retention_days()
    
    if retention_days == 0:
        return {
            "deleted": 0,
            "dry_run": dry_run,
            "retention_days": 0,
            "message": "Retention disabled (0 = keep forever)"
        }
        
    cutoff = int(time.time()) - (retention_days * 86400)
    
    conn = get_connection()
    try:
        old_trace_rows = conn.execute(
            "SELECT id FROM traces WHERE timestamp < ?",
            (cutoff,)
        ).fetchall()
        old_trace_ids = [r[0] for r in old_trace_rows]
        deleted_count = len(old_trace_ids)
        
        eval_results_count = 0
        annotations_count = 0
        
        if deleted_count > 0:
            placeholders = ",".join("?" for _ in old_trace_ids)
            
            eval_results_count = conn.execute(
                f"SELECT COUNT(*) FROM eval_results WHERE trace_id IN ({placeholders})",
                old_trace_ids
            ).fetchone()[0]
            
            annotations_count = conn.execute(
                f"SELECT COUNT(*) FROM annotations WHERE trace_id IN ({placeholders})",
                old_trace_ids
            ).fetchone()[0]
            
            if not dry_run:
                with conn:
                    # Cascade delete eval_results
                    conn.execute(
                        f"DELETE FROM eval_results WHERE trace_id IN ({placeholders})",
                        old_trace_ids
                    )
                    # Cascade delete annotations
                    conn.execute(
                        f"DELETE FROM annotations WHERE trace_id IN ({placeholders})",
                        old_trace_ids
                    )
                    # Set trace_id = NULL on dataset_items (preserve frozen inputs)
                    conn.execute(
                        f"UPDATE dataset_items SET trace_id = NULL WHERE trace_id IN ({placeholders})",
                        old_trace_ids
                    )
                    # Delete actual traces
                    conn.execute(
                        f"DELETE FROM traces WHERE timestamp < ?",
                        (cutoff,)
                    )
                    
        return {
            "deleted": deleted_count,
            "dry_run": dry_run,
            "retention_days": retention_days,
            "cutoff_timestamp": cutoff,
            "cascaded": {
                "eval_results": eval_results_count,
                "annotations": annotations_count
            }
        }
    finally:
        conn.close()

def run_retention_check() -> dict:
    """
    Called by queue_worker after each flush.
    """
    conn = get_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'last_purge_at'").fetchone()
        if row:
            try:
                last_purge = datetime.datetime.fromisoformat(row[0])
                if datetime.datetime.utcnow() - last_purge < datetime.timedelta(hours=1):
                    return {"skipped": True}
            except Exception:
                pass
                
        # Run retention check & save time
        res = purge_old_traces(dry_run=False)
        
        now_iso = datetime.datetime.utcnow().isoformat()
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) "
                "VALUES ('last_purge_at', ?, ?)",
                (now_iso, now_iso)
            )
        return res
    finally:
        conn.close()
