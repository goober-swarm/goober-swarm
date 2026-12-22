"""Pace a Goober's model requests inside one MCP turn so free tiers' per-minute limits hold (#174).

With tool calls, one turn is many model requests: the turn's first one, then one after every tool result. Free tiers
count requests (RPM) and tokens (TPM) per minute, and every request re-sends the whole conversation so far. A turn
that read a few files went over the limit part-way and was thrown away as RATE (#113: ~45 handoffs in 2 hours).

The swarm can't see the CLI's requests, but each tool call's result is what triggers the next one: holding the result
back until the window has room paces the requests. Limits come from the providers' own pages (see RULES). Standard
library only.
"""
import time
from collections import deque
from typing import Callable, Deque, Dict, Optional, Tuple

WINDOW = 60.0   # seconds: the per-minute limits' window
# (model prefix, keyed by "model" or "provider", requests/min, tokens/min (0 = not limited), tool-result cap in chars)
RULES = [
    # https://console.groq.com/docs/rate-limits (checked 2026-12-17): free plan 10 RPM / 8K TPM per model
    ("groq/", "model", 10, 8000, 4000),
    # https://openrouter.ai/docs/api-reference/limits: ":free" models 20 requests/minute per account
    ("openrouter/", "provider", 20, 0, 12000),
    # AI Studio's free limits are per project and not published as numbers: stay well under the usual 15 RPM
    ("google/", "model", 12, 0, 12000),
    ("cloudflare-workers-ai/", "model", 20, 0, 12000),
]
DEFAULT_CAP = 20000   # chars of one tool result for every other model
SAFETY = 0.9          # use 90% of a limit: the CLI's own requests (titles, retries) count too


def rule_for(model: str) -> Optional[Tuple[str, int, int, int]]:
    """(key, rpm, tpm, cap) for a model, or None when it isn't paced."""
    for prefix, by, rpm, tpm, cap in RULES:
        if (model or "").startswith(prefix):
            return (model if by == "model" else prefix, rpm, tpm, cap)
    return None


def result_cap(model: str) -> int:
    r = rule_for(model)
    return r[3] if r else DEFAULT_CAP


def tokens(chars: int) -> int:
    return max(1, int(chars) // 4)


class Pacer:
    """Requests per key in the last minute, as (time, tokens)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.hist: Dict[str, Deque[Tuple[float, int]]] = {}

    def _recent(self, key: str, now: float) -> Deque[Tuple[float, int]]:
        q = self.hist.setdefault(key, deque())
        while q and now - q[0][0] >= WINDOW: q.popleft()
        return q

    def note(self, model: str, toks: int):
        """A request of about `toks` tokens is being sent now."""
        if not (r := rule_for(model)): return
        self._recent(r[0], self.clock()).append((self.clock(), int(toks)))

    def wait(self, model: str, toks: int) -> float:
        """Seconds to hold back before a request of about `toks` tokens fits the limits (0 = now)."""
        if not (r := rule_for(model)): return 0.0
        key, rpm, tpm, _ = r
        now = self.clock()
        q = self._recent(key, now)
        need = 0.0
        max_req = max(1, int(rpm * SAFETY))
        if len(q) >= max_req:   # wait until enough old requests leave the window
            need = max(need, q[len(q) - max_req][0] + WINDOW - now)
        if tpm:
            budget = int(tpm * SAFETY)
            if toks >= budget:   # one request alone fills the minute: give it the whole minute to itself
                if q: need = max(need, q[-1][0] + WINDOW - now)
            else:
                used = sum(t for _, t in q)
                for at, t in q:   # oldest first: drop them until this request fits
                    if used + toks <= budget: break
                    used -= t
                    need = max(need, at + WINDOW - now)
        return max(0.0, need)
