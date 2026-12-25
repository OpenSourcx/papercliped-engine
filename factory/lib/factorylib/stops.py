"""Why a model stopped, in one word and in Factory's own words.

    QUOTA_WORDS, APPROVAL_WORDS, TRUST_WORDS    what a CLI prints when it stops for that
    why_text(kind)      the sentence the board may show. A provider's own message is a diagnostic: it can
                        carry a prompt, a path, a key or a customer's text, so it is never served
"""

import re

QUOTA_WORDS = re.compile(r"(usage limit|rate limit|quota|429|too many requests|out of credit|"
                         r"insufficient_quota|overloaded|resource[_ ]exhausted)", re.I)
APPROVAL_WORDS = re.compile(r"(approval[_ ]request|requires approval|needs approval|ask(ing)? for approval|"
                            r"permission (request|denied|prompt)|allow (this )?(command|edit|tool)|"
                            r"\[y/n\]|\(y/n\)|press enter to|sandbox denied|operation not permitted by sandbox)", re.I)
TRUST_WORDS = re.compile(r"(trust (this|the) (directory|folder|project|workspace)|not a trusted|untrusted (directory|project)|"
                         r"do you (want to )?trust|sign in|log ?in to|not logged in|authenticate|no credentials found)", re.I)
# What a model's failure is called, in the factory's own words. usage.jsonl is an
# artifact the board serves, so a provider's own message never goes in it: it is a
# diagnostic, it can carry a prompt, a path, a key or a customer's text, and none of
# that belongs in a file a phone can fetch. The provider's words still go to stderr,
# which the runner keeps in the job's worker log, and that is not served.
WHY = {
    "quota": "it hit a usage or rate limit",
    "timeout": "it stopped responding and the attempt timed out",
    "permission": "a tool action needed a permission nobody could answer",
    "trust": "it asked to trust this folder before it would run",
    "skipped": "it wasn't available to this install",
    "refused": "its answer couldn't be used and was sent back once",
    "failed": "it failed",
}


def why_text(kind):
    return WHY.get(kind or "failed", WHY["failed"])
