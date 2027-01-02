"""The swarm's tools as real tool calls for Goobers (#116), so models call functions instead of writing @ tags.

Standard library only. The MCP endpoint in main.py is a thin wrapper over TurnTools.call: each tool call carries the
turn's bearer token, which maps to the turn being applied (a protocol.TurnCtx). Every call runs through the same
handlers as the tags (SwarmOrchestrator._do_cmd/_do_edit/_do_write), so ownership, budgets, the run mode, the
sandbox and claim-check apply unchanged.

Looking and changing tools (read, search, diff, run, edit, write, fetch, web) run straight away and return their
result. Tools that end, route or wait (done, blocked, split, to, cancel, wait, handoff, ask) are recorded and applied
when the turn ends, like the tags; a turn that fails or times out drops them, as salvage drops @DONE.
"""
import asyncio
import os
import re
import secrets
import time

import pacing
import task_sandbox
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
    "run": ("Run a shell command in the repo (tests, builds) and get its output. It may have no internet: package "
            "managers reach their registries, anything else must be named in sites.",
            {"command": ("the command", True),
             "sites": ("sites the command must reach, e.g. example.com (optional; the user may have to allow them)", False)}),
    "edit": ("Change part of a file: replace the exact text `search` (must match once) with `replace`.",
             {"path": ("file", True), "search": ("exact existing lines", True), "replace": ("new lines", True)}),
    "write": ("Write a whole file (new or small files; prefer edit for existing ones).",
              {"path": ("file", True), "content": ("the full file content", True)}),
    "fetch": ("Read a web page as markdown. With `question`, a teammate without tools reads it and answers: shorter, and safer "
              "with an unknown site.", {"url": ("https URL", True), "question": ("what to find out (optional)", False)}),
    "web": ("Search the web: titles, links and snippets come back.", {"query": ("search query", True)}),
    "know": ("Look something up in this task's library: pages with background from whoever gave the task. `about`: a page or folder "
             "name, or a question in a few words; leave it out for the list of pages.", {"about": ("page, folder or question (optional)", False)}),
    "split": ("LEAD ONLY: give one sizeable independent part to a teammate (runs in parallel).",
              {"brief": ("complete, self-contained brief", True), "files": ("files the part owns, comma separated", False),
               "after": ("parts it needs done first, e.g. s1,s2 (optional): it starts by itself after them", False)}),
    "to": ("LEAD ONLY: give a part to one named teammate.",
           {"name": ("teammate name", True), "brief": ("complete brief", True)}),
    "handoff": ("HELPER ONLY: hand your current part to a teammate with the reason and what you have done so far. Leave name out to let the swarm choose.", {"name": ("teammate name (optional)", False), "reason": ("why you are handing off", True)}),
    "cancel": ("LEAD ONLY: stop parts you no longer need.", {"parts": ("part ids, e.g. s4,s5", True)}),
    "wait": ("Nothing to do until your running parts (or a job) report; end your turn after this.", {}),
    "git": ("Git and GitHub. action: status | commit (arg = message: runs the tests, pushes your branch, opens or "
            "updates the pull request) | sync (rebase onto main; after fixing conflicts with edit, sync again; arg abort "
            "gives up) | resolve (arg = path|both, mine or upstream) | pr (arg = title|description) | issue (arg = "
            "number: an issue with its comments) | comment (arg = number|text) | create_issue (arg = title|Markdown body) | "
            "repos | clone (arg = owner/repo [branch]).",
            {"action": ("status|commit|sync|resolve|pr|issue|comment|create_issue|repos|clone", True),
             "arg": ("what the action needs (see above)", False)}),
    "shot": ("SEE a page: target = a repo file (page.html) or http://localhost:PORT; size = mobile|tablet|desktop|WxH "
             "(+ full); steps optional: click #id; type #q hi; press Enter; scroll 600; wait 500; shot; record 6 250. "
             "You get a layout report (+ the images if you can see them).",
             {"target": ("file or URL", True), "size": ("mobile|tablet|desktop|WxH (optional)", False),
              "steps": ("steps, separated by ; (optional)", False)}),
    "show": ("Show the user an image, GIF, video or sound you made; it plays in the chat.", {"path": ("file", True), "caption": ("caption", False)}),
    "serve": ("Start a dev server in the background (for shot); it stops when the task ends.",
              {"command": ("the command", True), "port": ("its port", True),
               "sites": ("sites it must reach (optional, as for run)", False)}),
    "job": ("Run a command that takes longer than 3 minutes (up to 24 hours) in the background: a long download, build or test. action: start "
            "(command, sites) | status | stop (id). It works on its own copy of the repo; when it ends you get its output, and the "
            "files it changed come back (up to 16 MB each, 128 MB in all: let it write several smaller or compressed files). "
            "With nothing else to do, call goober_wait and end your turn: you are called when it ends.",
            {"action": ("start|status|stop", True), "command": ("the command (start)", False), "id": ("the job, e.g. j1 (stop)", False),
             "sites": ("sites it must reach (optional, as for run)", False)}),
    "note": ("Add to the task's shared ledger, which every teammate sees. kind: finding, decision, interface, "
             "blocker or progress (the lead's running note of what is done and left).",
             {"kind": ("finding|decision|interface|blocker|progress", True), "text": ("the note", True)}),
    "consult": ("Ask a teammate a quick question (a second opinion, how something works, a check of your plan); their "
                "answer comes back as this tool's result. Leave name out to let the swarm pick who knows best.",
                {"question": ("the question, self-contained", True), "name": ("teammate name (optional)", False)}),
    "ask": ("Ask the user something only they can answer.", {"question": ("the question", True)}),
    "done": ("Finish: your work is complete. Say what you did, which files, and what you tested. For a review part, pass "
             "verdict='approved' or verdict='changes_needed' with your report; without it, a leading APPROVED, APPROVE, PASS, "
             "VERDICT: PASS, or LGTM is recognized.",
             {"report": ("the report", True), "verdict": ("approved|changes_needed (review parts only)", False)}),
    "blocked": ("You cannot continue: say why.", {"reason": ("why", True)}),
}
DEFERRED = {"split", "to", "cancel", "wait", "ask", "done", "blocked", "handoff"}
GIT_ACTIONS = {"STATUS", "COMMIT", "SYNC", "RESOLVE", "PR", "ISSUE", "COMMENT", "CREATE_ISSUE", "REPOS", "CLONE"}
LEAD_ONLY = {"split", "to", "cancel"}

_TAG = re.compile(r"@(READ|EDIT|WRITE|RUN|JOB|SEARCH|DIFF|SHOT|SHOW|SERVE|FETCH|WEB|KNOW|ASK|SPLIT|CANCEL|WAIT|TO|NOTE|DONE|"
                  r"BLOCKED|GIT)\b(?::(STATUS|COMMIT|SYNC|RESOLVE|PR|ISSUE|COMMENT|CREATE_ISSUE|REPOS|CLONE)\b)?")


def tags_to_tools(text: str) -> str:
    """The orchestrator's own wording, for a Goober that works only through tool calls: '@READ' becomes 'goober_read',
    '@GIT:COMMIT' 'goober_git (commit)'. Only the swarm's tag names, in capitals, are touched."""
    def sub(m):
        name = "goober_" + m.group(1).lower()
        return f"{name} ({m.group(2).lower()})" if m.group(2) else name
    return _TAG.sub(sub, text or "")


def tools_help(role: str, library: bool = False) -> str:
    """The tools for this role, for the prompt (the CLI's tool list has the arguments)."""
    lines = [f"  goober_{n}: {d}" for n, (d, _) in TOOLS.items()
             if (role == "lead" or n not in LEAD_ONLY) and (n != "know" or library)]
    return ("YOUR TOOLS are the `goober` MCP server's tools, real tool calls (in your tool list as goober_read, "
            "goober.read or similar). Use ONLY them: your CLI's own shell, file and web tools are switched off. "
            "read/search/diff/run/edit/write/git/fetch/web/shot/consult" + ("/know" if library else "") + " answer straight away; done, blocked, split, to, "
            "cancel, wait, handoff and ask apply when your turn ends, so end your turn after them. Do not write @ tags.\n"
            + "\n".join(lines) + "\nFinish with goober_done (or goober_blocked with why).\n")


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
    if tool == "handoff":
        return "cmd", "HANDOFF", f"{a.get('name', '').strip()}|{a['reason'].strip()}"
    if tool == "git":
        action, arg = a["action"].strip().upper(), a.get("arg", "").strip()
        if action not in GIT_ACTIONS: raise ValueError(f"git: unknown action {a['action']!r}")
        if action == "SYNC" and arg: arg = arg.upper()
        return "cmd", "GIT", action + (f":{arg}" if arg else "")
    if tool == "shot":
        steps = a.get("steps", "").strip()
        return "cmd", "SHOT", " ".join(x for x in (a["target"].strip(), a.get("size", "").strip()) if x) + (
            f" | {steps}" if steps else "")
    if tool == "show":
        return "cmd", "SHOW", a["path"].strip() + (f"|{a['caption'].strip()}" if a.get("caption", "").strip() else "")
    if tool == "serve":
        return "cmd", "SERVE", task_sandbox.with_sites(a.get("sites", "").split(), f"{a['command'].strip()}|{a['port'].strip()}")
    if tool == "job":
        action, jid = a["action"].strip().lower(), a.get("id", "").strip().lower()
        if action not in ("start", "status", "stop"): raise ValueError(f"job: unknown action {a['action']!r}")
        if action == "start":
            if not a.get("command", "").strip(): raise ValueError("job: `command` is required")
            return "cmd", "JOB", "start " + task_sandbox.with_sites(a.get("sites", "").split(), a["command"].strip())
        return "cmd", "JOB", f"{action} {jid}".strip()
    if tool == "run":
        return "cmd", "RUN", task_sandbox.with_sites(a.get("sites", "").split(), a["command"].strip())
    if tool == "consult":
        return "consult", a.get("name", "").strip(), a["question"].strip()
    if tool == "fetch":
        return "cmd", "FETCH", f"{(a['url'].split() or [''])[0]} {' '.join(a.get('question', '').split())}".strip()
    if tool == "know":
        return "cmd", "KNOW", a.get("about", "").strip()
    key = {"diff": "path", "web": "query", "cancel": "parts", "ask": "question",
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
        self.pacer = pacing.Pacer()
        self.sleep = asyncio.sleep

    def open(self, ctx, model: str = "", prompt_chars: int = 0) -> str:
        """A turn starts: its first model request carries the prompt (#174 paces the ones after it)."""
        token = secrets.token_urlsafe(32)
        ctx.deferred, ctx.log = [], []
        ctx.done_verdict = ""
        ctx.pace_model, ctx.pace_tokens = model, pacing.tokens(prompt_chars)
        self.pacer.note(model, ctx.pace_tokens)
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

    def _alive(self, ctx):
        """A tool call is the Goober at work: its CLI prints nothing until the step ends, so without this a turn busy
        calling tools looked quiet and was cut off after the idle limit (GROMP, #113, 2026-12-18)."""
        try:
            a = self.swarm.agents.get(ctx.m.target)
            if a is not None: a.last_activity = time.time()
        except Exception:
            pass

    async def call(self, auth: str, tool: str, args: dict) -> str:
        ctx = self.ctx_for(auth)
        if ctx is None: return "[TOOL ERROR] No turn is running for this token (it ended, or the token is wrong)."
        self._alive(ctx)
        try:
            out = self._capped(ctx, await self._call(ctx, tool, args))
            await self._pace(ctx, out)
            return out
        finally:
            self._alive(ctx)

    @staticmethod
    def _capped(ctx, out: str) -> str:
        """A big result (a whole-repo listing, a long file) fills a free tier's tokens per minute by itself."""
        cap = pacing.result_cap(getattr(ctx, "pace_model", ""))
        if len(out) <= cap: return out
        return (out[:cap] + f"\n[… cut: {len(out) - cap} more characters. Ask for less: a line range with read, a "
                            "narrower search pattern or glob.]")

    async def _pace(self, ctx, out: str):
        """The result we return now makes the CLI send its next request, with everything so far: hold it back until
        the provider's per-minute window has room (#174), keeping the turn alive meanwhile."""
        model = getattr(ctx, "pace_model", "")
        ctx.pace_tokens = getattr(ctx, "pace_tokens", 0) + pacing.tokens(len(out)) + 50
        wait = self.pacer.wait(model, ctx.pace_tokens)
        while wait > 0:
            step = min(wait, 15.0)
            await self.sleep(step)
            self._alive(ctx)
            wait -= step
        self.pacer.note(model, ctx.pace_tokens)

    async def _call(self, ctx, tool: str, args: dict) -> str:
        try: kind, cmd, body = to_command(tool, args)
        except ValueError as e: return f"[TOOL ERROR] {e}"
        task = ctx.task
        if task is not None and task.get("status") != "RUNNING":
            return f"[TOOL ERROR] The task is {task.get('status', '?').lower()}: stop and end your turn."
        if tool == "consult":   # Goober to Goober, through the orchestrator: answered now, within this turn
            ctx.log.append(f"@CONSULT:{args.get('name') or ''}|{args.get('question') or ''}"[:300])
            return await self.swarm.consult(ctx, str(args.get("name") or ""), str(args.get("question") or ""))
        if kind == "cmd" and tool in DEFERRED:
            if tool == "done":
                ctx.done_verdict = str(args.get("verdict") or "").strip().lower().replace("-", "_").replace(" ", "_")
            ctx.deferred.append((cmd, body or ""))
            ctx.log.append(as_tag(kind, cmd, body))
            return ("Recorded: it is applied when your turn ends. End your turn now." if tool in ("done", "blocked", "wait", "ask")
                    else "Recorded: it is applied when your turn ends.")
        before = len(ctx.fb)
        # The call arrives through the MCP server, outside the turn's context: point the workspace at the task's own
        # checkout, as the turn does for tags (else reads, runs and edits hit the shared clone on main)
        import protocol
        token = protocol.TASK_WS.set(self.swarm.task_ws(task))

        async def beat():   # a long tool (a test run) keeps the turn alive while it runs
            while True:
                await asyncio.sleep(20)
                self._alive(ctx)
        ticker = asyncio.ensure_future(beat())
        try:
            if kind == "cmd": await self.swarm.run_tool(ctx, "cmd", cmd, body or "")
            else: await self.swarm.run_tool(ctx, kind, cmd, body)
        finally:
            ticker.cancel()
            protocol.TASK_WS.reset(token)
        ctx.log.append(as_tag(kind, cmd, body if kind == "cmd" else None))
        out: List[str] = ctx.fb[before:]
        del ctx.fb[before:]   # the Goober got these as the tool's result: they don't go back as next turn's feedback
        if ctx.waiting and not out: return "Waiting for the user's approval; the result comes in a later message."
        return "\n\n".join(out) or "(no output)"

