"""Secret detection and redaction. Used by memory (refuse to store) and audit (redact details)."""
import re

_PATTERNS = [
    r"sk-[A-Za-z0-9_\-]{16,}",
    r"sk-ant-[A-Za-z0-9_\-]{16,}",
    r"AIza[0-9A-Za-z_\-]{30,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"gsk_[A-Za-z0-9]{20,}",          # Groq
    r"xai-[A-Za-z0-9]{20,}",          # xAI
    r"xox[abprs]-[A-Za-z0-9\-]{10,}",
    r"AKIA[0-9A-Z]{16}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}",
    r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token)\b\s*[:=]\s*\S{6,}",
]
SECRET_RE = [re.compile(p) for p in _PATTERNS]
_SENSITIVE_KEY = re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|credential)")


def contains_secret(text: str) -> bool:
    return any(p.search(text or "") for p in SECRET_RE)


def redact_text(text: str) -> str:
    for p in SECRET_RE:
        text = p.sub("[REDACTED]", text)
    return text


def redact(obj):
    """Recursively redact secrets in dict/list/str structures."""
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if _SENSITIVE_KEY.search(str(k)) else redact(v)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj
