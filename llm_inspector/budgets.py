import uuid
import datetime
import calendar
import queue
import sqlite3
import sys
import threading
from llm_inspector._time import utcnow_naive
from llm_inspector.storage import get_connection

_WEBHOOK_TIMEOUT = 5
_WEBHOOK_QUEUE_SIZE = 256
_WEBHOOK_WORKERS = 2

_webhook_queue: queue.Queue = queue.Queue(maxsize=_WEBHOOK_QUEUE_SIZE)
_webhook_threads: list[threading.Thread] = []
_webhook_lock = threading.Lock()

def _get_pricing_map(conn) -> dict:
    rows = conn.execute("SELECT model, prompt_price_per_1k, completion_price_per_1k FROM model_pricing").fetchall()
    return {
        row[0]: {
            "prompt": row[1],
            "completion": row[2]
        }
        for row in rows
    }

def _compute_cost(model: str, p_tok: int, c_tok: int, pricing_map: dict) -> float:
    if model not in pricing_map or p_tok is None or c_tok is None:
        return 0.0
    rates = pricing_map[model]
    return (p_tok / 1000.0 * rates["prompt"]) + (c_tok / 1000.0 * rates["completion"])

def _get_period_start_ts(period: str) -> float:
    now = utcnow_naive()
    if period == "day":
        start = datetime.datetime(now.year, now.month, now.day)
    elif period == "week":
        start = now - datetime.timedelta(days=now.weekday())
        start = datetime.datetime(start.year, start.month, start.day)
    elif period == "month":
        start = datetime.datetime(now.year, now.month, 1)
    else:  # all_time
        return 0.0
    return calendar.timegm(start.utctimetuple())

def set_budget(scope_type: str,
               threshold: float,
               period: str,
               scope_value: str = None,
               notify_webhook: str = None,
               notify_slack: str = None) -> dict:
    """
    Create or UPDATE a budget threshold.
    """
    if scope_type not in ("global", "provider", "tag", "user"):
        raise ValueError(f"Invalid scope_type '{scope_type}'. Must be 'global', 'provider', 'tag', or 'user'.")
    if period not in ("day", "week", "month", "all_time"):
        raise ValueError(f"Invalid period '{period}'. Must be 'day', 'week', 'month', or 'all_time'.")
        
    conn = get_connection()
    now_iso = utcnow_naive().isoformat()
    
    try:
        # Check if exists
        row = conn.execute(
            "SELECT id FROM budgets WHERE scope_type = ? AND (scope_value = ? OR (scope_value IS NULL AND ? IS NULL)) AND period = ?",
            (scope_type, scope_value, scope_value, period)
        ).fetchone()
        
        if row:
            budget_id = row[0]
            with conn:
                conn.execute(
                    "UPDATE budgets SET threshold = ?, notify_webhook = ?, notify_slack = ? WHERE id = ?",
                    (threshold, notify_webhook, notify_slack, budget_id)
                )
        else:
            budget_id = str(uuid.uuid4())
            with conn:
                conn.execute(
                    "INSERT INTO budgets (id, scope_type, scope_value, threshold, period, notify_webhook, notify_slack, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (budget_id, scope_type, scope_value, threshold, period, notify_webhook, notify_slack, now_iso)
                )
                
        return {
            "budget_id": budget_id,
            "scope_type": scope_type,
            "scope_value": scope_value,
            "threshold": threshold,
            "period": period,
            "notify_webhook": notify_webhook,
            "notify_slack": notify_slack
        }
    finally:
        conn.close()

def get_budgets() -> list:
    """
    Return all configured budgets with their current spend and utilization.
    """
    conn = get_connection()
    try:
        budget_rows = conn.execute(
            "SELECT id, scope_type, scope_value, threshold, period, notify_webhook, notify_slack FROM budgets"
        ).fetchall()
        
        pricing_map = _get_pricing_map(conn)
        results = []
        
        for row in budget_rows:
            b_id, scope_type, scope_value, threshold, period, webhook, slack = row
            start_ts = _get_period_start_ts(period)
            
            # Query traces in period
            query = "SELECT provider, model, prompt_tokens, completion_tokens, tags, user_id FROM traces WHERE timestamp >= ?"
            params = [start_ts]
            
            if scope_type == "provider":
                query += " AND provider = ?"
                params.append(scope_value)
            elif scope_type == "user":
                query += " AND user_id = ?"
                params.append(scope_value)
            elif scope_type == "tag":
                query += " AND (tags = ? OR tags LIKE ? OR tags LIKE ? OR tags LIKE ?)"
                params.extend([scope_value, f"%,{scope_value}", f"{scope_value},%", f"%,{scope_value},%"])
                
            traces = conn.execute(query, params).fetchall()
            
            total_spend = 0.0
            for t in traces:
                prov, model, p_tok, c_tok, tags, u_id = t
                cost = _compute_cost(model, p_tok, c_tok, pricing_map)
                total_spend += cost
                
            utilization = (total_spend / threshold) if threshold > 0 else 0.0
            exceeded = total_spend >= threshold
            
            results.append({
                "budget_id": b_id,
                "scope_type": scope_type,
                "scope_value": scope_value,
                "threshold": threshold,
                "period": period,
                "notify_webhook": webhook,
                "notify_slack": slack,
                "current_spend": total_spend,
                "utilization": round(utilization, 4),
                "exceeded": exceeded
            })
            
        return results
    finally:
        conn.close()

def check_budgets() -> list:
    """
    Check all budgets, notify, and log alerts.
    """
    budgets = get_budgets()
    exceeded_budgets = [b for b in budgets if b["exceeded"]]
    if not exceeded_budgets:
        return []
        
    conn = get_connection()
    fired_alerts = []
    
    try:
        now = utcnow_naive()
        now_iso = now.isoformat()
        one_hour_ago = (now - datetime.timedelta(hours=1)).isoformat()
        
        for b in exceeded_budgets:
            b_id = b["budget_id"]
            
            # Dedup check
            last_alert = conn.execute(
                "SELECT triggered_at FROM alert_log WHERE budget_id = ? AND triggered_at >= ? ORDER BY triggered_at DESC LIMIT 1",
                (b_id, one_hour_ago)
            ).fetchone()
            
            if last_alert:
                continue
                
            # Fire notification asynchronously (never block ingestion worker)
            _dispatch_notification(b, b["current_spend"])
            
            # Log alert
            alert_id = str(uuid.uuid4())
            msg = (
                f"Budget exceeded for {b['scope_type']}"
                f"{' (' + b['scope_value'] + ')' if b['scope_value'] else ''}: "
                f"spent ${b['current_spend']:.4f} of ${b['threshold']:.4f} limit ({b['period']})"
            )
            
            with conn:
                conn.execute(
                    "INSERT INTO alert_log (id, budget_id, triggered_at, current_spend, threshold, message) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (alert_id, b_id, now_iso, b["current_spend"], b["threshold"], msg)
                )
                
            fired_alerts.append(b)
            
        return fired_alerts
    finally:
        conn.close()

def _webhook_worker_loop() -> None:
    while True:
        budget, current_spend = _webhook_queue.get()
        try:
            _fire_notification(budget, current_spend)
        except Exception as exc:  # noqa: BLE001
            print(
                f"[llm_inspector] WARNING: webhook worker error: {exc}",
                file=sys.stderr,
            )
        finally:
            _webhook_queue.task_done()


def _ensure_webhook_workers() -> None:
    with _webhook_lock:
        alive = [t for t in _webhook_threads if t.is_alive()]
        _webhook_threads[:] = alive
        while len(_webhook_threads) < _WEBHOOK_WORKERS:
            t = threading.Thread(
                target=_webhook_worker_loop,
                name="llm_inspector_webhook",
                daemon=True,
            )
            t.start()
            _webhook_threads.append(t)


def _dispatch_notification(budget: dict, current_spend: float) -> None:
    """Queue a webhook/Slack notification for background delivery without blocking."""
    if not budget.get("notify_webhook") and not budget.get("notify_slack"):
        return
    try:
        _ensure_webhook_workers()
        _webhook_queue.put_nowait((dict(budget), current_spend))
    except queue.Full:
        print(
            "[llm_inspector] WARNING: webhook queue full — dropping notification.",
            file=sys.stderr,
        )
    except Exception as exc:  # noqa: BLE001
        print(
            f"[llm_inspector] WARNING: failed to enqueue webhook notification: {exc}",
            file=sys.stderr,
        )


def _fire_notification(budget: dict, current_spend: float) -> None:
    message = (
        f"[llm_inspector] Budget exceeded: "
        f"{budget['scope_type']} "
        f"{'(' + budget['scope_value'] + ') ' if budget['scope_value'] else ''}"
        f"spent ${current_spend:.4f} of "
        f"${budget['threshold']:.4f} limit "
        f"({budget['period']})"
    )

    payload = {
        "text": message,
        "budget_id": budget["budget_id"],
        "scope_type": budget["scope_type"],
        "scope_value": budget["scope_value"],
        "current_spend": current_spend,
        "threshold": budget["threshold"],
        "period": budget["period"],
    }

    import urllib.request
    import json as json_lib

    for url_key in ("notify_webhook", "notify_slack"):
        url = budget.get(url_key)
        if not url:
            continue
        try:
            data = json_lib.dumps(payload).encode()
            req = urllib.request.Request(
                url, data=data,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            urllib.request.urlopen(req, timeout=_WEBHOOK_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            print(
                f"[llm_inspector] WARNING: webhook notification failed for {url}: {exc}",
                file=sys.stderr,
            )

def get_alert_log(limit: int = 50) -> list:
    """
    Return recent alert log entries.
    """
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT a.id, a.budget_id, a.triggered_at, a.current_spend, a.threshold, a.acknowledged, a.message, "
            "       b.scope_type, b.scope_value, b.period, a.alert_type "
            "FROM alert_log a LEFT JOIN budgets b ON a.budget_id = b.id "
            "ORDER BY a.triggered_at DESC LIMIT ?",
            (limit,)
        ).fetchall()
        return [
            {
                "alert_id": r[0],
                "budget_id": r[1],
                "triggered_at": r[2],
                "current_spend": r[3],
                "threshold": r[4],
                "acknowledged": bool(r[5]),
                "message": r[6],
                "scope_type": r[7] or "anomaly",
                "scope_value": r[8],
                "period": r[9] or "",
                "alert_type": r[10] or "budget"
            }
            for r in rows
        ]
    finally:
        conn.close()

def acknowledge_alert(alert_id: str) -> None:
    conn = get_connection()
    try:
        with conn:
            conn.execute("UPDATE alert_log SET acknowledged = 1 WHERE id = ?", (alert_id,))
    finally:
        conn.close()

def delete_budget(budget_id: str) -> None:
    conn = get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM alert_log WHERE budget_id = ?", (budget_id,))
            conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))
    finally:
        conn.close()
