import time
import datetime
import calendar
from llm_inspector._time import utcfromtimestamp_naive, utcnow_naive
from llm_inspector.storage import get_connection

def _get_period_start_ts(period: str) -> float:
    now = utcnow_naive()
    if period == "day":
        start = datetime.datetime(now.year, now.month, now.day)
    elif period == "week":
        # Monday of current week
        start = now - datetime.timedelta(days=now.weekday())
        start = datetime.datetime(start.year, start.month, start.day)
    elif period == "month":
        start = datetime.datetime(now.year, now.month, 1)
    else:  # all_time
        return 0.0
    return calendar.timegm(start.utctimetuple())

def _get_timeline_lookback_ts(period: str, conn) -> float:
    now = utcnow_naive()
    if period == "day":
        start = now - datetime.timedelta(hours=24)
    elif period == "week":
        start = now - datetime.timedelta(days=7)
    elif period == "month":
        start = now - datetime.timedelta(days=30)
    else:
        # Find oldest trace timestamp
        row = conn.execute("SELECT MIN(timestamp) FROM traces").fetchone()
        if row and row[0] is not None:
            return row[0]
        return time.time()
    return calendar.timegm(start.utctimetuple())

def get_cost_by_user(period: str = "all_time",
                     limit: int = 20) -> list:
    """
    Return per-user cost rollup, highest spenders first.
    """
    start_ts = _get_period_start_ts(period)
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT t.user_id, t.prompt_tokens, t.completion_tokens, "
            "       p.prompt_price_per_1k, p.completion_price_per_1k "
            "FROM traces t "
            "JOIN model_pricing p ON t.model = p.model "
            "WHERE t.timestamp >= ? "
            "  AND t.user_id IS NOT NULL "
            "  AND t.prompt_tokens IS NOT NULL "
            "  AND t.completion_tokens IS NOT NULL",
            (start_ts,)
        ).fetchall()
        
        user_map = {}
        for row in rows:
            u_id, p_tok, c_tok, p_rate, c_rate = row
            cost = (p_tok / 1000.0 * p_rate) + (c_tok / 1000.0 * c_rate)
            if u_id not in user_map:
                user_map[u_id] = {"total_cost": 0.0, "trace_count": 0}
            user_map[u_id]["total_cost"] += cost
            user_map[u_id]["trace_count"] += 1
            
        results = [
            {
                "user_id": u_id,
                "total_cost": round(v["total_cost"], 6),
                "trace_count": v["trace_count"],
                "period": period
            }
            for u_id, v in user_map.items()
        ]
        results.sort(key=lambda x: x["total_cost"], reverse=True)
        return results[:limit]
    finally:
        conn.close()

def get_cost_by_tag(period: str = "all_time",
                    limit: int = 20) -> list:
    """
    Return per-tag cost rollup, highest cost tags first. Exclude "demo".
    """
    start_ts = _get_period_start_ts(period)
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT t.tags, t.prompt_tokens, t.completion_tokens, "
            "       p.prompt_price_per_1k, p.completion_price_per_1k "
            "FROM traces t "
            "JOIN model_pricing p ON t.model = p.model "
            "WHERE t.timestamp >= ? "
            "  AND t.tags IS NOT NULL "
            "  AND t.tags != '' "
            "  AND t.prompt_tokens IS NOT NULL "
            "  AND t.completion_tokens IS NOT NULL",
            (start_ts,)
        ).fetchall()
        
        tag_map = {}
        for row in rows:
            tags_str, p_tok, c_tok, p_rate, c_rate = row
            cost = (p_tok / 1000.0 * p_rate) + (c_tok / 1000.0 * c_rate)
            tags = [tg.strip() for tg in tags_str.split(",") if tg.strip()]
            for tg in tags:
                if tg == "demo":
                    continue
                if tg not in tag_map:
                    tag_map[tg] = {"total_cost": 0.0, "trace_count": 0}
                tag_map[tg]["total_cost"] += cost
                tag_map[tg]["trace_count"] += 1
                
        results = [
            {
                "tag": tg,
                "total_cost": round(v["total_cost"], 6),
                "trace_count": v["trace_count"],
                "period": period
            }
            for tg, v in tag_map.items()
        ]
        results.sort(key=lambda x: x["total_cost"], reverse=True)
        return results[:limit]
    finally:
        conn.close()

def get_cost_by_provider(period: str = "all_time") -> list:
    """
    Return per-provider cost rollup.
    """
    start_ts = _get_period_start_ts(period)
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT t.provider, t.prompt_tokens, t.completion_tokens, "
            "       p.prompt_price_per_1k, p.completion_price_per_1k "
            "FROM traces t "
            "JOIN model_pricing p ON t.model = p.model "
            "WHERE t.timestamp >= ? "
            "  AND t.prompt_tokens IS NOT NULL "
            "  AND t.completion_tokens IS NOT NULL",
            (start_ts,)
        ).fetchall()
        
        prov_map = {}
        for row in rows:
            provider, p_tok, c_tok, p_rate, c_rate = row
            cost = (p_tok / 1000.0 * p_rate) + (c_tok / 1000.0 * c_rate)
            if provider not in prov_map:
                prov_map[provider] = {"total_cost": 0.0, "trace_count": 0}
            prov_map[provider]["total_cost"] += cost
            prov_map[provider]["trace_count"] += 1
            
        results = [
            {
                "provider": provider,
                "total_cost": round(v["total_cost"], 6),
                "trace_count": v["trace_count"],
                "period": period
            }
            for provider, v in prov_map.items()
        ]
        results.sort(key=lambda x: x["total_cost"], reverse=True)
        return results
    finally:
        conn.close()

def get_cost_timeline(period: str = "week",
                      granularity: str = "day") -> list:
    """
    Return cost aggregated by time bucket for charting.
    """
    conn = get_connection()
    try:
        start_ts = _get_timeline_lookback_ts(period, conn)
        
        rows = conn.execute(
            "SELECT t.timestamp, t.prompt_tokens, t.completion_tokens, "
            "       p.prompt_price_per_1k, p.completion_price_per_1k "
            "FROM traces t "
            "JOIN model_pricing p ON t.model = p.model "
            "WHERE t.timestamp >= ? "
            "  AND t.prompt_tokens IS NOT NULL "
            "  AND t.completion_tokens IS NOT NULL",
            (start_ts,)
        ).fetchall()
        
        now_ts = time.time()
        buckets = []
        current = utcfromtimestamp_naive(start_ts)
        end = utcfromtimestamp_naive(now_ts)
        
        if granularity == "hour":
            current = current.replace(minute=0, second=0, microsecond=0)
            while current <= end:
                buckets.append(current.strftime("%Y-%m-%d %H:00"))
                current += datetime.timedelta(hours=1)
        else:  # day
            current = current.replace(hour=0, minute=0, second=0, microsecond=0)
            while current.date() <= end.date():
                buckets.append(current.strftime("%Y-%m-%d"))
                current += datetime.timedelta(days=1)
                
        bucket_map = {b: {"total_cost": 0.0, "trace_count": 0} for b in buckets}
        
        for row in rows:
            ts, p_tok, c_tok, p_rate, c_rate = row
            cost = (p_tok / 1000.0 * p_rate) + (c_tok / 1000.0 * c_rate)
            dt = utcfromtimestamp_naive(ts)
            
            if granularity == "hour":
                key = dt.strftime("%Y-%m-%d %H:00")
            else:
                key = dt.strftime("%Y-%m-%d")
                
            if key in bucket_map:
                bucket_map[key]["total_cost"] += cost
                bucket_map[key]["trace_count"] += 1
            else:
                bucket_map[key] = {"total_cost": cost, "trace_count": 1}
                
        results = [
            {
                "bucket": k,
                "total_cost": round(v["total_cost"], 6),
                "trace_count": v["trace_count"]
            }
            for k, v in sorted(bucket_map.items())
        ]
        return results
    finally:
        conn.close()
