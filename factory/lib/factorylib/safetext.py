"""Text from an agent or from shared memory, made safe to keep and to show.

    redact(text)            (the text without secrets, whether it must not be kept at all)
    untrusted(text, cap)    one line that can't pass for a heading, a fence or a tag
    words(text)             the words in it, to compare two notes
"""

import re

REDACTIONS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), None),
    (re.compile(r"\b(sk-(?:ant-|proj-|or-)?[A-Za-z0-9_-]{16,})"), "[redacted key]"),
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), "[redacted token]"),
    (re.compile(r"\b(xox[abprs]-[A-Za-z0-9-]{10,})"), "[redacted token]"),
    (re.compile(r"\b((?:AKIA|ASIA)[A-Z0-9]{16})\b"), "[redacted key]"),
    (re.compile(r"\b(AIza[A-Za-z0-9_-]{30,})"), "[redacted key]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "[redacted token]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{12,}"), r"\1 [redacted]"),
    (re.compile(r"(?i)\b([\w-]*(?:password|passwd|secret|token|api[_-]?key|apikey|auth)[\w-]*)\s*[:=]\s*\S+"),
     r"\1=[redacted]"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@"), r"\1[redacted]@"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[redacted email]"),
    (re.compile(r"\b[A-Fa-f0-9]{40,}\b|\b[A-Za-z0-9+_-]{48,}={0,2}"), "[redacted]"),
]


# A key or token by its look alone. Narrower than REDACTIONS: these are refused or cut in one-line text.
KEY_SHAPES = (r"gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|sk-[A-Za-z0-9]{10,}|"
              r"AKIA[0-9A-Z]{8,}|xox[baprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY|"
              r"ey[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")


def redact(text):
    """(text, skipped): secrets replaced, or skipped=True when the text holds a
    private key and must not be kept at all."""
    out = str(text or "")
    for pattern, repl in REDACTIONS:
        if repl is None:
            if pattern.search(out):
                return "", True
            continue
        out = pattern.sub(repl, out)
    return out, False


def untrusted(text, cap=300):
    """Recalled text made safe to show: one line, no markup that could pass for a
    heading, a fence or a tag, cut at `cap`."""
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    t = t.replace("`", "'").replace("<", "‹").replace(">", "›")
    t = re.sub(r"^[#>*\-\s]+", "", t)
    return t if len(t) <= cap else t[:cap].rstrip() + "…"


def words(text):
    return set(re.findall(r"[a-z0-9]{3,}", str(text or "").lower()))
