"""robots.txt read the RFC 9309 way, for the collectors that fetch pages themselves (Flipkart, the Firecrawl store catalog).

urllib.robotparser keeps only the first `User-agent: *` group and drops the rest, so a rule in a later group (Flipkart's `Disallow: /search?`)
was missed. Here every group naming our agent is combined (or, if none does, every `*` group); `*` and a closing `$` work in paths; the longest
matching rule wins and Allow wins a tie. Same `can_fetch(agent, url)` call as RobotFileParser.
"""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

_UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _norm(s: str) -> str:
    """Percent-encoding made comparable (RFC 9309 2.2.2): %XX of an unreserved character decoded, anything non-ASCII encoded."""
    s = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m[1], 16)) if chr(int(m[1], 16)) in _UNRESERVED else m[0].upper(), s)
    return quote(s, safe="!$&'()*+,/:;=?@[]%")


def _agent(value: str) -> str:
    return value.split("/")[0].strip().lower()


class Robots:
    def __init__(self, text: str):
        self.groups: dict[str, list[tuple[int, bool, re.Pattern]]] = {}  # agent -> rules of every group naming it
        current: list[list] = []
        in_rules = False
        for line in text.splitlines():
            key, _, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if in_rules:  # a user-agent line after rules starts a new group
                    current, in_rules = [], False
                current.append(self.groups.setdefault(_agent(value), []))
            elif key in ("allow", "disallow") and current:
                in_rules = True
                if value:  # an empty Disallow allows everything: no rule
                    path = _norm(value)
                    pattern = re.compile(re.escape(path.removesuffix("$")).replace(r"\*", ".*") + ("$" if path.endswith("$") else ""))
                    for rules in current:
                        rules.append((len(path), key == "allow", pattern))

    def can_fetch(self, agent: str, url: str) -> bool:
        token = _agent(agent)
        rules = self.groups.get(token) if token in self.groups else self.groups.get("*", [])
        parts = urlsplit(url)
        path = _norm((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
        best = (-1, True)  # no matching rule: allowed
        for length, allow, pattern in rules:
            if (length, allow) > best and pattern.match(path):
                best = (length, allow)
        return best[1]
