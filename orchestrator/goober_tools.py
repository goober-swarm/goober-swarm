"""The swarm's tools as real tool calls for Goobers (#116), so models call functions instead of writing @ tags.

Standard library only. The MCP endpoint in main.py is a thin wrapper over TurnTools.call: each tool call carries the
turn's bearer token, which maps to the turn being applied (a protocol.TurnCtx). Every call runs through the same
handlers as the tags (SwarmOrchestrator._do_cmd/_do_edit/_do_write), so ownership, budgets, the run mode, the
sandbox and claim-check apply unchanged.

Looking and changing tools (read, search, diff, run, edit, write, fetch, web) run straight away and return their
result. Tools that end, route or wait (done, blocked, split, to, cancel, wait, ask) are recorded and applied when
the turn ends, like the tags; a turn that fails or times out drops them, as salvage drops @DONE.
"""
import os
import secrets
from typing import Callable, Dict, List, Optional, Tuple

TOOLS_PORT = int(os.environ.get("GOOBER_TOOLS_PORT", "5764"))   # 127.0.0.1 only: the Goobers' CLIs run on this machine
# opencode's config entry for it (agents.ensure_slim_agent): the turn's token comes from the CLI's environment
MCP_URL = f"http://127.0.0.1:{TOOLS_PORT}/mcp"
OPENCODE_MCP = {"type": "remote", "url": MCP_URL, "enabled": True, "oauth": False,
                "headers": {"Authorization": "Bearer {env:GOOBER_TURN_TOKEN}"}}

# name: (description, parameters {name: (description, required)})
TOOLS: Dict[str, Tuple[str, Dict[str, Tuple[str, bool]]]] = {
    "read": ("Read a file or list a directory in the repo. For a big file give start and end lines.",
             {"path": ("file or directory, relative to the repo", True),
              "start": ("first line (optional)", False), "end": ("last line (optional)", False)}),
    "search": ("Search the repo with ripgrep; matching lines come back.",
               {"pattern": ("regular expression", True), "glob": ("file glob, e.g. *.py (optional)", False)}),
    "diff": ("Show uncommitted changes (git diff).", {"path": ("limit to this path (optional)", False)}),
    "run": ("Run a shell command in the repo (tests, builds) and get its output.",
            {"command": ("the command", True)}),
    "edit": ("Change part of a file: replace the exact text `search` (must match once) with `replace`.",
             {"path": ("file", True), "search": ("exact existing lines", True), "replace": ("new lines", True)}),
    "write": ("Write a whole file (new or small files; prefer edit for existing ones).",
              {"path": ("file", True), "content": ("the full file content", True)}),
    "fetch": ("Read a web page as markdown.", {"url": ("https URL", True)}),
    "web": ("Search the web: titles, links and snippets come back.", {"query": ("search query", True)}),
    "split": ("LEAD ONLY: give one sizeable independent part to a teammate (runs in parallel).",
              {"brief": ("complete, self-contained brief", True), "files": ("files the part owns, comma separated", False),
               "after": ("parts it needs done first, e.g. s1,s2 (optional): it starts by itself after them", False)}),
    "to": ("LEAD ONLY: give a part to one named teammate.",
           {"name": ("teammate name", True), "brief": ("complete brief", True)}),
    "cancel": ("LEAD ONLY: stop parts you no longer need.", {"parts": ("part ids, e.g. s4,s5", True)}),
    "wait": ("LEAD ONLY: nothing to do until your running parts report; end your turn after this.", {}),
    "note": ("Add to the task's shared ledger, which every teammate sees. kind: finding, decision, interface, "
             "blocker or progress (the lead's running note of what is done and left).",
             {"kind": ("finding|decision|interface|blocker|progress", True), "text": ("the note", True)}),
    "ask": ("Ask the user something only they can answer.", {"question": ("the question", True)}),
    "done": ("Finish: your work is complete. Say what you did, which files, and what you tested.",
             {"report": ("the report", True)}),
    "blocked": ("You cannot continue: say why.", {"reason": ("why", True)}),
}
DEFERRED = {"split", "to", "cancel", "wait", "ask", "done", "blocked"}


def to_command(tool: str, args: dict) -> Tuple[str, str, Optional[str]]:
    """A tool call as (kind, command or path, body): kind "cmd" -> _do_cmd(CMD, arg); "edit"/"write" -> path, body.
    Raises ValueError for an unknown tool or a missing argument."""
    if tool not in TOOLS: raise ValueError(f"unknown tool {tool!r}")
    a = {k: ("" if v is None else str(v)) for k, v in (args or {}).items()}
    for name, (_, required) in TOOLS[tool][1].items():
        if required and not a.get(name, "").strip() and not (tool in ("edit", "write") and name in ("replace", "content")):
            raise ValueError(f"{tool}: `{name}` is required")
    if tool == "edit":
        return "edit", a["path"], (f"<<<<<<< SEARCH\n{a['search'].rstrip(chr(10))}\n=======\n"
                                   f"{a.get('replace', '').rstrip(chr(10))}\n>>>>>>> REPLACE")
    if tool == "write":
        return "write", a["path"], a.get("content", "").rstrip("\n")
    if tool == "read":
        arg = a["path"].strip()
        if a.get("start", "").strip().isdigit() and a.get("end", "").strip().isdigit():
            arg += f":{a['start'].strip()}-{a['end'].strip()}"
        return "cmd", "READ", arg
    if tool == "search":
        return "cmd", "SEARCH", a["pattern"] + (f"|{a['glob'].strip()}" if a.get("glob", "").strip() else "")
    if tool == "split":
        return "cmd", "SPLIT", (a["brief"].strip() + (f"|{a['files'].strip()}" if a.get("files", "").strip() else "")
                                + (f"|after:{a['after'].strip()}" if a.get("after", "").strip() else ""))
    if tool == "note":
        return "cmd", "NOTE", f"{a['kind'].strip()}|{a['text'].strip()}"
    if tool == "to":
        return "cmd", "TO", f"{a['name'].strip()}|{a['brief'].strip()}"
    key = {"diff": "path", "run": "command", "fetch": "url", "web": "query", "cancel": "parts", "ask": "question",
           "done": "report", "blocked": "reason", "wait": ""}[tool]
    return "cmd", tool.upper(), a.get(key, "").strip() if key else ""


def as_tag(kind: str, cmd: str, body: Optional[str]) -> str:
    """The call written as the tag it stands for: kept in the turn's log, which the reply-based checks read."""
    if kind == "edit": return f"@EDIT:{cmd}"
    if kind == "write": return f"@WRITE:{cmd}"
    return f"@{cmd}:{body}" if body else f"@{cmd}"


class TurnTools:
    """Live turns, by token. The swarm opens one before a Goober's turn and closes it after."""

    def __init__(self, swarm):
        self.swarm = swarm
        self.turns: Dict[str, object] = {}

    def open(self, ctx) -> str:
        token = secrets.token_urlsafe(32)
        ctx.deferred, ctx.log = [], []
        self.turns[token] = ctx
        return token

    def close(self, token: str):
        self.turns.pop(token, None)

    def ctx_for(self, auth: str):
        """The turn for an `Authorization: Bearer <token>` header value, or None."""
        scheme, _, token = (auth or "").partition(" ")
        if scheme.lower() != "bearer" or not token: return None
        for known, ctx in list(self.turns.items()):
            if secrets.compare_digest(known, token.strip()): return ctx
        return None

    async def call(self, auth: str, tool: str, args: dict) -> str:
        ctx = self.ctx_for(auth)
        if ctx is None: return "[TOOL ERROR] No turn is running for this token (it ended, or the token is wrong)."
        try: kind, cmd, body = to_command(tool, args)
        except ValueError as e: return f"[TOOL ERROR] {e}"
        task = ctx.task
        if task is not None and task.get("status") != "RUNNING":
            return f"[TOOL ERROR] The task is {task.get('status', '?').lower()}: stop and end your turn."
        if kind == "cmd" and tool in DEFERRED:
            ctx.deferred.append((cmd, body or ""))
            ctx.log.append(as_tag(kind, cmd, body))
            return ("Recorded: it is applied when your turn ends. End your turn now." if tool in ("done", "blocked", "wait", "ask")
                    else "Recorded: it is applied when your turn ends.")
        before = len(ctx.fb)
        # The call arrives through the MCP server, outside the turn's context: point the workspace at the task's own
        # checkout, as the turn does for tags (else reads, runs and edits hit the shared clone on main)
        import protocol
        token = protocol.TASK_WS.set(self.swarm.task_ws(task))
        try:
            if kind == "cmd": await self.swarm.run_tool(ctx, "cmd", cmd, body or "")
            else: await self.swarm.run_tool(ctx, kind, cmd, body)
        finally:
            protocol.TASK_WS.reset(token)
        ctx.log.append(as_tag(kind, cmd, body if kind == "cmd" else None))
        out: List[str] = ctx.fb[before:]
        del ctx.fb[before:]   # the Goober got these as the tool's result: they don't go back as next turn's feedback
        if ctx.waiting and not out: return "Waiting for the user's approval; the result comes in a later message."
        return "\n\n".join(out) or "(no output)"

