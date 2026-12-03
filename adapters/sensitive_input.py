"""Conservative, local-only screening before native input leaves its source app.

This is a heuristic for obvious secret literals and requests, not a guarantee
that arbitrary source text contains no secrets. It never redacts or mutates
input: a match leaves the complete request in the source app's native UI.
"""
import re


_NAME = (
    r"password|passwd|passphrase|(?:api|access|secret)[ _-]?key|"
    r"(?:access|refresh|auth|authentication|id)[ _-]?token|client[ _-]?secret|"
    r"private[ _-]?key|recovery[ _-]?(?:code|key)|seed[ _-]?phrase|"
    r"one[ _-]?time[ _-]?(?:code|password)|otp|credentials?|secret|token"
)
_CREDENTIAL_KEY = re.compile(r"^(?:" + _NAME + r"|authorization)$", re.IGNORECASE)
_REFERENCE_PATTERN = (
    r"(?:\$[A-Za-z_][A-Za-z0-9_]*|\$\{[A-Za-z_][A-Za-z0-9_]*\}|"
    r"%[A-Za-z_][A-Za-z0-9_]*%|\{\{\s*[A-Za-z_][A-Za-z0-9_.]*\s*\}\}|"
    r"(?:os\.environ|process\.env)\.[A-Za-z_][A-Za-z0-9_]*|"
    r"os\.environ\[[\"'][A-Za-z_][A-Za-z0-9_]*[\"']\])"
)
_ASSIGNMENT = re.compile(
    r"(?<![\w])(?:[\"']?)(?:" + _NAME + r")(?:[\"']?)"
    r"\s*[:=]\s*(?P<value>" + _REFERENCE_PATTERN +
    r"|\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;}\])]+)",
    re.IGNORECASE,
)
_LITERAL = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|"
    r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{12,}|"
    r"\bgh[pousr]_[A-Za-z0-9]{16,}|\bgithub_pat_[A-Za-z0-9_]{16,}|"
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|"
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
    re.IGNORECASE,
)
_BEARER = re.compile(r"\bbearer\s+([^\s\"'<>;,]+)", re.IGNORECASE)
_AUTH_HEADER = re.compile(
    r"\bauthorization[\"']?\s*[:=]\s*[\"']?\s*(?:basic|token)\s+([^\s\"'<>;,]+)",
    re.IGNORECASE,
)
_CREDENTIAL_URL = re.compile(
    r"\b[a-z][a-z0-9+.-]*://[^\s/:@]+:([^\s/@]+)@", re.IGNORECASE
)
_REFERENCE = re.compile(_REFERENCE_PATTERN)
_PLACEHOLDERS = {
    "redacted", "<redacted>", "[redacted]", "replace_me", "your_api_key",
    "your_token", "your_password", "your_secret", "<api_key>", "<token>",
    "<password>", "<secret>", "<private_key>",
}
_HARMLESS_SUFFIX = r"(?![ \t]+(?:count|budget|limit|path|file|variable|identifier|name|type|schema|scope)\b)"
_REQUEST = re.compile(
    r"\b(?:enter|provide|paste|type|supply|share|send|give|reveal|disclose|confirm)\s+"
    r"(?:(?:me|us)\s+)?(?:(?:your|the|my|our|an?|actual|current|new|existing|"
    r"saved|production|personal|login|account)\s+){0,3}(?:" + _NAME + r")\b" + _HARMLESS_SUFFIX +
    r"|\b(?:what(?:'s| is)|tell (?:me|us))\s+(?:(?:your|the|my|our)\s+)(?:" + _NAME + r")\b" + _HARMLESS_SUFFIX,
    re.IGNORECASE,
)
_LABEL_KEYS = {"question", "header", "label", "prompt", "title"}
_SECRET_LABEL = re.compile(r"^(?:" + _NAME + r")(?:\s+(?:needed|required|please|value))?[?!:.\s]*$", re.IGNORECASE)


def _literal_value(value):
    """A complete environment reference/explicit placeholder is not a literal."""
    if not isinstance(value, str):
        return False
    text = value.strip().strip("\"'").strip()
    if not text or text.casefold() in _PLACEHOLDERS or re.fullmatch(r"\*{3,}", text):
        return False
    return _REFERENCE.fullmatch(text) is None


def _sensitive_text(text):
    if _LITERAL.search(text) or _REQUEST.search(text):
        return True
    if any(_literal_value(match.group(1)) for match in _BEARER.finditer(text)):
        return True
    if any(_literal_value(match.group(1)) for match in _AUTH_HEADER.finditer(text)):
        return True
    if any(_literal_value(match.group(1)) for match in _CREDENTIAL_URL.finditer(text)):
        return True
    return any(_literal_value(match.group("value")) for match in _ASSIGNMENT.finditer(text))


def contains_sensitive_input(value):
    """Inspect every nested input value without logging, changing or truncating it."""
    if isinstance(value, str):
        return _sensitive_text(value)
    if isinstance(value, list):
        return any(contains_sensitive_input(item) for item in value)
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                if _sensitive_text(key):
                    return True
                if _CREDENTIAL_KEY.fullmatch(key):
                    literal = item
                    if key.casefold() == "authorization" and isinstance(item, str):
                        scheme = re.fullmatch(r"(?:bearer|basic|token)\s+(.+)", item.strip(), re.IGNORECASE)
                        if scheme:
                            literal = scheme.group(1)
                    if _literal_value(literal):
                        return True
                if (key.casefold() in _LABEL_KEYS and isinstance(item, str)
                        and _SECRET_LABEL.fullmatch(item.strip())):
                    return True
            if contains_sensitive_input(item):
                return True
    return False
