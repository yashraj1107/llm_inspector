"""
cli.py — CLI for llm_inspector's traces.db.

Commands
--------
  llm-inspector list  [--db PATH] [--limit N] [--provider NAME] [--status STATUS]
  llm-inspector show  [--db PATH] [<id_or_prefix> | --last]
  llm-inspector clear [--db PATH] [--status STATUS] [--before DAYS] [--yes]
  llm-inspector purge [--db PATH] [--days N] [--dry-run] [--yes]
  llm-inspector ui    [--db PATH] [--host HOST] [--port PORT] [--token TOKEN | --generate-token] [--no-browser]

Never imports queue_worker or any patches — standalone SQLite reader/writer.
"""

import argparse
import datetime
import ipaddress
import json
import os
import secrets
import sqlite3
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# DB helpers (standalone — does not import the rest of the package so the
# CLI works even if the optional SDKs are not installed)
# ---------------------------------------------------------------------------

_DB_PATH = Path("llm_inspector_data") / "traces.db"


def _resolve_db_path(cli_db: str | None = None) -> Path:
    """
    Resolve the SQLite database path at call time.

    Precedence:
    1. ``llm_inspector.configure(db_path=...)`` (when llm_inspector.config is loaded)
    2. CLI ``--db PATH``
    3. ``LLM_INSPECTOR_CLI_DB_PATH`` / ``LLM_INSPECTOR_DB_PATH`` env var
    4. ``_DB_PATH`` (default: ``llm_inspector_data/traces.db``)
    """
    cfg_mod = sys.modules.get("llm_inspector.config")
    if cfg_mod is not None:
        cfg_val = cfg_mod.get("db_path")
        if cfg_val is not None and str(cfg_val).strip():
            return Path(str(cfg_val))

    if cli_db is not None and str(cli_db).strip():
        return Path(str(cli_db))

    cli_env = os.environ.get("LLM_INSPECTOR_CLI_DB_PATH", "").strip()
    if cli_env:
        return Path(cli_env)

    env_val = os.environ.get("LLM_INSPECTOR_DB_PATH", "").strip()
    if env_val:
        return Path(env_val)

    return _DB_PATH


def _connect(cli_db: str | None = None) -> sqlite3.Connection:
    target = _resolve_db_path(cli_db)
    if not target.exists():
        print(
            f"[llm-inspector] No database found at {target.resolve()}\n"
            "Run the package first to create it.",
            file=sys.stderr,
        )
        sys.exit(1)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    return conn


def _fmt_ts(unix_ts: int | None) -> str:
    """Unix timestamp → human-readable local time string."""
    if unix_ts is None:
        return "—"
    return datetime.datetime.fromtimestamp(unix_ts).strftime("%Y-%m-%d %H:%M:%S")


def _trunc(s: str | None, width: int) -> str:
    if s is None:
        return "—"
    return s if len(s) <= width else s[: width - 1] + "…"


def _pretty_json(raw: str | None) -> str:
    if raw is None:
        return "(no response captured — see error_message)"
    try:
        return json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        return raw  # return as-is if it won't parse


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

# ANSI colours — gracefully disabled when stdout is not a tty
_RESET  = "\033[0m"
_BOLD   = "\033[1m"
_RED    = "\033[91m"
_GREEN  = "\033[92m"
_YELLOW = "\033[93m"
_CYAN   = "\033[96m"
_DIM    = "\033[2m"

def _c(text: str, *codes: str) -> str:
    if not sys.stdout.isatty():
        return text
    return "".join(codes) + text + _RESET


def _status_colored(status: str) -> str:
    if status == "ok":
        return _c(status, _GREEN, _BOLD)
    return _c(status, _RED, _BOLD)


# ---------------------------------------------------------------------------
# Command: list
# ---------------------------------------------------------------------------

def _col_widths(error_mode: bool) -> tuple:
    """Return (short_id, provider, model, status, metric, timestamp)."""
    if error_mode:
        return (8, 12, 22, 7, 52, 19)
    return (8, 12, 22, 7, 10, 19)


def cmd_list(args: argparse.Namespace) -> None:
    conn = _connect(getattr(args, "db", None))
    error_mode = (getattr(args, "status", None) == "error")

    where_clauses, params = [], []
    if args.provider:
        where_clauses.append("provider = ?")
        params.append(args.provider)
    if args.status:
        where_clauses.append("status = ?")
        params.append(args.status)

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    query = f"""
        SELECT id, provider, model, status, latency_ms,
               timestamp, error_message
        FROM traces
        {where_sql}
        ORDER BY timestamp DESC
        LIMIT ?
    """
    params.append(args.limit)

    rows = conn.execute(query, params).fetchall()
    conn.close()

    if not rows:
        print("No traces found.")
        return

    # Header
    w = _col_widths(error_mode)
    metric_label = "error_message" if error_mode else "latency_ms"
    header = (
        f"{'ID':>{w[0]}}  "
        f"{'PROVIDER':<{w[1]}}  "
        f"{'MODEL':<{w[2]}}  "
        f"{'STATUS':<{w[3]}}  "
        f"{metric_label:<{w[4]}}  "
        f"{'TIMESTAMP':<{w[5]}}"
    )
    sep = "─" * len(header)
    print(_c(sep, _DIM))
    print(_c(header, _BOLD))
    print(_c(sep, _DIM))

    for row in rows:
        short_id = row["id"][:8]
        provider = _trunc(row["provider"], w[1])
        model    = _trunc(row["model"], w[2])
        ts       = _fmt_ts(row["timestamp"])

        raw_status  = row["status"]
        colored_status = _status_colored(raw_status)
        # Pad using raw length so ANSI codes don't eat into next column
        status_col  = colored_status + " " * max(0, w[3] - len(raw_status))

        colored_id  = _c(short_id, _CYAN)
        id_col      = colored_id + " " * max(0, w[0] - len(short_id))

        if error_mode:
            metric = _trunc(row["error_message"], w[4])
            metric = _c(metric, _RED) if metric != "—" else metric
        else:
            lms = row["latency_ms"]
            metric = f"{lms} ms" if lms is not None else "—"

        print(
            f"{id_col}  "
            f"{provider:<{w[1]}}  "
            f"{model:<{w[2]}}  "
            f"{status_col}  "
            f"{metric:<{w[4]}}  "
            f"{ts}"
        )

    print(_c(sep, _DIM))
    print(f"{len(rows)} row(s) shown  (--limit {args.limit})")


# ---------------------------------------------------------------------------
# Command: show
# ---------------------------------------------------------------------------

_FIELD_W = 18   # label column width in detail view


def _print_detail(row: sqlite3.Row) -> None:
    d = dict(row)
    sep  = "─" * 64
    sep2 = "╌" * 64

    print()
    print(_c(sep, _DIM))
    print(_c(f"  Trace  {d['id']}", _BOLD))
    print(_c(sep, _DIM))

    # Core metadata
    fields = [
        ("provider",          d["provider"]),
        ("model",             d["model"]),
        ("status",            _status_colored(d["status"])),
        ("timestamp",         _fmt_ts(d["timestamp"])),
        ("latency_ms",        f"{d['latency_ms']} ms" if d["latency_ms"] is not None else "—"),
        ("prompt_tokens",     str(d["prompt_tokens"])    if d["prompt_tokens"]    is not None else "—"),
        ("completion_tokens", str(d["completion_tokens"]) if d["completion_tokens"] is not None else "—"),
        ("user_id",           d["user_id"] or "—"),
    ]
    for label, value in fields:
        print(f"  {_c(label + ':', _BOLD):<{_FIELD_W + 9}}  {value}")

    # Error message (prominent if present)
    if d["status"] == "error" and d["error_message"]:
        print()
        print(f"  {_c('error_message:', _RED + _BOLD)}")
        print(f"  {_c(d['error_message'], _RED)}")

    # Request JSON
    print()
    print(_c(sep2, _DIM))
    print(_c("  request_json", _BOLD))
    print(_c(sep2, _DIM))
    print(_pretty_json(d["request_json"]))

    # Response JSON
    print()
    print(_c(sep2, _DIM))
    print(_c("  response_json", _BOLD))
    print(_c(sep2, _DIM))
    if d["response_json"] is None:
        print(_c("  (no response captured — see error_message)", _DIM))
    else:
        print(_pretty_json(d["response_json"]))

    print(_c(sep, _DIM))
    print()


def cmd_show(args: argparse.Namespace) -> None:
    conn = _connect(getattr(args, "db", None))

    # --last shortcut (or no id given)
    id_or_prefix = getattr(args, "id_or_prefix", None)
    if args.last or not id_or_prefix:
        row = conn.execute(
            "SELECT * FROM traces ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        conn.close()
        if row is None:
            print("No traces in database.", file=sys.stderr)
            sys.exit(1)
        _print_detail(row)
        return

    # Prefix / full-id lookup
    matches = conn.execute(
        "SELECT * FROM traces WHERE id LIKE ? ORDER BY timestamp DESC",
        (id_or_prefix + "%",),
    ).fetchall()
    conn.close()

    if len(matches) == 0:
        print(
            f"No trace found matching prefix {id_or_prefix!r}.",
            file=sys.stderr,
        )
        sys.exit(1)

    if len(matches) > 1:
        print(
            f"{len(matches)} traces match prefix {id_or_prefix!r}. "
            "Be more specific:",
            file=sys.stderr,
        )
        for m in matches:
            print(f"  {m['id'][:8]}  {_fmt_ts(m['timestamp'])}  {m['provider']}/{m['model']}",
                  file=sys.stderr)
        sys.exit(1)

    _print_detail(matches[0])


# ---------------------------------------------------------------------------
# Command: clear  (destructive — requires explicit confirmation)
# ---------------------------------------------------------------------------


def cmd_clear(args: argparse.Namespace) -> None:
    import time as _time  # local import to keep top-level imports minimal

    cli_db = getattr(args, "db", None)
    conn = _connect(cli_db)

    # ---- build WHERE clause ------------------------------------------------
    where_clauses: list[str] = []
    params: list = []
    desc_parts: list[str] = []

    if args.status:
        where_clauses.append("status = ?")
        params.append(args.status)
        desc_parts.append(f"{args.status} ")

    if args.before is not None:
        if args.before <= 0:
            print("--before must be a positive number of days.", file=sys.stderr)
            conn.close()
            sys.exit(1)
        cutoff = int(_time.time()) - int(args.before * 86400)
        where_clauses.append("timestamp < ?")
        params.append(cutoff)
        desc_parts.append(f"older-than-{args.before}d ")

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    qualifier  = "".join(desc_parts).strip()   # e.g. "error older-than-7d"

    # ---- count what would be deleted ---------------------------------------
    count = conn.execute(
        f"SELECT COUNT(*) FROM traces {where_sql}", params
    ).fetchone()[0]

    if count == 0:
        noun = f"{qualifier} trace(s)" if qualifier else "trace(s)"
        print(f"No {noun} matched — nothing to delete.")
        conn.close()
        return

    # ---- confirmation ------------------------------------------------------
    noun       = f"{qualifier} trace(s)" if qualifier else "trace(s)"
    db_display = _resolve_db_path(cli_db).resolve()

    if not args.yes:
        try:
            answer = input(
                f"This will permanently delete {count} {noun} "
                f"from {db_display}.\nType 'yes' to confirm: "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled, no rows deleted.")
            conn.close()
            sys.exit(0)

        if answer != "yes":
            print("Cancelled, no rows deleted.")
            conn.close()
            sys.exit(0)

    # ---- delete ------------------------------------------------------------
    conn.execute(f"DELETE FROM traces {where_sql}", params)
    conn.commit()

    remaining = conn.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
    conn.close()

    print(
        _c(f"Deleted {count} {noun}. ", _RED, _BOLD)
        + f"{remaining} trace(s) remaining."
    )



# ---------------------------------------------------------------------------
# Command: purge  (destructively purges old traces based on retention)
# ---------------------------------------------------------------------------


def cmd_purge(args: argparse.Namespace) -> None:
    cli_db = getattr(args, "db", None)
    if cli_db:
        os.environ["LLM_INSPECTOR_CLI_DB_PATH"] = str(cli_db)

    from llm_inspector.retention import purge_old_traces, get_retention_days
    
    days = args.days if args.days is not None else get_retention_days()
    
    if days == 0:
        print("[llm-inspector] Retention is set to keep forever (0 days). No traces to purge.")
        return
        
    res = purge_old_traces(dry_run=True, days_override=days)
    count = res["deleted"]
    
    print(f"[llm-inspector] Retention policy: {days} days.")
    print(f"[llm-inspector] This will delete {count} trace(s) (and related evaluation/annotation records) older than {days} days.")
    
    if args.dry_run:
        print("[llm-inspector] Dry run. No changes made.")
        return
        
    if count == 0:
        print("[llm-inspector] No traces to purge.")
        return
        
    if not args.yes:
        try:
            ans = input("Proceed? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled, no rows deleted.")
            sys.exit(0)
        if ans not in ("y", "yes"):
            print("Aborted.")
            sys.exit(0)
            
    res = purge_old_traces(dry_run=False, days_override=days)
    print(f"[llm-inspector] Purge complete. Deleted {res['deleted']} trace(s).")


# ---------------------------------------------------------------------------
# Command: ui  (starts the FastAPI dashboard)
# ---------------------------------------------------------------------------


def _is_loopback_host(host: str) -> bool:
    """Return True if *host* is a loopback hostname or IP address."""
    h = host.strip().lower()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if h in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def cmd_ui(args: argparse.Namespace) -> None:
    try:
        import uvicorn
    except ImportError:
        print(
            "uvicorn is required to run the dashboard.\n"
            "Install it with:  pip install uvicorn",
            file=sys.stderr,
        )
        sys.exit(1)

    host = (args.host or "127.0.0.1").strip()
    port = args.port

    token = getattr(args, "token", None)
    if token is not None:
        token = token.strip() or None

    generated_token = False
    if not token and getattr(args, "generate_token", False):
        token = secrets.token_urlsafe(32)
        generated_token = True

    if not token:
        env_token = os.environ.get("LLM_INSPECTOR_TOKEN", "").strip()
        if env_token:
            token = env_token

    is_loopback = _is_loopback_host(host)
    if not is_loopback and not token:
        print(
            f"[llm-inspector] ERROR: Refusing to bind to non-loopback host '{host}' "
            "without authentication.\n"
            "Provide a token with --token <SECRET>, --generate-token, or "
            "LLM_INSPECTOR_TOKEN.",
            file=sys.stderr,
        )
        sys.exit(1)

    cli_db = getattr(args, "db", None)
    if cli_db:
        os.environ["LLM_INSPECTOR_CLI_DB_PATH"] = str(cli_db)

    os.environ["LLM_INSPECTOR_HOST"] = host
    if token:
        os.environ["LLM_INSPECTOR_TOKEN"] = token

    if not is_loopback:
        print(
            "\n" + "=" * 72 + "\n"
            f"[llm-inspector] WARNING: Binding dashboard to non-loopback host '{host}'.\n"
            "Anyone with network access and the auth token can view captured traces\n"
            "and replay prompts using your configured provider API keys.\n"
            "Set LLM_INSPECTOR_ALLOWED_HOSTS if connecting via a specific hostname/IP,\n"
            "and place behind TLS (HTTPS) on untrusted networks.\n"
            + "=" * 72,
            file=sys.stderr,
        )

    display_host = "localhost" if is_loopback else host
    url = f"http://{display_host}:{port}"

    print(f"[llm-inspector] Starting dashboard at {url}")
    if generated_token and token:
        print(f"[llm-inspector] Generated auth token (shown once): {token}")
    elif token:
        print("[llm-inspector] Authentication enabled (Bearer token or login cookie required).")
    print("[llm-inspector] Press Ctrl+C to stop.\n")

    if not args.no_browser:
        import threading
        import time
        import webbrowser

        def _open_browser() -> None:
            time.sleep(1.5)
            webbrowser.open(url)

        threading.Thread(target=_open_browser, daemon=True).start()

    uvicorn.run(
        "llm_inspector.server:app",
        host=host,
        port=port,
        log_level="info",
    )


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    db_parent = argparse.ArgumentParser(add_help=False)
    db_parent.add_argument(
        "--db", type=str, default=None, metavar="PATH",
        help="Path to SQLite trace database (overrides LLM_INSPECTOR_DB_PATH).",
    )

    parser = argparse.ArgumentParser(
        prog="llm-inspector",
        description="CLI for llm_inspector traces (list, show, clear, purge, ui).",
    )
    parser.add_argument(
        "--db", dest="top_db", type=str, default=None, metavar="PATH",
        help="Path to SQLite trace database (overrides LLM_INSPECTOR_DB_PATH).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # ---- list --------------------------------------------------------------
    p_list = sub.add_parser("list", parents=[db_parent], help="Print a compact table of recent traces.")
    p_list.add_argument("--limit",    type=int, default=20,  metavar="N",
                        help="Max rows to show (default: 20)")
    p_list.add_argument("--provider", type=str, default=None, metavar="NAME",
                        help="Filter by provider (e.g. openai, anthropic, gemini)")
    p_list.add_argument("--status",   type=str, default=None,
                        choices=["ok", "error"],
                        help="Filter by status (ok or error)")

    # ---- show --------------------------------------------------------------
    p_show = sub.add_parser("show", parents=[db_parent], help="Show full detail for one trace.")
    p_show.add_argument("id_or_prefix", nargs="?", default=None,
                        metavar="ID",
                        help="Full trace id or unique prefix (≥8 chars). "
                             "Omit to show the most recent trace.")
    p_show.add_argument("--last", action="store_true",
                        help="Show the most recent trace (same as omitting ID).")

    # ---- clear -------------------------------------------------------------
    p_clear = sub.add_parser(
        "clear",
        parents=[db_parent],
        help="Delete traces from the database (destructive — requires confirmation).",
    )
    p_clear.add_argument(
        "--status", type=str, default=None,
        choices=["ok", "error"],
        help="Only delete traces with this status.",
    )
    p_clear.add_argument(
        "--before", type=float, default=None, metavar="DAYS",
        help="Only delete traces older than DAYS days.",
    )
    p_clear.add_argument(
        "--yes", "-y", action="store_true",
        help="Skip confirmation prompt (for scripting/CI).",
    )

    # ---- purge -------------------------------------------------------------
    p_purge = sub.add_parser(
        "purge",
        parents=[db_parent],
        help="Purge old traces based on retention window.",
    )
    p_purge.add_argument(
        "--days", type=int, default=None, metavar="N",
        help="Override retention period in days for this run.",
    )
    p_purge.add_argument(
        "--dry-run", action="store_true",
        help="Show what would be deleted without actually deleting.",
    )
    p_purge.add_argument(
        "--yes", "-y", action="store_true",
        help="Skip confirmation prompt.",
    )

    # ---- ui ----------------------------------------------------------------
    p_ui = sub.add_parser(
        "ui",
        parents=[db_parent],
        help="Start the web dashboard (FastAPI + uvicorn) and open a browser.",
    )
    p_ui.add_argument(
        "--host", type=str, default="127.0.0.1", metavar="HOST",
        help="Host to bind to (default: 127.0.0.1). Non-loopback requires auth token.",
    )
    p_ui.add_argument(
        "--port", type=int, default=8765, metavar="PORT",
        help="Port to listen on (default: 8765).",
    )
    p_ui.add_argument(
        "--token", type=str, default=None, metavar="TOKEN",
        help="Authentication token (or set LLM_INSPECTOR_TOKEN env var).",
    )
    p_ui.add_argument(
        "--generate-token", action="store_true",
        help="Generate a random authentication token and print it once at startup.",
    )
    p_ui.add_argument(
        "--no-browser", action="store_true",
        help="Don't open the browser automatically.",
    )

    return parser


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = _build_parser()
    args   = parser.parse_args()

    effective_db = getattr(args, "db", None) or getattr(args, "top_db", None)
    args.db = effective_db
    if effective_db:
        os.environ["LLM_INSPECTOR_CLI_DB_PATH"] = str(effective_db)

    if args.command == "list":
        cmd_list(args)
    elif args.command == "show":
        cmd_show(args)
    elif args.command == "clear":
        cmd_clear(args)
    elif args.command == "purge":
        cmd_purge(args)
    elif args.command == "ui":
        cmd_ui(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
