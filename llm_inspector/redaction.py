import re

BUILTIN_PATTERNS = {
    "email":       r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+',
    "phone":       r'\b(\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b',
    "credit_card": r'\b(?:\d{4}[-\s]?){3}\d{4}\b',
    "ssn":         r'\b\d{3}-\d{2}-\d{4}\b',
    "api_key":     r'\b(sk-[a-zA-Z0-9]{20,}|AIza[a-zA-Z0-9_-]{35})\b',
    "ip_address":  r'\b(?:\d{1,3}\.){3}\d{1,3}\b',
}

REDACTION_PLACEHOLDER = "[REDACTED]"

def _get_active_patterns() -> list:
    """
    Build the list of active regex patterns from current config.
    """
    from llm_inspector.config import get
    patterns = []
    
    builtin_flags = {
        "redact_emails":       BUILTIN_PATTERNS["email"],
        "redact_phones":       BUILTIN_PATTERNS["phone"],
        "redact_credit_cards": BUILTIN_PATTERNS["credit_card"],
        "redact_ssns":         BUILTIN_PATTERNS["ssn"],
        "redact_api_keys":     BUILTIN_PATTERNS["api_key"],
        "redact_ip_addresses": BUILTIN_PATTERNS["ip_address"],
    }
    for flag, pattern in builtin_flags.items():
        if get(flag):
            patterns.append(pattern)
            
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
        
    patterns = _get_active_patterns()
    if not patterns:
        return text, False
        
    was_redacted = False
    current_text = text
    
    for pattern in patterns:
        try:
            compiled = re.compile(pattern)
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
    Apply redaction to an event dict before it is enqueued.
    """
    try:
        event["redacted"] = 0
        
        req_json = event.get("request_json")
        if isinstance(req_json, str) and req_json:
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
                
    except Exception:
        # fail-open: return original event unmodified if anything crashes
        pass
        
    return event
