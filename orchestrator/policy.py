"""Policy system for Goober Swarm issue #55.

Policy is ADDITIVE and OBSERVATIONAL/LOG-ONLY.

- Does NOT block or enforce existing run mode (ask/all/off stays authoritative).
- Provides infrastructure for future enforcement if needed.
- Integrates with existing scrubber for JSONL auditing.
- All checks are observational: they record intent but never prevent action.

Manifests define permitted arguments / contexts per tool.  The `check()` function
returns a dict with status/reason/approval info — it never raises or blocks.
"""

import hashlib, json, os, time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from scrub import Scrubber

# ---------------------------------------------------------------------------
# Manifests: per-action-type permission schemas
# ---------------------------------------------------------------------------

MANIFESTS: Dict[str, dict] = {
    "RUN": {
        "description": "Run a shell command in the repo",
        "schema": {"cmd": str},
        "notes": "Observational only; run mode (ask/all/off) remains authoritative.",
    },
    "SERVE": {
        "description": "Start a dev server in the background",
        "schema": {"cmd": str, "port": int},
        "notes": "Observational only; run mode stays authoritative.",
    },
    "FETCH": {
        "description": "Fetch a web page as markdown",
        "schema": {"url": str},
        "notes": "Observational only.",
    },
    "WEB": {
        "description": "Search the web (DuckDuckGo)",
        "schema": {"query": str},
        "notes": "Observational only.",
    },
    "SHOT": {
        "description": "Render a page screenshot",
        "schema": {"target": str, "size": str, "steps": str},
        "notes": "Observational only.",
    },
    "GIT": {
        "description": "Git operations (status, commit, clone, etc.)",
        "schema": {"action": str, "message": str},
        "notes": "Observational only; run mode stays authoritative.",
    },
}


# ---------------------------------------------------------------------------
# Per-tool canonical hash + expiry tracking
# ---------------------------------------------------------------------------

# Key: <tool>:<canonical_hash>  ->  {"expires_at": float, "consumed": bool}
pending_approvals: Dict[str, dict] = {}

# Global scrubber instance for JSONL auditing
_scrubber: Optional[Scrubber] = None


def _hash_tool(tool: str, args: dict) -> str:
    """Compute a canonical hash for *tool* + *args* (order-independent where sensible)."""
    # Normalise: sort keys, serialize compact JSON, then SHA-256 truncated to 16 chars
    normalised = json.dumps(args, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(normalised.encode()).hexdigest()
    return f"{tool}:{digest[:16]}"


def _ensure_scrubber() -> Scrubber:
    global _scrubber
    if _scrubber is None:
        _scrubber = Scrubber()
    return _scrubber


# ---------------------------------------------------------------------------
# Core check function
# ---------------------------------------------------------------------------


def check(tool: str, args: dict, context: Optional[dict] = None) -> dict:
    """Observational policy check for *tool* + *args*.

    Defaults to deny (status="pending") but does NOT block or enforce.
    Returns a dict with ``status``, ``reason``, and ``approval`` info.

    The result is purely observational — the caller (run mode, ask/all/off)
    remains authoritative.  This function records intent for audit/logging.
    """

    manifest = MANIFESTS.get(tool)
    now = time.time()

    if not manifest:
        return {
            "status": "unknown",
            "reason": f"Unknown tool: {tool}",
            "approval": {"approved": False, "one_time_key": None, "expires_at": None},
        }

    # Build canonical key and check pending approvals
    key = _hash_tool(tool, args)
    entry = pending_approvals.get(key)

    # If already consumed, treat as denied/expired
    if entry and entry.get("consumed"):
        entry = None

    if entry and entry.get("expires_at", 0) > now:
        # One-time approval still available — consume it
        entry["consumed"] = True
        pending_approvals[key] = entry
        approved = True
    else:
        # No pending approval; observational deny (status="pending")
        approved = False

    # Emit JSONL audit entry via scrubber
    try:
        scrubber = _ensure_scrubber()
        audit_entry = {
            "tool": tool,
            "args": args,
            "status": "approved" if approved else "pending",
            "reason": (
                "one-time approval consumed"
                if approved
                else "observational deny (run mode authoritative)"
            ),
            "timestamp": now,
            "key": key,
        }
        # Scrub any secrets before logging
        scrubbed = scrubber.scrub(json.dumps(audit_entry))
        # Append to the single-line JSONL log
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as _f:
            _f.write(scrubbed + "\n")
    except Exception:  # pragma: no cover — best-effort auditing
        pass

    return {
        "status": "approved" if approved else "pending",
        "reason": "one-time approval consumed" if approved else "observational deny (run mode authoritative)",
        "approval": {
            "approved": approved,
            "one_time_key": key if approved else None,
            "expires_at": entry.get("expires_at") if entry else None,
        },
    }


# ---------------------------------------------------------------------------
# One-time approval granting
# ---------------------------------------------------------------------------


def approve(
    tool: str,
    args: dict,
    *,
    expires_in: float = 300,
    context: Optional[dict] = None,
) -> dict:
    """Grant a one-time approval for *tool* + *args*.

    After approval the pending_approvals entry is set with an expiry timestamp.
    The next call to ``check(tool, args)`` will consume it and return ``approved=True``.

    Returns the approval dict (key, expires_at) for the caller's reference.
    """

    key = _hash_tool(tool, args)
    now = time.time()
    expires_at = now + float(expires_in)

    pending_approvals[key] = {
        "expires_at": expires_at,
        "consumed": False,
    }

    return {
        "key": key,
        "expires_at": expires_at,
        "tool": tool,
        "args": args,
    }


# ---------------------------------------------------------------------------
# Manifest / introspection helpers
# ---------------------------------------------------------------------------


def manifest(tool: str) -> Optional[dict]:
    """Return the manifest dict for *tool*, or ``None`` when unknown."""
    return MANIFESTS.get(tool)


def all_manifests() -> Dict[str, dict]:
    """Return all tool manifests (read-only copy)."""
    return dict(MANIFESTS)


def log_path() -> Path:
    """Where the audit log goes: the swarm's own config folder (GOOBER_POLICY_LOG overrides it). Never the current
    folder, and nothing is written at import: in the VM the code folder is read-only, and opening
    .goober_swarm_policy.jsonl there at import stopped the orchestrator from starting at all (2026-12-17)."""
    return Path(os.environ.get("GOOBER_POLICY_LOG") or Path.home() / ".config" / "goober" / "policy.jsonl")
