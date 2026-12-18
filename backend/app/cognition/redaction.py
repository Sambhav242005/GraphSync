"""Mask common credentials without changing excerpt character offsets."""

import re

FIELD_NAME = r"[a-zA-Z_][a-zA-Z0-9_.-]{0,95}"
ASSIGNMENT = rf"""(?<![\w.-])(?P<key>"{FIELD_NAME}"|'{FIELD_NAME}'|{FIELD_NAME})[ \t]*[:=][ \t]*"""
QUOTED_VALUE = r""""(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*'"""

_ASSIGNMENTS = re.compile(ASSIGNMENT)
_QUOTED = re.compile(QUOTED_VALUE)
_SECRETS = re.compile(
    r"\b(?:github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|"
    r"AIza[A-Za-z0-9_-]{35}|sk-(?:proj-)?[A-Za-z0-9_-]{20,}|"
    r"xox[baprs]-[A-Za-z0-9-]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16}|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)(?![A-Za-z0-9_-])"
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S)
_AUTH = re.compile(r"""(?i)\b(?:bearer|basic)[ \t]+([^\s,;'"\\]+)""")
_URI = re.compile(r"://([^/\s:@]+:[^/\s@]+)@")
_SENSITIVE_SUFFIXES = (
    "password", "passwd", "passphrase", "pwd", "apikey", "accesskey", "privatekey", "signingkey",
    "token", "secret", "authorization", "credential", "credentials", "cookie", "sessionid", "connectionstring",
)


def sensitive_field(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", key.casefold())
    return normalized.endswith(_SENSITIVE_SUFFIXES)


_SYMBOL_COMPARISON = re.compile(r"=[ \t]*[A-Z]\w*(?:\.[A-Za-z_]\w*)+[ \t]*(?:[]),:]|$)", re.M)


def redact_excerpt(text: str) -> tuple[str, tuple[tuple[int, int], ...]]:
    ranges = [match.span() for pattern in (_SECRETS, _PRIVATE_KEY) for match in pattern.finditer(text)]
    ranges.extend(match.span(1) for pattern in (_AUTH, _URI) for match in pattern.finditer(text))
    for field in _ASSIGNMENTS.finditer(text):
        if not sensitive_field(field["key"]):
            continue
        start = field.end()
        # A predicate comparing a variable with a qualified symbol (for
        # example, "if token == Kind.Name") does not assign a credential.
        # Keep masking literals, malformed assignments and secret patterns.
        if (text[start:start + 1] == "=" and text[start-1] == "="
                and re.search(r"\b(?:if|elif|while|assert|and|or)[ \t]+$", text[max(0, field.start()-32):field.start()])
                and _SYMBOL_COMPARISON.match(text, start)):
            continue
        while start < len(text) and text[start] in "\r\n \t":
            start += 1
        quoted = _QUOTED.match(text, start)
        if quoted:
            ranges.append((start + 1, quoted.end() - 1))
        else:
            # A malformed or unquoted secret can include whitespace. Mask the rest of its line.
            stop = text.find("\n", start)
            ranges.append((start, len(text) if stop < 0 else stop))

    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    parts = []
    offset = 0
    for start, end in merged:
        parts.extend((text[offset:start], "*" * (end - start)))
        offset = end
    parts.append(text[offset:])
    return "".join(parts), tuple(merged)
