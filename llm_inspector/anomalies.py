import time
import uuid
import datetime
from llm_inspector._time import utcnow_naive
from llm_inspector.storage import get_connection

def median(lst):
    n = len(lst)
    if n == 0:
        return 0.0
    s = sorted(lst)
    if n % 2 == 1:
        return float(s[n // 2])
    return (s[n // 2 - 1] + s[n // 2]) / 2.0

def check_latency_anomaly(window_hours: int = 24,
                          threshold_multiplier: float = 2.0) -> list:
    """
    Detect unusually high latency compared to recent baseline.
    """
    conn = get_connection()
    try:
        now = time.time()
        current_start = now - window_hours * 3600
        baseline_start = now - 2 * window_hours * 3600
        
        # baseline latencies
        baseline_rows = conn.execute(
            "SELECT latency_ms FROM traces WHERE timestamp >= ? AND timestamp < ? AND latency_ms IS NOT NULL",
            (baseline_start, current_start)
        ).fetchall()
        baseline_latencies = [r[0] for r in baseline_rows]
        
        # current latencies
        current_rows = conn.execute(
            "SELECT latency_ms FROM traces WHERE timestamp >= ? AND timestamp <= ? AND latency_ms IS NOT NULL",
            (current_start, now)
        ).fetchall()
        current_latencies = [r[0] for r in current_rows]
        
        if len(baseline_latencies) < 5 or len(current_latencies) < 5:
            return []
            
        baseline_median = median(baseline_latencies)
        current_median = median(current_latencies)
        
        if current_median > baseline_median * threshold_multiplier:
            msg = (
                f"Latency anomaly detected: Current median latency is {current_median:.1f}ms "
                f"compared to baseline median of {baseline_median:.1f}ms (threshold multiplier: {threshold_multiplier}x)"
            )
            return [{
                "type": "latency",
                "current_median_ms": current_median,
                "baseline_median_ms": baseline_median,
                "multiplier": threshold_multiplier,
                "message": msg
            }]
        return []
    finally:
        conn.close()

def check_error_rate_anomaly(window_hours: int = 1,
                              threshold_rate: float = 0.25) -> list:
    """
    Detect unusually high error rates in recent calls.
    """
    conn = get_connection()
    try:
        now = time.time()
        start = now - window_hours * 3600
        
        total_count = conn.execute(
            "SELECT COUNT(*) FROM traces WHERE timestamp >= ? AND timestamp <= ?",
            (start, now)
        ).fetchone()[0]
        
        error_count = conn.execute(
            "SELECT COUNT(*) FROM traces WHERE timestamp >= ? AND timestamp <= ? AND status = 'error'",
            (start, now)
        ).fetchone()[0]
        
        if total_count < 5:
            return []
            
        rate = error_count / total_count
        if rate > threshold_rate:
            msg = (
                f"Error rate anomaly detected: {error_count} of {total_count} calls failed in the last "
                f"{window_hours}h ({rate*100:.1f}% error rate, threshold: {threshold_rate*100:.1f}%)"
            )
            return [{
                "type": "error_rate",
                "error_rate": round(rate, 4),
                "error_count": error_count,
                "total_count": total_count,
                "message": msg
            }]
        return []
    finally:
        conn.close()

def check_cost_anomaly(window_hours: int = 24,
                       threshold_multiplier: float = 3.0) -> list:
    """
    Detect unusually high cost compared to recent baseline.
    """
    conn = get_connection()
    try:
        now = time.time()
        current_start = now - window_hours * 3600
        baseline_start = now - 2 * window_hours * 3600
        
        rows = conn.execute(
            "SELECT t.timestamp, t.prompt_tokens, t.completion_tokens, "
            "       p.prompt_price_per_1k, p.completion_price_per_1k "
            "FROM traces t "
            "JOIN model_pricing p ON t.model = p.model "
            "WHERE t.timestamp >= ? AND t.timestamp <= ? "
            "  AND t.prompt_tokens IS NOT NULL "
            "  AND t.completion_tokens IS NOT NULL",
            (baseline_start, now)
        ).fetchall()
        
        baseline_costs = []
        current_costs = []
        for ts, p_tok, c_tok, p_rate, c_rate in rows:
            cost = (p_tok / 1000.0 * p_rate) + (c_tok / 1000.0 * c_rate)
            if ts < current_start:
                baseline_costs.append(cost)
            else:
                current_costs.append(cost)
                
        if len(baseline_costs) < 3 or len(current_costs) < 3:
            return []
            
        baseline_total = sum(baseline_costs)
        current_total = sum(current_costs)
        
        if current_total > baseline_total * threshold_multiplier:
            msg = (
                f"Cost anomaly detected: Total spend in the last {window_hours}h is ${current_total:.4f} "
                f"compared to baseline spend of ${baseline_total:.4f} (threshold multiplier: {threshold_multiplier}x)"
            )
            return [{
                "type": "cost",
                "current_cost": round(current_total, 6),
                "baseline_cost": round(baseline_total, 6),
                "multiplier": threshold_multiplier,
                "message": msg
            }]
        return []
    finally:
        conn.close()

def run_anomaly_checks() -> list:
    """
    Run all three anomaly checks and return combined results.
    """
    conn = get_connection()
    try:
        now = utcnow_naive()
        now_iso = now.isoformat()
        one_hour_ago = (now - datetime.timedelta(hours=1)).isoformat()
        
        lat_anoms = check_latency_anomaly()
        err_anoms = check_error_rate_anomaly()
        cost_anoms = check_cost_anomaly()
        
        all_anoms = lat_anoms + err_anoms + cost_anoms
        fired_anoms = []
        
        for anom in all_anoms:
            anom_type = anom["type"]
            mock_budget_id = f"anomaly_{anom_type}"
            
            # Dedup check
            last_alert = conn.execute(
                "SELECT triggered_at FROM alert_log WHERE budget_id = ? AND triggered_at >= ? ORDER BY triggered_at DESC LIMIT 1",
                (mock_budget_id, one_hour_ago)
            ).fetchone()
            
            if last_alert:
                continue
                
            # Log alert
            alert_id = str(uuid.uuid4())
            with conn:
                conn.execute(
                    "INSERT INTO alert_log (id, budget_id, triggered_at, current_spend, threshold, alert_type, message) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (alert_id, mock_budget_id, now_iso, 0.0, 0.0, "anomaly", anom["message"])
                )
                
            # Fire notifications asynchronously
            from llm_inspector.budgets import _dispatch_notification

            budget_channels = conn.execute(
                "SELECT DISTINCT notify_webhook, notify_slack FROM budgets WHERE notify_webhook IS NOT NULL OR notify_slack IS NOT NULL"
            ).fetchall()

            for ch in budget_channels:
                webhook, slack = ch
                mock_budget = {
                    "budget_id": mock_budget_id,
                    "scope_type": "anomaly",
                    "scope_value": anom_type,
                    "threshold": 0.0,
                    "period": "1h" if anom_type == "error_rate" else "24h",
                    "notify_webhook": webhook,
                    "notify_slack": slack
                }
                _dispatch_notification(mock_budget, current_spend=0.0)
                
            fired_anoms.append(anom)
            
        return fired_anoms
    finally:
        conn.close()
