"""Spans (plan step 18): one span per Goober turn, tool call and handoff, so every change to the swarm can be measured
instead of argued about. Standard library only.

Spans follow OpenTelemetry's shape (trace = task, span ids, parent, start/end, attributes) and are appended as JSON
lines to ~/.config/goober/traces/<task id>.jsonl. When OTEL_EXPORTER_OTLP_ENDPOINT is set (Langfuse, Arize Phoenix and
any OTLP collector accept it), a finished task's spans are also sent there as OTLP/HTTP JSON, best effort; optional
OTEL_EXPORTER_OTLP_HEADERS ("k=v,k2=v2") are added, e.g. for an API key.
"""
import hashlib
import json
import os
import secrets
import time
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

TRACE_DIR = Path.home() / ".config" / "goober" / "traces"
MAX_ATTR = 500   # characters per attribute value: traces hold no whole prompts or files


def _clip(v):
    if isinstance(v, (int, float, bool)) or v is None: return v
    return str(v)[:MAX_ATTR]


def new_id() -> str:
    return secrets.token_hex(8)


def trace_id(task_id: str) -> str:
    """A task's 32-hex trace id (stable, so spans written at different times join up)."""
    return hashlib.sha256(task_id.encode()).hexdigest()[:32]


class Tracer:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else TRACE_DIR

    def path(self, task_id: str) -> Path:
        safe = "".join(c for c in task_id if c.isalnum() or c in "-_") or "task"
        return self.root / f"{safe}.jsonl"

    def span(self, task_id: str, name: str, start: float, end: Optional[float] = None, parent: str = "",
             span_id: str = "", **attrs) -> str:
        """Record one finished span; returns its id (pass it as `parent` for child spans)."""
        sid = span_id or new_id()
        rec = {"trace_id": trace_id(task_id or "direct"), "span_id": sid, "parent_id": parent, "name": name,
               "start": round(start, 3), "end": round(end if end is not None else time.time(), 3),
               "attrs": {k: _clip(v) for k, v in attrs.items() if v is not None and v != ""}}
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with self.path(task_id or "direct").open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass
        return sid

    def read(self, task_id: str, limit: int = 2000) -> List[dict]:
        try: lines = self.path(task_id).read_text(encoding="utf-8").splitlines()[-limit:]
        except OSError: return []
        out = []
        for ln in lines:
            try: out.append(json.loads(ln))
            except ValueError: pass
        return out

    def summary(self, task_id: str) -> Dict[str, dict]:
        """Per span name: count and total seconds (the quick read of where a task's time went)."""
        out: Dict[str, dict] = {}
        for s in self.read(task_id):
            o = out.setdefault(s["name"], {"count": 0, "secs": 0.0})
            o["count"] += 1
            o["secs"] = round(o["secs"] + max(0.0, s["end"] - s["start"]), 1)
        return out


def otlp_payload(spans: List[dict], service: str = "goober-swarm") -> dict:
    """Spans as an OTLP/HTTP JSON ExportTraceServiceRequest."""
    def val(v):
        if isinstance(v, bool): return {"boolValue": v}
        if isinstance(v, int): return {"intValue": str(v)}
        if isinstance(v, float): return {"doubleValue": v}
        return {"stringValue": str(v)}
    return {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
        "scopeSpans": [{"scope": {"name": "goober-swarm"}, "spans": [{
            "traceId": s["trace_id"], "spanId": s["span_id"], **({"parentSpanId": s["parent_id"]} if s.get("parent_id") else {}),
            "name": s["name"], "kind": 1,
            "startTimeUnixNano": str(int(s["start"] * 1e9)), "endTimeUnixNano": str(int(s["end"] * 1e9)),
            "attributes": [{"key": k, "value": val(v)} for k, v in s.get("attrs", {}).items()],
        } for s in spans]}]}]}


def export(spans: List[dict], endpoint: Optional[str] = None, headers: Optional[str] = None, opener=None) -> str:
    """Send spans to an OTLP/HTTP collector. Returns "" when sent (or nothing to do), else why not."""
    endpoint = (endpoint if endpoint is not None else os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")).rstrip("/")
    if not endpoint or not spans: return ""
    if not endpoint.startswith(("http://", "https://")): return "OTEL_EXPORTER_OTLP_ENDPOINT must be http(s)"
    url = endpoint if endpoint.endswith("/v1/traces") else endpoint + "/v1/traces"
    hdrs = {"Content-Type": "application/json"}
    for part in (headers if headers is not None else os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", "")).split(","):
        k, sep, v = part.partition("=")
        if sep and k.strip(): hdrs[k.strip()] = urllib.request.unquote(v.strip())
    req = urllib.request.Request(url, data=json.dumps(otlp_payload(spans)).encode(), headers=hdrs, method="POST")
    try:
        with (opener or urllib.request.urlopen)(req, timeout=10) as r:
            return "" if 200 <= getattr(r, "status", 200) < 300 else f"HTTP {r.status}"
    except Exception as e:   # best effort: tracing never breaks a task
        return f"{type(e).__name__}: {e}"
