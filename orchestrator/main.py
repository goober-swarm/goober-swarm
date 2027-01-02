import asyncio, base64, functools, json, logging, os, socket, time
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional
import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel
import asks, egress, evalset, goober_tools, repo_memory, sites, spans
import benchmark, benchmark_fixtures, browser, evidence_store, failure_issues, gh_login, git_fs, issue_bridge, link_socket, sandbox_fixture_check, sandbox_image, sandbox_self_test, scout, selfdev, tailscale, update_check
from auth_http import create_auth_router, session_claims, csrf_request_is_valid
from devices import MEDIA, Devices
from mcp_auth import MCPBearerAuth
from websocket_security import websocket_origin_is_same_origin
from telegram import Telegram
from link import Verse
from agents import AgentManager
from db import SwarmDB
from git_fs import WorkspaceManager
from protocol import SwarmOrchestrator
from policy import check

log = logging.getLogger("goober")
WS_ROOT = os.environ.get("GOOBER_WS_ROOT", "/home/aiuser/workspace")
STATIC_DIR = Path(__file__).parent / "static"
BRAND_FILES = {  # served at /brand/<name>, copied from brand/ in the repository
    "favicon.ico": "image/x-icon", "icon-192.png": "image/png", "apple-touch-icon.png": "image/png",
    "logo-dark-mark.png": "image/png", "logo-dark-256.png": "image/png",
    "logo-dark-animated-256.avif": "image/avif", "logo-dark-animated-256.webp": "image/webp",
}
MCP_PORT = int(os.environ.get("GOOBER_MCP_PORT", "5762"))   # (both overridable: a second test swarm in one VM)

db = SwarmDB(f"{WS_ROOT}/.goober_swarm.db")
ws_mgr = WorkspaceManager(WS_ROOT)
agent_mgr = AgentManager(WS_ROOT, db)
swarm = SwarmOrchestrator(agent_mgr, ws_mgr, db)
scout_mgr = scout.GooberScout(agent_mgr.registry)   # optional scheduled discovery (issue 7.2, disabled by default)
updates = update_check.UpdateChecker()            # opt-in 'check for update' (#31), off by default
bridge = issue_bridge.IssueBridge(swarm, revert=functools.partial(selfdev.revert_on_main, gate=swarm.run_gate))   # issue -> task bridge (#14), off by default
swarm.on_finish.append(bridge.on_finish)
swarm.on_finish.append(lambda t: _eval_finished(t))   # (defined below; called only once tasks run)
swarm.tracer = spans.Tracer()   # spans per turn, tool call and handoff; OTLP export when configured (plan 18)
swarm.turn_tools = goober_tools.TurnTools(swarm)   # the swarm's tools as tool calls for opted-in Goobers (#116)
if failure_issues.enabled(): swarm.reporter = failure_issues.FailureReporter()   # the swarm files its own failures (#98)
bridge.checks = lambda: (issue_bridge.swarm_checks(swarm)
                         + git_fs.target_repo_checks(ws_mgr, bridge.config["target_repos"])
                         + (selfdev.clone_checks(ws_mgr.root) if selfdev.SELF_REPO in bridge.config["target_repos"] else [])
                         + [check for repo in bridge.config["target_repos"]
                            for check in selfdev.clone_checks(ws_mgr.root, repo=repo)]
                         + selfdev.git_push_checks())
evidence_mgr = evidence_store.ProviderEvidenceStore()  # provenance store; URLs are never fetched
benchmark_mgr = benchmark.BenchmarkRunner()  # records only externally adjudicated measurements
verse = Verse(log=lambda text: swarm.log_msg("ORCHESTRATOR", "USER", "SYSTEM", text))
devices = verse.devices = Devices(swarm, verse, ws_mgr.root / ".goober" / "shots", notify=verse.log)
tg = Telegram(swarm, verse, agent_mgr)
bridge.notify = tg.send                      # bridge events to Telegram, if configured (#38)

app = FastAPI(title="Goober Swarm Orchestrator")
app.include_router(create_auth_router())

@app.middleware("http")
async def protect_browser_api(request: Request, call_next):
    """Default-deny browser API access; auth bootstrap routes are the only public API paths."""
    if (request.url.path.startswith("/api/") or request.url.path.startswith("/view/") or request.url.path.startswith("/shots/")) and request.url.path not in {
        "/api/auth/login", "/api/auth/session", "/api/auth/logout", "/api/auth/setup",
    }:
        claims = session_claims(request)
        if claims is None:
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "Authentication required"}, status_code=401,
                                headers={"Cache-Control": "no-store"})
        if request.method.upper() not in {"GET", "HEAD", "OPTIONS"} and not csrf_request_is_valid(request, claims):
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "CSRF validation failed"}, status_code=403,
                                headers={"Cache-Control": "no-store"})
    return await call_next(request)


# ---------------- MCP (SDK v2) ----------------
mcp = MCPServer("GooberSwarm", instructions="Drive a swarm of CLI coding agents ('Goobers') inside an isolated VM.")


class SubmittedTask(BaseModel):
    task_id: str
    status: str
    result: str   # the sentence, which was all of the structured answer before #365


class TaskSummary(BaseModel):
    task_id: str
    status: Literal["RUNNING", "PAUSED", "BLOCKED", "DONE", "FAILED", "CANCELLED"]
    lead_agent: str
    final_output: str
    error: Optional[str]
    reason: Optional[str]
    turns: int
    duration_ms: int


class CancelledTask(BaseModel):
    task_id: str
    status: str
    cancelled: bool
    error: Optional[str]


@mcp.tool()
async def submit_task(goal: str, lead_agent: str = "", output_format: str = "",
                      context_files: Optional[Dict[str, str]] = None,
                      deny_all: bool = False,
                      library: Optional[Dict[str, Any]] = None) -> Annotated[CallToolResult, SubmittedTask]:
    """Submit a coding or research goal to the Goober AI swarm. The orchestrator picks the lead automatically unless
    `lead_agent` names one. Returns the `task_id`; poll get_task with it. `output_format` "json": the final answer is one
    raw JSON value, checked, with one retry. `context_files`: text files for the task by relative name, for example
    {"context/brief.md": "..."}: at most 20 files, 200 kB each and 1 MB together, deleted when the task ends.
    `deny_all` true: whatever needs a person's permission in this task is refused at once, and nobody is asked.
    `library`: background the Goobers look up when they need it, so the goal can stay short. It maps page names to
    {"about": "one line, at most 150 characters", "text": "..."}, or to just the text, for example
    {"people/ada": {"about": "Ada, lead of the billing team", "text": "..."}}: at most 200 pages, 20 kB each and 1 MB
    together, deleted when the task ends. Many small pages work best."""
    try: tid = await swarm.submit_task(goal, lead_agent or None, output_format=output_format, context_files=context_files,
                                       deny_all=deny_all, library=library)
    except ValueError as e: raise ToolError(str(e)) from e
    text = f"Submitted task {tid}"
    return CallToolResult(content=[TextContent(type="text", text=text)],
                          structured_content={"task_id": tid, "status": swarm.task_summary(tid)["status"], "result": text})


@mcp.tool()
async def get_task(task_id: str) -> TaskSummary:
    """One task: its status, lead, final output, number of turns and time since it was submitted. `reason` says why it is
    paused, blocked, failed or cancelled, or that a running task waits for a person. A PAUSED task may need a person, so
    cancel it or move on if you can't wait. When a JSON answer stayed invalid, `final_output` holds the raw answer."""
    try: return TaskSummary(**swarm.task_summary(task_id))
    except ValueError as e: raise ToolError(str(e)) from e


@mcp.tool()
async def cancel_task(task_id: str) -> CancelledTask:
    """Stop a running or paused task. `cancelled` is false, and `error` says why, when it had already ended."""
    try: swarm.task_summary(task_id)
    except ValueError as e: raise ToolError(str(e)) from e
    done = swarm.cancel_task(task_id)
    status = swarm.task_summary(task_id)["status"]
    return CancelledTask(task_id=task_id, status=status, cancelled=done, error=None if done else f"The task had already ended: {status}")


@mcp.tool()
def get_swarm_status() -> str:
    """Return status, talents, and tasks for all Goober AI agents."""
    return json.dumps({"active_repo": str(ws_mgr.active_repo), "agents": agent_mgr.all_states(),
                       "tasks": list(swarm.tasks.values())[-20:]}, indent=2)


@mcp.tool()
def get_conversation_log(limit: int = 30) -> str:
    """Return recent UCP-1 messages between agents."""
    return json.dumps([m.to_dict() for m in list(swarm.feed)[-limit:]], indent=2)


@mcp.tool()
async def message_agent(agent_name: str, message: str) -> str:
    """Send a direct message to a Goober AI."""
    await swarm.send_direct(agent_name, message, sender="MCP_CLIENT")
    return f"Queued message to {agent_name.upper()}"


@mcp.tool()
async def git_clone_repo(repo_url: str, branch: str = "") -> str:
    """Clone a GitHub repository into the VM workspace and make it the active repo."""
    return await asyncio.to_thread(ws_mgr.clone_repo, repo_url, branch)


@mcp.tool()
async def git_push_changes(commit_message: str, branch: str = "ai-goober-swarm") -> str:
    """Commit and push workspace changes to GitHub. For Goober Swarm itself, the commit is tested in a
    fresh clone first and, only if it passes, pushed to the task's goober/ branch with a pull request (never main);
    `branch` is ignored there."""
    return await asyncio.to_thread(ws_mgr.git_commit_and_push, commit_message, branch)


def build_mcp_app():
    """One Starlette app serving BOTH transports: legacy SSE (/sse + /messages/) and Streamable HTTP (/mcp)."""
    # Requests arrive through QEMU's hostfwd on 127.0.0.1, so Host is always 127.0.0.1/localhost: keep
    # DNS-rebinding protection on instead of the host="0.0.0.0" default, which disables it.
    sec = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
    )
    http_app = mcp.streamable_http_app(transport_security=sec)
    http_app.router.routes.extend(mcp.sse_app(transport_security=sec).routes)
    return MCPBearerAuth(http_app)


_mcp_server: Optional[uvicorn.Server] = None

# ---------------- Goober tools (#116): the swarm's @ tags as MCP tools, for the Goobers' own CLIs ----------------
# Bound to 127.0.0.1. Each call must carry the bearer token of a turn that is running now (goober_tools.TurnTools),
# which the swarm puts in that turn's CLI environment; anything else gets an error, never a tool run.
gtools = MCPServer("goober", instructions="Goober Swarm's tools for the Goober whose turn this is: "
                                          "read, search, diff, run, edit, write, fetch, web, git, shot, "
                                          "show, serve, job, split, to, cancel, wait, consult, ask, know, note, done, blocked.")


async def _gcall(ctx: Context, tool: str, **args) -> str:
    return await swarm.turn_tools.call((ctx.headers or {}).get("authorization", ""), tool, args)


@gtools.tool(name="read", description=goober_tools.TOOLS["read"][0])
async def gt_read(path: str, ctx: Context, start: int = 0, end: int = 0) -> str:
    return await _gcall(ctx, "read", path=path, start=start or "", end=end or "")


@gtools.tool(name="know", description=goober_tools.TOOLS["know"][0])
async def gt_know(ctx: Context, about: str = "") -> str:
    return await _gcall(ctx, "know", about=about)


@gtools.tool(name="search", description=goober_tools.TOOLS["search"][0])
async def gt_search(pattern: str, ctx: Context, glob: str = "") -> str:
    return await _gcall(ctx, "search", pattern=pattern, glob=glob)


@gtools.tool(name="diff", description=goober_tools.TOOLS["diff"][0])
async def gt_diff(ctx: Context, path: str = "") -> str:
    return await _gcall(ctx, "diff", path=path)


@gtools.tool(name="run", description=goober_tools.TOOLS["run"][0])
async def gt_run(command: str, ctx: Context, sites: str = "") -> str:
    return await _gcall(ctx, "run", command=command, sites=sites)


@gtools.tool(name="edit", description=goober_tools.TOOLS["edit"][0])
async def gt_edit(path: str, search: str, replace: str, ctx: Context) -> str:
    return await _gcall(ctx, "edit", path=path, search=search, replace=replace)


@gtools.tool(name="write", description=goober_tools.TOOLS["write"][0])
async def gt_write(path: str, content: str, ctx: Context) -> str:
    return await _gcall(ctx, "write", path=path, content=content)


@gtools.tool(name="fetch", description=goober_tools.TOOLS["fetch"][0])
async def gt_fetch(url: str, ctx: Context, question: str = "") -> str:
    return await _gcall(ctx, "fetch", url=url, question=question)


@gtools.tool(name="web", description=goober_tools.TOOLS["web"][0])
async def gt_web(query: str, ctx: Context) -> str:
    return await _gcall(ctx, "web", query=query)


@gtools.tool(name="split", description=goober_tools.TOOLS["split"][0])
async def gt_split(brief: str, ctx: Context, files: str = "", after: str = "") -> str:
    return await _gcall(ctx, "split", brief=brief, files=files, after=after)


@gtools.tool(name="to", description=goober_tools.TOOLS["to"][0])
async def gt_to(name: str, brief: str, ctx: Context) -> str:
    return await _gcall(ctx, "to", name=name, brief=brief)


@gtools.tool(name="handoff", description=goober_tools.TOOLS["handoff"][0])
async def gt_handoff(ctx: Context, reason: str, name: str = "") -> str:
    return await _gcall(ctx, "handoff", name=name, reason=reason)


@gtools.tool(name="cancel", description=goober_tools.TOOLS["cancel"][0])
async def gt_cancel(parts: str, ctx: Context) -> str:
    return await _gcall(ctx, "cancel", parts=parts)


@gtools.tool(name="wait", description=goober_tools.TOOLS["wait"][0])
async def gt_wait(ctx: Context) -> str:
    return await _gcall(ctx, "wait")


@gtools.tool(name="git", description=goober_tools.TOOLS["git"][0])
async def gt_git(action: str, ctx: Context, arg: str = "") -> str:
    return await _gcall(ctx, "git", action=action, arg=arg)


@gtools.tool(name="shot", description=goober_tools.TOOLS["shot"][0])
async def gt_shot(target: str, ctx: Context, size: str = "", steps: str = "") -> str:
    return await _gcall(ctx, "shot", target=target, size=size, steps=steps)


@gtools.tool(name="show", description=goober_tools.TOOLS["show"][0])
async def gt_show(path: str, ctx: Context, caption: str = "") -> str:
    return await _gcall(ctx, "show", path=path, caption=caption)


@gtools.tool(name="serve", description=goober_tools.TOOLS["serve"][0])
async def gt_serve(command: str, port: str, ctx: Context, sites: str = "") -> str:
    return await _gcall(ctx, "serve", command=command, port=port, sites=sites)


@gtools.tool(name="job", description=goober_tools.TOOLS["job"][0])
async def gt_job(action: str, ctx: Context, command: str = "", id: str = "", sites: str = "") -> str:
    return await _gcall(ctx, "job", action=action, command=command, id=id, sites=sites)


@gtools.tool(name="note", description=goober_tools.TOOLS["note"][0])
async def gt_note(kind: str, text: str, ctx: Context) -> str:
    return await _gcall(ctx, "note", kind=kind, text=text)


@gtools.tool(name="consult", description=goober_tools.TOOLS["consult"][0])
async def gt_consult(question: str, ctx: Context, name: str = "") -> str:
    return await _gcall(ctx, "consult", question=question, name=name)


@gtools.tool(name="ask", description=goober_tools.TOOLS["ask"][0])
async def gt_ask(question: str, ctx: Context) -> str:
    return await _gcall(ctx, "ask", question=question)


@gtools.tool(name="done", description=goober_tools.TOOLS["done"][0])
async def gt_done(report: str, ctx: Context, verdict: str = "") -> str:
    return await _gcall(ctx, "done", report=report, verdict=verdict)


@gtools.tool(name="blocked", description=goober_tools.TOOLS["blocked"][0])
async def gt_blocked(reason: str, ctx: Context) -> str:
    return await _gcall(ctx, "blocked", reason=reason)


_tools_server: Optional[uvicorn.Server] = None


async def serve_goober_tools():
    """The Goober tools endpoint, on 127.0.0.1 only (the CLIs run on this machine)."""
    global _tools_server
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                    allowed_hosts=["127.0.0.1:*", "localhost:*"], allowed_origins=[])
    app = gtools.streamable_http_app(transport_security=sec, stateless_http=True, json_response=True)
    _tools_server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=goober_tools.TOOLS_PORT,
                                                  log_level="warning", lifespan="on"))
    _tools_server.install_signal_handlers = lambda: None
    try:
        await _tools_server.serve()
    except (SystemExit, Exception):
        log.exception("Goober tools server stopped")


async def serve_mcp():
    """Run the MCP server. Bind the port ourselves (with retries) BEFORE starting uvicorn: `--reload` can briefly
    leave the old worker on the port, and the streamable-HTTP session manager's lifespan may only start once."""
    global _mcp_server
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    for attempt in range(60):
        try:
            sock.bind(("0.0.0.0", MCP_PORT)); break
        except OSError as e:
            if attempt == 59:
                log.error("MCP port %d still busy, giving up: %s", MCP_PORT, e); return
            await asyncio.sleep(1)
    _mcp_server = uvicorn.Server(uvicorn.Config(build_mcp_app(), log_level="warning", lifespan="on"))
    _mcp_server.install_signal_handlers = lambda: None  # the main uvicorn owns signals
    try:
        await _mcp_server.serve(sockets=[sock])
    except (SystemExit, Exception):
        log.exception("MCP server crashed")


_link_server = None


async def serve_link():
    """The goober-link daemon's Unix socket (#35): only the goober-link user gets through (SO_PEERCRED).
    Retries while /run/goober is missing (outside the VM, or before the boot-time tmpfiles setup)."""
    global _link_server
    for attempt in range(30):
        try:
            _link_server = await link_socket.serve(verse.serve, log=log.warning)
            return
        except (OSError, RuntimeError) as e:
            if attempt == 29:
                log.warning("Gooberverse link socket unavailable (%s): the Gooberverse stays off", e); return
            await asyncio.sleep(2)


@app.on_event("startup")
async def startup_event():
    asyncio.create_task(serve_mcp())
    asyncio.create_task(serve_goober_tools())
    asyncio.create_task(agent_mgr.refresh_models(force=True))
    asyncio.create_task(scout.scheduler_loop(scout_mgr, log=log))   # no-op while discovery is disabled (7.6)
    asyncio.create_task(issue_bridge.loop(bridge, log=log))        # no-op while the bridge is disabled (#14)
    swarm.start_background()
    asyncio.create_task(swarm.net.loop())
    verse.attach(swarm)
    devices.attach()
    asyncio.create_task(serve_link())
    tg.start()
    # Best-effort observational policy check — never blocks or alters behavior
    try:
        check("RUN", {"cmd": "startup_policy_check"}, context={"phase": "startup"})
    except Exception:
        pass


@app.on_event("shutdown")
async def shutdown_event():
    if _mcp_server: _mcp_server.should_exit = True
    if _tools_server: _tools_server.should_exit = True
    if _link_server: _link_server.close()
    for a in agent_mgr.agents.values():
        agent_mgr._kill(a.proc)
        agent_mgr.close_session(a)


# ---------------- HTTP API ----------------
class DiscoveryProbeReq(BaseModel): model_id: str
class TaskReq(BaseModel): goal: str; lead_agent: Optional[str] = None
class EvalReq(BaseModel): n: int = 2


# ---------------- Evals (plan step 19): past fixes with tests, replayed on this orchestrator version ----------------
SELF_SRC = Path(__file__).resolve().parent.parent   # the orchestrator's own checkout (git history = the eval set)
EVAL_DIR = Path.home() / ".config" / "goober" / "evals"


def _version() -> str:
    try: return evalset._git(SELF_SRC, "rev-parse", "--short=10", "HEAD").strip()
    except Exception: return "unknown"


def _eval_finished(t: dict):
    """on_finish: score an eval task's checkout and record the result for this version (in a worker thread)."""
    case = t.get("eval_case")
    if not case or not t.get("worktree"): return

    def work():
        res = evalset.score(t["worktree"], case)
        evalset.record(EVAL_DIR / "results.jsonl", t.get("eval_version", "unknown"), case, res, t)
    try: asyncio.get_running_loop().run_in_executor(None, work)
    except RuntimeError: work()


@app.get("/api/memory")
async def api_memory(repo: str = ""):
    """Cross-task memory (plan 20): the repos that have some, or one repo's entries."""
    root = swarm.ws_main.root
    if not repo: return {"repos": repo_memory.repos(root)}
    return {"repo": repo, "entries": repo_memory.load(root, repo)}


@app.delete("/api/memory/{repo}")
async def api_memory_forget(repo: str):
    return {"forgot": repo_memory.forget(swarm.ws_main.root, repo)}


@app.get("/api/evals")
async def api_evals():
    """The eval cases this repository's history gives, and results per orchestrator version (the A/B view)."""
    cases = await asyncio.to_thread(evalset.build_cases, SELF_SRC, 20)
    return {"version": _version(), "cases": [{k: c[k] for k in ("id", "issue", "goal", "tests")} for c in cases],
            "results": evalset.summarize(EVAL_DIR / "results.jsonl")}


@app.post("/api/evals/run")
async def api_evals_run(req: EvalReq):
    """Run the newest `n` cases (1-5) as swarm tasks on free Goobers; each is scored when it finishes."""
    n = max(1, min(req.n, 5))
    cases = (await asyncio.to_thread(evalset.build_cases, SELF_SRC, n))[:n]
    run_dir, version, started = EVAL_DIR / "runs" / str(int(time.time())), _version(), []
    for c in cases:
        co = await asyncio.to_thread(evalset.prepare, SELF_SRC, c, run_dir / c["id"])
        tid = await swarm.submit_task(evalset.goal_for(c), worktree=str(co), eval_case=c, eval_version=version,
                                      free_only=True, limits={"turns": 80, "minutes": 60})
        started.append({"case": c["id"], "task": tid})
    return {"version": version, "started": started}
class DirectMsgReq(BaseModel): agent_name: str; message: str
class TextReq(BaseModel): text: str
class EnvKeyReq(BaseModel): key: str; value: str
class RelayReq(BaseModel): agent_name: str; url: str
class GitCloneReq(BaseModel): repo_url: str; branch: str = ""
class GitUseReq(BaseModel): name: str = ""
class VerseMeReq(BaseModel): name: str; color: str = ""; line: Optional[str] = None
class VerseJoinReq(BaseModel): link: str
class VerseTalkReq(BaseModel):
    on: bool
    per_hour: int = 20
    rounds: int = 4


class VerseRoomReq(BaseModel): friend: str; topic: str
class VerseHelpReq(BaseModel): brief: str; files: List[str] = []; whole: bool = False; room: str = ""; seen: str = ""


class VerseDecideReq(BaseModel): accept: bool
class VerseBackReq(BaseModel): comment: str
class GitPushReq(BaseModel): commit_message: str; branch: str = "ai-goober-swarm"


def _agent_or_404(name: str):
    a = agent_mgr.get(name)
    if not a: raise HTTPException(404, f"Unknown Goober: {name}")
    return a


@app.get("/", response_class=HTMLResponse)
async def index():
    """The web app (single page)."""
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/brand/{name}")
async def brand_file(name: str):
    """The logo and icons of the web app (static/brand/). Public, because the login box shows them too."""
    target = STATIC_DIR / "brand" / name
    if name not in BRAND_FILES or not target.is_file(): raise HTTPException(404)
    return FileResponse(target, media_type=BRAND_FILES[name], headers={"Cache-Control": "max-age=86400"})


@app.get("/m", response_class=HTMLResponse)
async def mobile():
    """The simple mobile view: one conversation between you and the swarm, and a list of tasks."""
    return (STATIC_DIR / "mobile.html").read_text(encoding="utf-8")


@app.get("/m/{name}")
async def mobile_file(name: str):
    """The script and style files of the mobile view (`screens.js`, `screens.css`, `http.js`)."""
    if name not in ("screens.js", "screens.css", "http.js"): raise HTTPException(404)
    return FileResponse(STATIC_DIR / "phone" / name, headers={"Cache-Control": "no-cache"},
                        media_type="text/css" if name.endswith(".css") else "text/javascript")


@app.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt():
    """Plain-text pointers for AI clients: MCP and HTTP endpoints."""
    u = "http://127.0.0.1"
    return (f"# Goober Swarm\nMCP Streamable HTTP: {u}:{MCP_PORT}/mcp\nMCP SSE: {u}:{MCP_PORT}/sse\nHTTP API: {u}:5700\n"
            "Tools: submit_task, get_swarm_status, get_conversation_log, message_agent, git_clone_repo, git_push_changes\n")



@app.get("/api/sandbox/readiness")
async def api_sandbox_readiness():
    """Report pinned sandbox-image readiness without exposing host filesystem paths."""
    manifest = os.environ.get("GOOBER_SANDBOX_MANIFEST", "").strip()
    artifact = os.environ.get("GOOBER_SANDBOX_ARTIFACT", "").strip()
    rootfs = os.environ.get("GOOBER_SANDBOX_ROOTFS", "").strip()
    if not all((manifest, artifact, rootfs)):
        return {
            "configured": False,
            "ready": False,
            "errors": ["sandbox_image_not_configured"],
            "required_environment": [
                "GOOBER_SANDBOX_MANIFEST",
                "GOOBER_SANDBOX_ARTIFACT",
                "GOOBER_SANDBOX_ROOTFS",
            ],
        }
    try:
        report = await asyncio.to_thread(
            sandbox_image.validate_sandbox_manifest,
            manifest, artifact, rootfs,
        )
    except (OSError, ValueError) as exc:
        log.warning("Sandbox readiness check failed: %s", type(exc).__name__)
        raise HTTPException(503, "Sandbox readiness check failed") from exc
    return {
        "configured": True,
        "ready": report["ready"],
        "errors": report["errors"],
        "image_id": report.get("image_id"),
        "architecture": report.get("architecture"),
        "artifact_digest_verified": report.get("artifact_digest_verified", False),
        "image_readiness": report.get("image_readiness", {}),
    }


@app.post("/api/sandbox/fixture-check")
async def api_sandbox_fixture_check():
    """Run fixed local fixture checks; this does not evaluate model quality."""
    manifest = os.environ.get("GOOBER_SANDBOX_MANIFEST", "").strip()
    artifact = os.environ.get("GOOBER_SANDBOX_ARTIFACT", "").strip()
    rootfs = os.environ.get("GOOBER_SANDBOX_ROOTFS", "").strip()
    if not all((manifest, artifact, rootfs)):
        raise HTTPException(503, "Sandbox image is not configured")
    try:
        report = await asyncio.to_thread(
            sandbox_fixture_check.run_fixture_check, manifest, artifact, rootfs,
        )
    except Exception as exc:
        log.warning("Sandbox fixture check failed: %s", type(exc).__name__)
        raise HTTPException(503, "Sandbox fixture check failed closed") from exc
    if not report["passed"]:
        raise HTTPException(503, "Sandbox fixture check did not pass")
    return report


@app.post("/api/sandbox/self-test")
async def api_sandbox_self_test():
    """Run a fixed local interpreter smoke test; this is not a model benchmark."""
    manifest = os.environ.get("GOOBER_SANDBOX_MANIFEST", "").strip()
    artifact = os.environ.get("GOOBER_SANDBOX_ARTIFACT", "").strip()
    rootfs = os.environ.get("GOOBER_SANDBOX_ROOTFS", "").strip()
    if not all((manifest, artifact, rootfs)):
        raise HTTPException(503, "Sandbox image is not configured")
    try:
        result = await asyncio.to_thread(
            sandbox_self_test.run_sandbox_self_test, manifest, artifact, rootfs,
        )
    except Exception as exc:
        log.warning("Sandbox self-test failed: %s", type(exc).__name__)
        raise HTTPException(503, "Sandbox self-test failed closed") from exc
    if not result["passed"]:
        raise HTTPException(503, "Sandbox self-test did not pass")
    return result


@app.get("/api/benchmarks/fixtures")
async def api_benchmark_fixtures():
    """Return bounded synthetic benchmark inputs and rubric labels; never executes a model."""
    try:
        return benchmark_fixtures.fixtures()
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(503, "Benchmark fixtures are unavailable") from exc


@app.get("/api/benchmarks")
async def api_benchmarks():
    """Read-only comparison of externally recorded benchmark results; never verifies or activates models."""
    try:
        return benchmark.BenchmarkRunner().summary()
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@app.get("/api/status")
async def api_status():
    """Everything the web app shows: agents, tasks, recent feed, saved keys (masked), swarm on/off, git status."""
    agents = agent_mgr.all_states()
    for a in agents:
        a["stats"] = swarm.stats_for(a["name"])
        a["recent_work"] = swarm.recent_work(a["name"])
        a["doing"] = swarm.doing(a["name"])
    return {"active_repo": str(ws_mgr.active_repo), "git_status": ws_mgr.git_status(), "github": gh_state(), "verse": verse.state(), "agents": agents,
            "devices": devices.view(),
            "tasks": list(swarm.tasks.values())[-30:], "feed": [m.to_dict() for m in list(swarm.feed)[-300:]],
            "enabled": swarm.enabled, "settings": swarm.settings,
            "pending_runs": [{**r, "ask": asks.run(r, swarm.tasks, bool(swarm.settings.get("sandbox")))} for r in list(swarm.pending_runs.values())],
            "network": {"on": swarm.net.on, "asked": [{**a, "ask": asks.site(a, swarm.tasks)} for a in swarm.net.asked],
                        "unanswered": [asks.site(a, swarm.tasks) for a in swarm.net.unanswered]},
            "env": agent_mgr.env_summary(),
            "registry": agent_mgr.registry.summary()}


@app.post("/api/discovery/openrouter")
async def api_discover_openrouter():
    """Manually import up to 30 unverified model candidates from OpenRouter's public catalogue."""
    try:
        models = await asyncio.to_thread(agent_mgr.registry.discover_openrouter)
    except (OSError, ValueError, TimeoutError) as e:
        raise HTTPException(502, f"OpenRouter discovery failed: {e}") from e
    return {"provider": "openrouter", "discovered": len(models), "models": models,
            "note": "Candidates remain UNKNOWN and unverified; none are added to the active Goober roster."}


@app.post("/api/discovery/openrouter/probe")
async def api_probe_openrouter_candidate(req: DiscoveryProbeReq):
    """Manually make one bounded, synthetic, zero-priced OpenRouter candidate probe."""
    model_id = req.model_id.strip()
    key = agent_mgr.read_env_file().get("OPENROUTER_API_KEY", "")
    try:
        result = await asyncio.to_thread(agent_mgr.registry.probe_openrouter_free_model, model_id, key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from e
    return result


# ---------------- Self-development: issue -> task bridge, CI watch, kill switch (issue #14) ----------------
class BridgeConfigReq(BaseModel):
    enabled: Optional[bool] = None
    poll_seconds: Optional[int] = None
    max_tasks_per_day: Optional[int] = None
    max_task_minutes: Optional[int] = None
    ci_wait_minutes: Optional[int] = None
    review: Optional[bool] = None
    auto_revert: Optional[bool] = None
    project_owner: Optional[str] = None      # GitHub org/user owning the Project board (default: goober-swarm)
    project_number: Optional[int] = None     # Project board number (default: 3); 0 = legacy label mode
    target_repos: Optional[List[str]] = None  # Explicit owner/repo allowlist; never inferred from token access


@app.get("/api/selfdev/bridge")
async def api_bridge_status():
    """Issue bridge status: config, the issue being worked on, CI watch list and recent events. No secrets."""
    return bridge.status()


@app.post("/api/selfdev/bridge/config")
async def api_bridge_config(req: BridgeConfigReq):
    """Change bridge settings. enabled=false is the kill switch: it also cancels the bridge's running task.
    Switching on runs the preflight first and is refused (422, with the reasons) unless every check passes.
    `project_owner`/`project_number` select the GitHub Project board whose Ready items the bridge takes
    (status read from the Project Status field, not labels). Defaults are `goober-swarm` and `3`; set
      `project_number` to `0` to use legacy `goober:ready` label mode."""
    changes = req.model_dump(exclude_none=True)
    pf = None
    preflight_requested = changes.get("enabled", bridge.config["enabled"]) and (
        not bridge.config["enabled"] or any(key in changes for key in ("target_repos", "project_owner", "project_number")))
    if preflight_requested:
        # Preflight the candidate board and allowlist, not the old saved settings.
        previous_config, previous_board = bridge.config, bridge.board
        candidate = dict(previous_config)
        candidate.update(changes)
        bridge.config = candidate
        bridge.board = issue_bridge.project_board.ProjectBoard(
            bridge.gh, owner=candidate["project_owner"], number=candidate["project_number"],
            repo=bridge.repo, repos=candidate["target_repos"])
        try:
            pf = await asyncio.to_thread(bridge.preflight)
        finally:
            bridge.config, bridge.board = previous_config, previous_board
    try:
        return bridge.update_config(changes, preflight=pf)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@app.post("/api/selfdev/bridge/preflight")
async def api_bridge_preflight():
    """Run the preflight checks now (gh, push access, run mode, a free Goober, the workspace clone)."""
    return {"checks": await asyncio.to_thread(bridge.preflight), "status": bridge.status()}


class UpdateConfigReq(BaseModel):
    enabled: bool


@app.get("/api/update")
async def api_update_status():
    """Update check: on/off and the last result. Off by default; comparison only, nothing is downloaded."""
    return updates.status()


@app.post("/api/update/config")
async def api_update_config(req: UpdateConfigReq):
    return updates.set_enabled(req.enabled)


@app.post("/api/update/check")
async def api_update_check():
    """Compare the running version with the latest GitHub release. A failure is reported, never raised."""
    return await asyncio.to_thread(updates.check)


@app.post("/api/selfdev/bridge/tick")
async def api_bridge_tick():
    """Run one bridge step now instead of waiting for the next poll."""
    return {"result": await bridge.tick(), "status": bridge.status()}


# ---------------- Goober Scout: scheduled discovery + candidate approval (issue 7.2-7.6) ----------------
class ScoutConfigReq(BaseModel):
    enabled: Optional[bool] = None
    schedule: Optional[str] = None          # hourly | daily | weekly
    mode: Optional[str] = None              # discovery | suggest | auto
    max_models_per_scan: Optional[int] = None
    max_candidates_per_run: Optional[int] = None
    max_runtime_seconds: Optional[int] = None


@app.get("/api/discovery/scout")
async def api_scout_status():
    """Goober Scout status: config, schedule, last report, candidate counts, audit tail. No secrets."""
    return scout_mgr.status()


@app.post("/api/discovery/scout/config")
async def api_scout_config(req: ScoutConfigReq):
    """Update the discovery config. Invalid values are rejected (422), not guessed; disabled stays the default."""
    changes = {k: v for k, v in req.model_dump().items() if v is not None}
    try:
        return scout_mgr.update_config(changes)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e


@app.post("/api/discovery/scout/run")
async def api_scout_run():
    """Manual scan: always available even while scheduled discovery is disabled (issue 7.6)."""
    report = await asyncio.to_thread(scout_mgr.run, True)
    if report.get("error"):
        raise HTTPException(502, report["error"])
    return report


@app.get("/api/discovery/scout/candidates")
async def api_scout_candidates(status: str = ""):
    """List proposed/approved/rejected Goober candidates (optionally filtered by status)."""
    return {"candidates": scout_mgr.list_candidates(status)}


@app.post("/api/discovery/scout/candidates/{cid}/approve")
async def api_scout_approve(cid: str):
    try:
        candidate = scout_mgr.approve(cid)
    except KeyError:
        raise HTTPException(404, "Unknown candidate") from None
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    return {"candidate": candidate,
            "note": "Approved candidates join the live roster at the next orchestrator start (runtime must support the model)."}


@app.post("/api/discovery/scout/candidates/{cid}/reject")
async def api_scout_reject(cid: str):
    try:
        return {"candidate": scout_mgr.reject(cid)}
    except KeyError:
        raise HTTPException(404, "Unknown candidate") from None
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e


# ---------------- Provider pricing / terms evidence (issue 7.5) ----------------
class ProviderEvidenceReq(BaseModel):
    provider_id: str
    evidence_type: str
    claim: str
    source_url: str
    source_title: str
    content_sha256: str
    expires_at: float
    model_id: Optional[str] = None
    locator: str = ""


class ProviderEvidenceReviewReq(BaseModel):
    decision: str
    reviewer: str
    review_note: str


@app.get("/api/benchmarks/cases")
async def api_benchmark_cases():
    """Return the versioned, bounded benchmark case definitions."""
    return {"benchmark_version": benchmark.BENCHMARK_VERSION, "cases": benchmark_mgr.cases()}


@app.get("/api/benchmarks/fixtures")
async def api_benchmark_fixtures():
    """Return synthetic fixture payloads; these are data, not code to execute."""
    return benchmark_fixtures.fixtures()


@app.get("/api/benchmarks")
async def api_benchmark_summary():
    """Read-only aggregate results; recorded outcomes are not automatic quality certification."""
    try:
        return benchmark_mgr.summary()
    except ValueError as e:
        raise HTTPException(500, "Benchmark history is invalid or unavailable") from e


@app.post("/api/benchmarks/runs")
async def api_benchmark_record(req: Request):
    """Record externally measured and adjudicated outcomes; this endpoint never invokes a model."""
    try:
        payload = await req.json()
    except Exception as e:
        raise HTTPException(400, "Request body must be valid JSON") from e
    allowed = {"model_id", "adjudications", "measurements", "max_cost_usd", "max_runtime_seconds"}
    required = {"model_id", "adjudications", "measurements"}
    if not isinstance(payload, dict) or not required <= set(payload) or set(payload) - allowed:
        raise HTTPException(422, "Expected model_id, adjudications, measurements, and optional budget limits")
    try:
        run = benchmark.record_adjudicated_run(
            benchmark_mgr, payload["model_id"], payload["adjudications"], payload["measurements"],
            max_cost_usd=payload.get("max_cost_usd", 0.0),
            max_runtime_seconds=payload.get("max_runtime_seconds", 300.0),
        )
        return {"run": run, "note": "Externally supplied adjudication; not an automatic model-quality certification."}
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except OSError as e:
        raise HTTPException(500, "Could not persist benchmark history") from e


@app.get("/api/provider-evidence")
async def api_provider_evidence(provider_id: str = "", evidence_type: str = ""):
    try:
        return {"evidence": evidence_mgr.list(provider_id or None, evidence_type or None)}
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@app.get("/api/provider-evidence/readiness")
async def api_provider_evidence_readiness(provider_id: str = "", model_id: str = ""):
    """Advisory coverage of current reviewed evidence; never changes registry trust or routing."""
    if not provider_id.strip():
        raise HTTPException(422, "provider_id is required")
    try:
        return evidence_mgr.readiness(provider_id, model_id or None)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@app.post("/api/provider-evidence")
async def api_add_provider_evidence(req: ProviderEvidenceReq):
    try:
        record = evidence_mgr.add(**req.model_dump())
        return {"evidence": record, "note": "Recorded as unverified. A reviewer must inspect the cited source and attest before it is treated as verified."}
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except OSError as e:
        raise HTTPException(500, "Could not persist provider evidence") from e


@app.post("/api/provider-evidence/{evidence_id}/review")
async def api_review_provider_evidence(evidence_id: str, req: ProviderEvidenceReviewReq):
    try:
        return {"evidence": evidence_mgr.review(evidence_id, **req.model_dump())}
    except KeyError:
        raise HTTPException(404, "Unknown evidence record") from None
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except OSError as e:
        raise HTTPException(500, "Could not persist provider evidence review") from e


@app.post("/api/tasks")
async def api_submit_task(req: TaskReq):
    """Start a work task. The lead is `lead_agent`, or the best ready Goober when empty. Returns the task id."""
    try: return {"task_id": await swarm.submit_task(req.goal, req.lead_agent)}
    except ValueError as e: raise HTTPException(400, str(e))


@app.get("/shots/{path:path}")
async def view_shot(path: str):
    """Screenshots from @SHOT and images users attached (kept in <workspace>/.goober/shots/)."""
    root = (ws_mgr.root / ".goober" / "shots").resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file(): raise HTTPException(404)
    return FileResponse(target, media_type=MEDIA.get(target.suffix.lower()), headers={"Cache-Control": "max-age=86400"})


IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}


IMAGES_MAX = 6   # one Goober turn gets no more


def _store_image(tid: str, data: bytes, ext: str, n: int = 0) -> str:
    path = browser.new_shot_prefix(ws_mgr.root, tid, f"u{n or ''}-").with_suffix("." + ext)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


class AttachedFile(BaseModel): name: str; text: str
class MessageReq(BaseModel):
    text: str = ""
    files: List[AttachedFile] = []   # text files; Goobers read them as task-context/<name>
    images: List[str] = []           # data URLs: png, jpeg, webp or gif, max 8 MB each


@app.post("/api/tasks/{tid}/image")
async def api_task_image(tid: str, request: Request, text: str = ""):
    """Attach an image (raw body; png, jpeg, webp or gif, max 8 MB) to a task's thread, with optional text.
    The lead (or the Goober that asked) gets it; Goobers that can see get the image itself."""
    if tid not in swarm.tasks: raise HTTPException(404, f"Unknown task: {tid}")
    ext = IMAGE_TYPES.get(request.headers.get("content-type", "").split(";")[0].strip())
    if not ext: raise HTTPException(415, "Send a png, jpeg, webp or gif image")
    data = await request.body()
    if not data or len(data) > 8 * 1024 * 1024: raise HTTPException(413, "Images up to 8 MB")
    try: return {"task_id": await swarm.continue_task(tid, text, images=[_store_image(tid, data, ext)])}
    except ValueError as e: raise HTTPException(404, str(e))


@app.post("/api/tasks/{tid}/message")
async def api_task_message(tid: str, req: MessageReq):
    """Send a follow-up into a task's thread. Goes to the lead (or into a conversation); reopens a finished task.
    `files` are text files (`name`, `text`; 20 per task, 200 kB each, 1 MB together) and `images` are data URLs."""
    if tid not in swarm.tasks: raise HTTPException(404, f"Unknown task: {tid}")
    if len(req.images) > IMAGES_MAX: raise HTTPException(413, f"At most {IMAGES_MAX} images in one message")
    images = []
    for url in req.images:
        head, _, body = url.partition(";base64,")
        if not (ext := IMAGE_TYPES.get(head.removeprefix("data:"))): raise HTTPException(415, "Images must be png, jpeg, webp or gif")
        try: data = base64.b64decode(body, validate=True)
        except ValueError: raise HTTPException(422, "An image could not be read") from None
        if not data or len(data) > 8 * 1024 * 1024: raise HTTPException(413, "Images up to 8 MB")
        images.append((data, ext))
    try:
        return {"task_id": await swarm.continue_task(
            tid, req.text, images=[_store_image(tid, d, x, n) for n, (d, x) in enumerate(images, 1)],
            files=[(f.name, f.text) for f in req.files])}
    except ValueError as e: raise HTTPException(422 if req.files else 404, str(e))


class TopicReq(BaseModel): topic: str = ""; size: int = 4
class SubtaskReq(BaseModel): text: str; agent: str = ""
class TemplateReq(BaseModel): template: str; text: str = ""
class SettingsReq(BaseModel):
    bidding: Optional[str] = None
    review: Optional[bool] = None
    run_mode: Optional[str] = None
    paid: Optional[str] = None
    run_allow: Optional[List[str]] = None
    sandbox: Optional[bool] = None
    run_sites: Optional[List[str]] = None      # sites every sandboxed command may reach (#349)
    searxng_url: Optional[str] = None
    net_mode: Optional[str] = None             # what the VM's own programs may reach (#347)
    net_browse: Optional[str] = None           # the same for the browser
    net_filter: Optional[str] = None           # a resolver that refuses known bad sites (#350)
    safe_search: Optional[bool] = None
    web_guard: Optional[bool] = None           # ask before risky steps once a task has read a stranger's text (#352)
    questions: Optional[str] = None            # who answers what the person would be asked: all|fishy|none (#361)
    ask_minutes: Optional[int] = None          # a question nobody answers is a no after this long; 0: it waits
    net_sites: Optional[List[str]] = None
    net_denied: Optional[List[str]] = None
    tool_goobers: Optional[List[str]] = None   # Goobers that get the swarm's tools as tool calls (#116)
class RunDecisionReq(BaseModel): decision: str; pattern: str = ""
class SiteDecisionReq(BaseModel): host: str; decision: str
class OnReq(BaseModel): on: bool


@app.post("/api/tasks/demo")
async def api_task_demo(req: TopicReq):
    """Start a demo task: the swarm builds an animated web page in parallel. `topic` sets the theme."""
    return {"task_id": await swarm.submit_demo(req.topic.strip())}


@app.post("/api/tasks/chat")
async def api_task_chat(req: TopicReq):
    """Start an endless conversation between Goobers from different providers. `topic` is optional; `size` is how
    many take part (default 4, 0 = every ready Goober). Links in the topic are read and screenshotted first."""
    try: return {"task_id": await swarm.submit_chat(req.topic.strip(), max(0, min(req.size, 30)))}
    except ValueError as e: raise HTTPException(409, str(e))


@app.post("/api/swarm")
async def api_swarm_toggle(req: OnReq):
    """Global on/off. Off stops every running turn and holds all queued work; on resumes it."""
    swarm.set_enabled(req.on)
    return {"enabled": swarm.enabled}


@app.post("/api/tasks/{tid}/toggle")
async def api_task_toggle(tid: str):
    """Per-task on/off: pause (stops its running turns, parks its messages) or resume. Returns the new status."""
    try: return {"status": await swarm.toggle_task(tid)}
    except ValueError as e: raise HTTPException(404, str(e))


@app.get("/view/{path:path}")
async def view_file(path: str):
    """Serve workspace files (e.g. demo pages the swarm built) for viewing in the browser."""
    try: target = ws_mgr._safe_path(path)
    except Exception: raise HTTPException(404)
    if ".git" in target.parts: raise HTTPException(404)  # remotes/credentials live there
    if target.is_dir(): target = target / "index.html"
    if not target.is_file(): raise HTTPException(404)
    return FileResponse(target, headers={"Cache-Control": "no-store"})


@app.get("/api/tasks/{tid}/trace")
def api_task_trace(tid: str, limit: int = 500):
    """The task's spans (turns, tool calls, handoffs) and where its time went."""
    if tid not in swarm.tasks: raise HTTPException(404, "Unknown task")
    return {"summary": swarm.tracer.summary(tid), "spans": swarm.tracer.read(tid, limit=max(1, min(limit, 2000)))}


@app.get("/api/tasks/{tid}/messages")
async def api_task_messages(tid: str, since: float = 0, limit: int = 2000):
    """A task's full message history (oldest first). `since` (a timestamp) returns only newer messages."""
    if tid not in swarm.tasks: raise HTTPException(404, f"Unknown task: {tid}")
    return {"messages": db.load_task_messages(tid, since=since, limit=min(limit, 5000))}


@app.delete("/api/tasks/{tid}")
async def api_task_delete(tid: str):
    """Delete a task with its subtasks and messages (a running task is cancelled first). Files stay in the workspace."""
    if not swarm.delete_task(tid): raise HTTPException(404, f"Unknown task: {tid}")
    return {"ok": True}


@app.post("/api/tasks/clear-finished")
async def api_tasks_clear():
    """Delete every task that is not running or paused."""
    return {"deleted": swarm.clear_finished()}


@app.post("/api/tasks/{tid}/subtasks")
async def api_add_subtask(tid: str, req: SubtaskReq):
    """Add a subtask. It's assigned automatically (bidding), or to `agent` if given; the result goes to the lead."""
    try: return {"subtask": await swarm.add_subtask(tid, req.text, req.agent)}
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/api/tasks/{tid}/subtasks/{sid}/retry")
async def api_retry_subtask(tid: str, sid: str):
    """Redo a finished, blocked or cancelled subtask, preferably with a different Goober."""
    try: return {"subtask": await swarm.retry_subtask(tid, sid)}
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/api/tasks/{tid}/retry")
async def api_retry_task(tid: str):
    """Hand the task to a different lead (chosen automatically), continuing from the current state."""
    try: return {"task_id": await swarm.retry_task(tid)}
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/api/tasks/template")
async def api_task_template(req: TemplateReq):
    """Start a task from a template (`fix-tests`, `docs`, `review`, `feature`, `design`, `marketing-copy`,
    `marketing-seo`, `marketing-competitors`, `marketing-social`, `marketing-newsletter`); `text` is appended to it."""
    try: return {"task_id": await swarm.submit_template(req.template, req.text)}
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/api/settings")
async def api_settings(req: SettingsReq):
    """Change orchestration settings: `bidding` (full|quick), `review` (bool), `run_mode` (off|ask|all), `run_allow`,
    `paid` (last|equal|never), `sandbox` (bool: run commands as goober-task in a sandbox),
    `run_sites` (sites every sandboxed command may reach: "example.com", "*.example.com" or "*"),
    `net_mode` and `net_browse` (listed|open: what the VM's programs and its browser may reach, #347), `net_sites` (sites added
    to the VM's list), `net_denied` (sites refused without asking), `net_filter` (off|malware|family: a DNS resolver that refuses known bad
    sites), `safe_search` (bool), `web_guard` (bool, #352), `questions` (all: ask the person; fishy: another Goober judges, and
    the person is asked when it isn't sure; none: the same, but then it is refused), `ask_minutes` (0|5|15|60|240, #361),
    `searxng_url` (str: http/https URL for web search, trailing slash stripped)."""
    # Best-effort observational policy check — never blocks or enforces existing run mode
    try:
        check("RUN", {"cmd": "settings_update", "bidding": req.bidding, "run_mode": req.run_mode}, context={"phase": "settings"})
    except Exception:
        pass
    # Validate and apply searxng_url
    searxng_val = None
    if req.searxng_url is not None:
        url = req.searxng_url.rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(400, "searxng_url must be empty or a valid http/https URL")
        searxng_val = url
    try:
        out = swarm.update_settings(req.bidding, req.review, req.run_mode, req.run_allow, req.paid, req.sandbox, searxng_val,
                                    req.tool_goobers, req.run_sites, req.net_mode, req.net_browse, req.net_sites, req.net_denied,
                                    req.net_filter, req.safe_search, req.web_guard, req.questions, req.ask_minutes)
    except ValueError as e: raise HTTPException(400, str(e))
    await asyncio.to_thread(swarm.net.sync)
    # Apply live to the shared search object if accessible
    try:
        if searxng_val is not None and hasattr(swarm.web, "set_searxng_url"):
            swarm.web.set_searxng_url(searxng_val)
    except Exception:
        pass
    return out


@app.post("/api/network/site")
async def api_network_site(req: SiteDecisionReq):
    """Answer the question about a refused site: `decision` is once (an hour), always or deny."""
    try: await asyncio.to_thread(swarm.decide_site, req.host, req.decision)
    except ValueError as e: raise HTTPException(400, str(e))
    except OSError as e: raise HTTPException(503, f"the VM's network proxy is not answering: {e}")
    return {"ok": True}


@app.get("/api/network/default")
async def api_network_default():
    """The sites the VM may reach without a setting, and the ones that are known trackers or places to drop data (#361)."""
    return {"sites": sorted({*egress.BASE_SITES, *sites.SERVICES}), "tracking": sorted(sites.names("tracking")), "drop": sorted(sites.names("drop"))}


@app.get("/api/network/log")
async def api_network_log(task: str = "", limit: int = 500, before: float = 0, download: bool = False):
    """The VM's connections, newest first (#348): time, site, address, port, allowed or refused, bytes, and the task, Goober and
    tool that made it (`who`, as they said themselves). `download=true` saves them as a JSON Lines file."""
    try: rows = await asyncio.to_thread(swarm.net.log, task, 5000 if download else max(1, min(limit, 5000)), before)
    except (OSError, ValueError) as e: raise HTTPException(503, f"the VM's network proxy is not answering: {e}")
    if not download: return {"log": rows}
    return Response("".join(json.dumps(r) + "\n" for r in rows), media_type="application/x-ndjson",
                    headers={"Content-Disposition": 'attachment; filename="goober-connections.jsonl"'})


_deciding = set()   # answers whose command still runs


@app.post("/api/runs/{rid}")
async def api_run_decision(rid: str, req: RunDecisionReq):
    """Answer a pending @RUN: `allow` (once), `task` (this and the rest of the task),
    `always` (add `pattern`, or the command, to the allowlist) or `deny`."""
    if req.decision not in ("allow", "task", "always", "deny"): raise HTTPException(400, "decision: allow | task | always | deny")
    job = asyncio.create_task(swarm.decide_run(rid, req.decision, req.pattern))
    _deciding.add(job); job.add_done_callback(_deciding.discard)
    # The command can run for minutes. A browser has six connections to one site, so a few held answers froze the whole page.
    await asyncio.wait({job}, timeout=1)
    try:
        if job.done(): job.result()
    except ValueError as e: raise HTTPException(404, str(e))
    return {"decision": req.decision}


@app.post("/api/tasks/{tid}/allow")
async def api_task_allow(tid: str):
    """Allow everything in this task until it ends, and answer the questions that wait. A new site still asks."""
    if tid not in swarm.tasks: raise HTTPException(404, f"Unknown task: {tid}")
    if swarm.tasks[tid]["status"] not in ("RUNNING", "PAUSED"): raise HTTPException(409, "This task has ended. Send it a message first")
    return {"answered": swarm.allow_task(tid)}


@app.post("/api/tasks/{tid}/jobs/{jid}/stop")
async def api_job_stop(tid: str, jid: str):
    """Stop a long-running job of this task. The files it made so far come back into the repo, and its Goober is told."""
    if tid not in swarm.tasks: raise HTTPException(404, f"Unknown task: {tid}")
    try: return {"output": await swarm.stop_job(tid, jid, by="USER")}
    except ValueError as e: raise HTTPException(409, str(e))


@app.post("/api/tasks/{tid}/cancel")
async def api_task_cancel(tid: str):
    """Cancel a running or paused task and stop its in-flight turns."""
    if tid not in swarm.tasks: raise HTTPException(404, f"Unknown task: {tid}")
    return {"ok": swarm.cancel_task(tid)}


@app.post("/api/message")
async def api_direct_message(req: DirectMsgReq):
    """Send a message straight to one Goober, outside any task."""
    try: await swarm.send_direct(req.agent_name, req.message)
    except ValueError as e: raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/probe")
async def api_probe():
    """Ask every ready Goober for its strengths and store them as its talents (used for delegation)."""
    asyncio.create_task(swarm.probe_talents())
    return {"ok": True}


@app.post("/api/health-check")
async def api_hc():
    """Health-ping every installed Goober; flips each to READY or NEEDS_AUTH."""
    asyncio.create_task(agent_mgr.health_check_all())
    return {"ok": True}


@app.post("/api/agents/{name}/health")
async def api_agent_health(name: str):
    """Health-ping one Goober."""
    _agent_or_404(name); asyncio.create_task(agent_mgr.verify(name)); return {"ok": True}


@app.post("/api/agents/{name}/probe")
async def api_agent_probe(name: str):
    """Re-learn one Goober's talents and re-run its vision check."""
    _agent_or_404(name)

    async def _go():
        if await swarm._probe_one(name.upper()): await swarm._probe_vision(name.upper())
    asyncio.create_task(_go()); return {"ok": True}


@app.post("/api/env")
async def api_save_env(req: EnvKeyReq):
    """Save (or, with an empty value, delete) a key in the VM's ~/.config/goober/.env."""
    try: agent_mgr.save_env_key(req.key, req.value)
    except ValueError as e: raise HTTPException(400, str(e))
    return {"ok": True}


class AgentKeyReq(BaseModel): key: str = ""


@app.post("/api/agents/{name}/key")
async def api_agent_key(name: str, req: AgentKeyReq):
    """Save the API key a Goober uses (from its Auth panel; empty = remove). Stored only in the VM's
    ~/.config/goober/.env; every Goober using the same key is re-checked. Returns the key's name."""
    _agent_or_404(name)
    try: return {"output": f"Saved {agent_mgr.save_agent_key(name, req.key)}" if req.key.strip() else
                 f"Removed {agent_mgr.save_agent_key(name, '')}"}
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/api/oauth-relay")
async def api_oauth_relay(req: RelayReq):
    """Replay an OAuth redirect to http://localhost:PORT/... inside the VM, where the CLI's callback server listens."""
    _agent_or_404(req.agent_name)
    return {"output": await agent_mgr.relay_localhost_url(req.agent_name, req.url)}


@app.post("/api/agents/{name}/interactive/{mode}")
async def api_interactive(name: str, mode: str):
    """Open an interactive terminal session: `auth` (the CLI's login), `tui` (its own UI on the swarm conversation) or `shell`."""
    _agent_or_404(name)
    try: await agent_mgr.start_interactive(name, mode=mode)
    except (ValueError, RuntimeError) as e: raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/agents/{name}/input")
async def api_input(name: str, req: TextReq):
    """Smart paste: API keys -> .env, http://localhost callbacks -> relayed in-VM, anything else typed + Enter."""
    _agent_or_404(name)
    try: return {"output": await agent_mgr.submit_input(name, req.text)}
    except (ValueError, RuntimeError) as e: raise HTTPException(409, str(e))


@app.post("/api/agents/{name}/kill")
async def api_kill(name: str):
    """Kill the Goober's running process or session."""
    _agent_or_404(name)
    return {"ok": agent_mgr.kill(name)}


@app.post("/api/agents/{name}/reset")
async def api_reset(name: str):
    """Reset the Goober's context: turn counter and persistent conversation."""
    _agent_or_404(name); agent_mgr.reset_context(name, "Manual reset."); return {"ok": True}


_gh = {"user": "", "at": 0.0, "busy": False}


async def _gh_refresh():
    _gh["busy"] = True
    try: _gh["user"] = await asyncio.to_thread(git_fs.gh_user)
    finally: _gh["at"], _gh["busy"] = time.time(), False


def gh_state() -> dict:
    """GitHub sign-in as last checked (re-checked in the background every 60s)."""
    if not _gh["busy"] and time.time() - _gh["at"] > 60: asyncio.create_task(_gh_refresh())
    return {"user": _gh["user"], "checked": _gh["at"] > 0}


@app.post("/api/git/auth")
async def api_git_auth():
    """Start a headless `gh auth login`: returns the state and, once read, the one-time code and URL to open."""
    return gh_login.start()


@app.get("/api/git/auth")
async def api_git_auth_state():
    """The GitHub sign-in state: idle | waiting | ok | error, with the code and URL while waiting."""
    st = gh_login.state()
    if st["state"] == "ok" and not _gh["busy"] and time.time() - _gh["at"] > 5:
        await _gh_refresh()   # signed in: look up who, so the dialog can show it
    return st


@app.get("/api/tailscale")
async def api_tailscale():
    """Tailscale state in the VM: NotInstalled | NeedsLogin (auth_url) | Running (url on your tailnet) | Stopped…"""
    return await asyncio.to_thread(tailscale.status)


@app.post("/api/tailscale/{action}")
async def api_tailscale_action(action: str):
    """up: connect (starts the sign-in) · down: disconnect · logout: leave the tailnet."""
    try:
        if action == "up": return await tailscale.up()
        if action == "down": return await asyncio.to_thread(tailscale.down)
        if action == "logout": return await asyncio.to_thread(tailscale.logout)
    except (RuntimeError, OSError) as e: raise HTTPException(409, str(e))
    raise HTTPException(404, "Unknown action")


class TokenReq(BaseModel): token: str


@app.get("/api/telegram")
async def api_telegram():
    """Telegram bot state: configured (token set), bot name, paired (your chat), and the pairing link while unpaired."""
    return tg.view()


@app.post("/api/telegram")
async def api_telegram_token(req: TokenReq):
    """Set the bot token (from @BotFather). Checked with Telegram; then open the returned link and press Start."""
    try: return await tg.set_token(req.token)
    except ValueError as e: raise HTTPException(400, str(e))
    except Exception as e: raise HTTPException(502, f"Couldn't reach Telegram: {e}")


@app.delete("/api/telegram")
async def api_telegram_forget():
    """Disconnect: forget the token and the paired chat."""
    return tg.forget()


@app.get("/api/git")
async def api_git():
    """GitHub sign-in, the workspace's repos and the active one."""
    return {"github": gh_state(), "repos": await asyncio.to_thread(ws_mgr.repos), "active": str(ws_mgr.active_repo)}


@app.post("/api/git/use")
async def api_git_use(req: GitUseReq):
    """Make workspace/<name> the active repo ('' = the workspace itself)."""
    return {"output": ws_mgr.use_repo(req.name)}


@app.post("/api/git/clone")
async def api_clone(req: GitCloneReq):
    """Clone a repository into the workspace and make it the active repo."""
    return {"output": await asyncio.to_thread(ws_mgr.clone_repo, req.repo_url, req.branch)}


@app.post("/api/git/push")
async def api_push(req: GitPushReq):
    """Commit all workspace changes and push them to `branch`."""
    return {"output": await asyncio.to_thread(ws_mgr.git_commit_and_push, req.commit_message, req.branch)}


# ---------------- Paired devices (the phone app, through CORVAX) ----------------
class DeviceReq(BaseModel): name: str


@app.get("/api/devices")
async def api_devices():
    """Paired devices, devices that wait for your yes (with the code to compare), and unused pairing links."""
    return devices.view()


@app.post("/api/devices/link")
async def api_device_link():
    """Make a pairing link: it works once, for 10 minutes. `qr` holds the QR code's rows. It is only shown this once."""
    return _verse_call(devices.link)


@app.delete("/api/devices/links/{i}")
async def api_device_link_cancel(i: str):
    """Cancel an unused pairing link."""
    devices.cancel_link(i); return devices.view()


@app.post("/api/devices/waiting/{address}")
async def api_device_decide(address: str, req: VerseDecideReq):
    """Allow or refuse a device that opened a pairing link."""
    return {"output": _verse_call(lambda: devices.decide(address, req.accept))}


@app.post("/api/devices/{address}")
async def api_device_rename(address: str, req: DeviceReq):
    """Rename a paired device."""
    return {"output": _verse_call(lambda: devices.rename(address, req.name))}


@app.delete("/api/devices/{address}")
async def api_device_remove(address: str):
    """Remove a paired device: it is disconnected at once, and needs a new link to come back."""
    return {"output": _verse_call(lambda: devices.remove(address))}


# ---------------- The Gooberverse (other swarms, over iroh) ----------------
def _verse_call(fn):
    try: return fn()
    except (ValueError, RuntimeError) as e: raise HTTPException(400, str(e))


async def _verse_await(coro):
    try: return await coro
    except (ValueError, RuntimeError) as e: raise HTTPException(400, str(e))


@app.get("/api/verse")
async def api_verse():
    """This swarm's Gooberverse identity, friends (with online state), requests and pending joins."""
    return verse.state()


@app.post("/api/verse/me")
async def api_verse_me(req: VerseMeReq):
    """Set this swarm's name, colour and line about itself (friends see them, and the plaza while you're in it)."""
    _verse_call(lambda: verse.set_me(req.name, req.color, req.line)); return verse.state()


@app.post("/api/verse/invite")
async def api_verse_invite():
    """A new invite link (single use, valid 7 days)."""
    return {"link": _verse_call(verse.invite)}


@app.post("/api/verse/join")
async def api_verse_join(req: VerseJoinReq):
    """Use someone's invite link: asks their swarm to connect."""
    return {"output": await _verse_await(verse.join(req.link))}


@app.post("/api/verse/requests/{rid}")
async def api_verse_decide(rid: str, req: VerseDecideReq):
    """Accept or decline a swarm that used one of your invites."""
    return {"output": await _verse_await(verse.decide(rid, req.accept))}


@app.post("/api/verse/friends/{fid}/talk")
async def api_verse_talk(fid: str, req: VerseTalkReq):
    """Do your Goobers join conversations with this friend? per_hour = most messages they send an hour; rounds = most
    replies in a row before a person has to say something."""
    return {"output": _verse_call(lambda: verse.set_talk(fid, req.on, req.per_hour, req.rounds))}


@app.post("/api/verse/rooms")
async def api_verse_room(req: VerseRoomReq):
    """Start a conversation with a friend's swarm."""
    return {"room": await _verse_await(verse.start_room(req.friend, req.topic))}


@app.get("/api/verse/said")
async def api_verse_said():
    """What your Goobers told friends and the plaza in the last 7 days, from the conversations kept here."""
    return verse.goobers_said()


@app.get("/api/verse/rooms/{rid}")
async def api_verse_thread(rid: str):
    """A whole conversation: messages, help requests and every step those took, oldest first."""
    return _verse_call(lambda: verse.thread(rid))


@app.post("/api/verse/rooms/{rid}/say")
async def api_verse_say(rid: str, req: TextReq):
    """Write in a conversation (as a person)."""
    await _verse_await(verse.say(rid, req.text)); return {"ok": True}


@app.delete("/api/verse/rooms/{rid}")
async def api_verse_room_close(rid: str):
    return {"output": _verse_call(lambda: verse.close_room(rid))}


@app.post("/api/verse/friends/{fid}/help")
async def api_verse_ask_help(fid: str, req: VerseHelpReq):
    """Ask a friend's swarm for help: a brief plus files from your active repo (secrets, emails and user names are
    replaced before sending). They accept or decline; you get the changed files back to review and apply. room = the
    conversation it belongs to (without one it gets its own); seen = the value from the preview, so that nothing else is sent."""
    return {"output": await _verse_await(verse.ask_help(fid, req.brief, req.files, req.whole, req.room, req.seen))}


@app.post("/api/verse/help-preview")
async def api_verse_help_preview(req: VerseHelpReq):
    """What a help request would send, with secrets, emails and user names already replaced. Nothing leaves."""
    return _verse_call(lambda: verse.help_preview(req.brief, req.files, req.whole))


@app.post("/api/verse/help/{req_id}")
async def api_verse_help_decide(req_id: str, req: VerseDecideReq):
    """Accept (your swarm does it as a task in its own folder) or decline a friend's help request."""
    return {"output": await _verse_await(verse.decide_help(req_id, req.accept))}


@app.get("/api/verse/asks/{req_id}")
async def api_verse_ask_detail(req_id: str):
    """One of your help requests, with the files the friend's swarm sent back."""
    return _verse_call(lambda: verse.ask_detail(req_id))


@app.post("/api/verse/asks/{req_id}/apply")
async def api_verse_ask_apply(req_id: str):
    """Write the files a friend's swarm sent back into your repo."""
    return {"output": _verse_call(lambda: verse.apply_help(req_id))}


@app.post("/api/verse/asks/{req_id}/back")
async def api_verse_ask_back(req_id: str, req: VerseBackReq):
    """Send a result back with a comment: the friend says yes or no again, and their swarm goes on in the same folder."""
    return {"output": await _verse_await(verse.send_back(req_id, req.comment))}


@app.delete("/api/verse/list/{kind}/{req_id}")
async def api_verse_dismiss(kind: str, req_id: str):
    """Remove a finished help request from the list (kind: help = for you, asks = yours)."""
    return {"output": _verse_call(lambda: verse.dismiss(kind, req_id))}


class PlazaSayReq(BaseModel): text: str; label: str = ""
class PlazaReq(BaseModel):
    on: bool
    talk: bool = False
    per_hour: int = 6


@app.post("/api/verse/plaza")
async def api_plaza(req: PlazaReq):
    """Join or leave the plaza (a public lobby of swarms). talk: your Goobers answer people there, at most per_hour
    messages an hour and only while your swarm has no task running."""
    return {"output": await _verse_await(verse.set_plaza(req.on, req.talk, req.per_hour))}


@app.post("/api/verse/plaza/say")
async def api_plaza_say(req: PlazaSayReq):
    """Post in the plaza (checked for your secrets first). label: help, show or chat, or none."""
    await _verse_await(verse.plaza_say(req.text, label=req.label)); return {"ok": True}


@app.post("/api/verse/plaza/invite/{sid}")
async def api_plaza_invite(sid: str):
    """Send one plaza swarm a private invite to connect."""
    return {"output": await _verse_await(verse.plaza_invite(sid))}


@app.post("/api/verse/plaza/invites/{sid}")
async def api_plaza_invite_answer(sid: str, req: VerseDecideReq):
    """Accept or ignore an invite someone sent you from the plaza."""
    return {"output": await _verse_await(verse.plaza_invite_answer(sid, req.accept))}


class MuteReq(BaseModel): mute: bool = True


@app.post("/api/verse/plaza/mute/{sid}")
async def api_plaza_mute(sid: str, req: MuteReq):
    """Mute (or unmute) a swarm in the plaza: you stop seeing its messages."""
    return {"output": _verse_call(lambda: verse.mute(sid, req.mute))}


@app.delete("/api/verse/friends/{fid}")
async def api_verse_remove(fid: str):
    """Disconnect from a swarm (it's told, and can't reach you anymore)."""
    return {"output": await _verse_await(verse.remove(fid))}


@app.delete("/api/verse/joining/{sid}")
async def api_verse_cancel_join(sid: str):
    """Forget a request you sent (their later "accepted" is then ignored)."""
    return {"output": await _verse_await(verse.cancel_join(sid))}


# ---------------- Bidirectional terminal ----------------
@app.websocket("/ws/terminal/{name}")
async def ws_terminal(ws: WebSocket, name: str):
    """Bidirectional terminal: receives the backlog then live PTY bytes; send keystrokes as bytes/text, or {"resize":{"rows","cols"}}."""
    # This browser-only endpoint grants interactive shell access. Require a same-origin browser handshake
    # before accepting it; Host/DNS-rebinding checks alone do not prevent cross-site WebSocket hijacking.
    if not websocket_origin_is_same_origin(
        ws.headers.get("origin"), ws.headers.get("host"), ws.scope.get("scheme", "")
    ):
        await ws.close(code=1008)
        return
    if session_claims(ws) is None:
        await ws.close(code=1008)
        return
    a = agent_mgr.get(name)
    if not a:
        await ws.close(code=1008); return
    await ws.accept()
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    backlog = b"".join(a.buf)  # snapshot + subscribe with no await in between: no chunk lost or duplicated
    a.subs.append(q)

    async def sender():
        try:
            if backlog: await ws.send_bytes(backlog)
            while True: await ws.send_bytes(await q.get())
        except Exception:
            pass

    send_task = asyncio.create_task(sender())
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect": break
            if msg.get("bytes"):
                agent_mgr.write_pty(name, msg["bytes"])
            elif msg.get("text"):
                txt = msg["text"]
                if txt.startswith("{"):
                    try:
                        ctl = json.loads(txt)
                        if "resize" in ctl:
                            agent_mgr.resize_pty(name, int(ctl["resize"]["rows"]), int(ctl["resize"]["cols"]))
                        continue
                    except (ValueError, KeyError, TypeError):
                        pass
                agent_mgr.write_pty(name, txt.encode("utf-8"))
    except WebSocketDisconnect:
        pass
    finally:
        send_task.cancel()
        if q in a.subs: a.subs.remove(q)
