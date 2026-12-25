"""Times as Factory writes them: UTC, to the second, like 2026-12-21T14:00:00Z.

    now()                   the time now
    ts(text, unknown=0.0)   seconds since 1970; `unknown` when the text isn't a time
"""

from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ts(text, unknown=0.0):
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return unknown
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()
