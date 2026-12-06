import functools
import json
import re

BUILTIN_PATTERNS = {
    "email":       r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+',
    "phone":       r'\b(\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b',
    "credit_card": r'\b(?:\d{4}[-\s]?){3}\d{4}\b',
    "ssn":         r'\b\d{3}-\d{2}-\d{4}\b',
    "api_key": (
        r'(?i:\bBearer\s+[A-Za-z0-9._~+/=-]{8,}'
        r'|\bAuthorization\s*:\s*(?:(?:Bearer|Basic|Token|ApiKey)\s+)?[A-Za-z0-9._~+/=-]{8,})'
        r'|\b(?:'
        r'sk-(?:proj|ant|or)-[a-zA-Z0-9_-]{16,}'
        r'|sk-[a-zA-Z0-9]{20,}'
        r'|AIza[a-zA-Z0-9_-]{35}'
        r'|gsk_[a-zA-Z0-9_-]{20,}'
        r'|xai-[a-zA-Z0-9_-]{20,}'
        r'|gh[po]_[a-zA-Z0-9]{20,}'
        r'|github_pat_[a-zA-Z0-9_]{20,}'
        r'|(?:AKIA|ASIA)[0-9A-Z]{16}'
        r'|xox[baprs]-[a-zA-Z0-9-]{10,}'
        r'|eyJ[A-Za-z0-9_-]{4,}\.eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}'
        r')\b'
    ),
    "ip_address":  r'\b(?:\d{1,3}\.){3}\d{1,3}\b',
}

REDACTION_PLACEHOLDER = "[REDACTED]"

_SENSITIVE_FIELD_KEYS = frozenset({
    "api_key",
    "api-key",
    "x-api-key",
    "x-goog-api-key",
    "x-auth-token",
    "authorization",
    "proxy-authorization",
})
_HEADER_CONTAINER_KEYS = frozenset({"headers", "default_headers", "extra_headers"})


def _is_sensitive_header_name(name: str) -> bool:
    low = name.lower()
    if low in _SENSITIVE_FIELD_KEYS:
        return True
    return any(tok in low for tok in ("auth", "key", "token", "secret"))


def _scrub_sensitive_obj(obj) -> bool:
    """Recursively redact sensitive keys/headers in parsed JSON payloads in place."""
    changed = False
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if not isinstance(k, str):
                continue
            low = k.lower()
            if low in _SENSITIVE_FIELD_KEYS:
                if isinstance(v, str) and v and v != REDACTION_PLACEHOLDER:
                    obj[k] = REDACTION_PLACEHOLDER
                    changed = True
            elif low in _HEADER_CONTAINER_KEYS and isinstance(v, dict):
                for hk, hv in list(v.items()):
                    if (
                        isinstance(hk, str)
                        and _is_sensitive_header_name(hk)
                        and isinstance(hv, str)
                        and hv
                        and hv != REDACTION_PLACEHOLDER
                    ):
                        v[hk] = REDACTION_PLACEHOLDER
                        changed = True
            elif isinstance(v, (dict, list)):
                if _scrub_sensitive_obj(v):
                    changed = True
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)) and _scrub_sensitive_obj(item):
                changed = True
    return changed


def _redact_json_fields(raw_json: str) -> tuple[str, bool]:
    """Redact structured api_key and auth header fields inside a JSON string."""
    try:
        from llm_inspector.config import get
        if not get("redact_api_keys"):
            return raw_json, False
        parsed = json.loads(raw_json)
        if not isinstance(parsed, (dict, list)):
            return raw_json, False
        if _scrub_sensitive_obj(parsed):
            return json.dumps(parsed, default=str), True
    except Exception:
        pass
    return raw_json, False


@functools.lru_cache(maxsize=64)
def _compile_combined_pattern(patterns_tuple: tuple[str, ...]) -> re.Pattern:
    """Compile multiple builtin regexes into a single-pass alternation."""
    return re.compile("|".join(f"(?:{p})" for p in patterns_tuple))


@functools.lru_cache(maxsize=128)
def _compile_single_pattern(pattern: str) -> re.Pattern:
    return re.compile(pattern)


def _get_active_builtin_patterns(text: str | None = None) -> tuple[str, ...]:
    """Build active builtin regex tuple, using cheap C substring pre-checks when possible."""
    from llm_inspector.config import get

    patterns: list[str] = []
    if get("redact_emails") and (text is None or "@" in text):
        patterns.append(BUILTIN_PATTERNS["email"])
    if get("redact_phones"):
        patterns.append(BUILTIN_PATTERNS["phone"])
    if get("redact_credit_cards"):
        patterns.append(BUILTIN_PATTERNS["credit_card"])
    if get("redact_ssns") and (text is None or "-" in text):
        patterns.append(BUILTIN_PATTERNS["ssn"])
    if get("redact_api_keys"):
        patterns.append(BUILTIN_PATTERNS["api_key"])
    if get("redact_ip_addresses") and (text is None or "." in text):
        patterns.append(BUILTIN_PATTERNS["ip_address"])
    return tuple(patterns)


def _get_active_patterns() -> list:
    """
    Build the list of active regex patterns from current config.
    """
    from llm_inspector.config import get

    patterns = list(_get_active_builtin_patterns())
    custom = get("custom_redact_patterns") or []
    if isinstance(custom, list):
        patterns.extend(custom)
    return patterns


def redact_text(text: str) -> tuple[str, bool]:
    """
    Apply all active redaction patterns to a string.
    Returns (redacted_text, was_redacted: bool).
    """
    if not isinstance(text, str) or not text:
        return text, False

    from llm_inspector.config import get

    builtin_tuple = _get_active_builtin_patterns(text)
    custom = get("custom_redact_patterns") or []
    custom_list = custom if isinstance(custom, list) else []

    if not builtin_tuple and not custom_list:
        return text, False

    was_redacted = False
    current_text = text

    if builtin_tuple:
        try:
            compiled = _compile_combined_pattern(builtin_tuple)
            new_text, count = compiled.subn(REDACTION_PLACEHOLDER, current_text)
            if count > 0:
                was_redacted = True
                current_text = new_text
        except Exception:
            for pattern in builtin_tuple:
                try:
                    new_text, count = _compile_single_pattern(pattern).subn(
                        REDACTION_PLACEHOLDER, current_text
                    )
                    if count > 0:
                        was_redacted = True
                        current_text = new_text
                except Exception:
                    pass

    for pattern in custom_list:
        try:
            compiled = _compile_single_pattern(pattern)
            new_text, count = compiled.subn(REDACTION_PLACEHOLDER, current_text)
            if count > 0:
                was_redacted = True
                current_text = new_text
        except Exception:
            # Wrap each pattern compilation/application to avoid crashing on invalid custom regex
            pass

    return current_text, was_redacted


def redact_event(event: dict) -> dict:
    """
    Apply redaction to an event dict in the caller thread before it is enqueued.
    """
    try:
        event["redacted"] = 1 if event.get("redacted") else 0

        req_json = event.get("request_json")
        if isinstance(req_json, str) and req_json:
            req_json, field_was_redacted = _redact_json_fields(req_json)
            if field_was_redacted:
                event["request_json"] = req_json
                event["redacted"] = 1
            redacted_req, req_was_redacted = redact_text(req_json)
            if req_was_redacted:
                event["request_json"] = redacted_req
                event["redacted"] = 1

        resp_json = event.get("response_json")
        if isinstance(resp_json, str) and resp_json:
            redacted_resp, resp_was_redacted = redact_text(resp_json)
            if resp_was_redacted:
                event["response_json"] = redacted_resp
                event["redacted"] = 1

        err_msg = event.get("error_message")
        if isinstance(err_msg, str) and err_msg:
            redacted_err, err_was_redacted = redact_text(err_msg)
            if err_was_redacted:
                event["error_message"] = redacted_err
                event["redacted"] = 1

    except Exception:
        # fail-open: return original event unmodified if anything crashes
        pass

    return event
