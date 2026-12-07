import asyncio, json, logging, os, socket, time
from pathlib import Path
from typing import List, Optional
import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
import browser, git_fs, tailscale
from telegram import Telegram
from link import Verse
from agents import AgentManager
from db import SwarmDB
from git_fs import WorkspaceManager
from protocol import SwarmOrchestrator

log = logging.getLogger("goober")
WS_ROOT = os.environ.get("GOOBER_WS_ROOT", "/home/aiuser/workspace")
STATIC_DIR = Path(__file__).parent / "static"
MCP_PORT = int(os.environ.get("GOOBER_MCP_PORT", "5762"))   # (both overridable: a second test swarm in one VM)

db = SwarmDB(f"{WS_ROOT}/.goober_swarm.db")
ws_mgr = WorkspaceManager(WS_ROOT)
agent_mgr = AgentManager(WS_ROOT, db)
swarm = SwarmOrchestrator(agent_mgr, ws_mgr, db)
verse = Verse(log=lambda text: swarm.log_msg("ORCHESTRATOR", "USER", "SYSTEM", text))
tg = Telegram(swarm, verse, agent_mgr)

app = FastAPI(title="Goober Swarm Orchestrator")

# ---------------- MCP (SDK v2) ----------------
mcp = MCPServer("GooberSwarm", instructions="Drive a swarm of CLI coding agents ('Goobers') inside an isolated VM.")


@mcp.tool()
async def submit_task(goal: str, lead_agent: str = "") -> str:
    """Submit a coding or research goal to the Goober AI swarm. The orchestrator picks the lead automatically unless
    `lead_agent` names one. Returns a task id; poll get_swarm_status."""
    return f"Submitted task {await swarm.submit_task(goal, lead_agent or None)}"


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
def git_clone_repo(repo_url: str, branch: str = "") -> str:
    """Clone a GitHub repository into the VM workspace and make it the active repo."""
    return ws_mgr.clone_repo(repo_url, branch)


@mcp.tool()
def git_push_changes(commit_message: str, branch: str = "ai-goober-swarm") -> str:
    """Commit and push workspace changes to GitHub."""
    return ws_mgr.git_commit_and_push(commit_message, branch)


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
    return http_app


_mcp_server: Optional[uvicorn.Server] = None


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


@app.on_event("startup")
async def startup_event():
    asyncio.create_task(serve_mcp())
    asyncio.create_task(agent_mgr.refresh_models(force=True))
    swarm.start_background()
    verse.attach(swarm)
    tg.start()


@app.on_event("shutdown")
async def shutdown_event():
    if _mcp_server: _mcp_server.should_exit = True
    for a in agent_mgr.agents.values():
        agent_mgr._kill(a.proc)
        agent_mgr.close_session(a)


# ---------------- HTTP API ----------------
class TaskReq(BaseModel): goal: str; lead_agent: Optional[str] = None
class DirectMsgReq(BaseModel): agent_name: str; message: str
class TextReq(BaseModel): text: str
class EnvKeyReq(BaseModel): key: str; value: str
class RelayReq(BaseModel): agent_name: str; url: str
class GitCloneReq(BaseModel): repo_url: str; branch: str = ""
class GitUseReq(BaseModel): name: str = ""
class VerseMeReq(BaseModel): name: str; color: str = ""
class VerseJoinReq(BaseModel): link: str
class VerseTalkReq(BaseModel):
    on: bool
    per_hour: int = 20
    rounds: int = 4


class VerseRoomReq(BaseModel): friend: str; topic: str
class VerseHelpReq(BaseModel): brief: str; files: List[str] = []; whole: bool = False


class VerseDecideReq(BaseModel): accept: bool
class GitPushReq(BaseModel): commit_message: str; branch: str = "ai-goober-swarm"


def _agent_or_404(name: str):
    a = agent_mgr.get(name)
    if not a: raise HTTPException(404, f"Unknown Goober: {name}")
    return a


@app.get("/", response_class=HTMLResponse)
async def index():
    """The web app (single page)."""
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt():
    """Plain-text pointers for AI clients: MCP and HTTP endpoints."""
    u = "http://127.0.0.1"
    return (f"# Goober Swarm\nMCP Streamable HTTP: {u}:{MCP_PORT}/mcp\nMCP SSE: {u}:{MCP_PORT}/sse\nHTTP API: {u}:5700\n"
            "Tools: submit_task, get_swarm_status, get_conversation_log, message_agent, git_clone_repo, git_push_changes\n")


@app.get("/api/status")
async def api_status():
    """Everything the web app shows: agents, tasks, recent feed, saved keys (masked), swarm on/off, git status."""
    agents = agent_mgr.all_states()
    for a in agents:
        a["stats"] = swarm.stats_for(a["name"])
        a["recent_work"] = swarm.recent_work(a["name"])
        a["doing"] = swarm.doing(a["name"])
    return {"active_repo": str(ws_mgr.active_repo), "git_status": ws_mgr.git_status(), "github": gh_state(), "verse": verse.state(), "agents": agents,
            "tasks": list(swarm.tasks.values())[-30:], "feed": [m.to_dict() for m in list(swarm.feed)[-300:]],
            "enabled": swarm.enabled, "settings": swarm.settings,
            "pending_runs": list(swarm.pending_runs.values()),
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
    return FileResponse(target, headers={"Cache-Control": "max-age=86400"})


IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}


@app.post("/api/tasks/{tid}/image")
async def api_task_image(tid: str, request: Request, text: str = ""):
    """Attach an image (raw body; png, jpeg, webp or gif, max 8 MB) to a task's thread, with optional text.
    The lead (or the Goober that asked) gets it; Goobers that can see get the image itself."""
    if tid not in swarm.tasks: raise HTTPException(404, f"Unknown task: {tid}")
    ext = IMAGE_TYPES.get(request.headers.get("content-type", "").split(";")[0].strip())
    if not ext: raise HTTPException(415, "Send a png, jpeg, webp or gif image")
    data = await request.body()
    if not data or len(data) > 8 * 1024 * 1024: raise HTTPException(413, "Images up to 8 MB")
    path = browser.new_shot_prefix(ws_mgr.root, tid, "u").with_suffix("." + ext)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    try: return {"task_id": await swarm.continue_task(tid, text, images=[str(path)])}
    except ValueError as e: raise HTTPException(404, str(e))


@app.post("/api/tasks/{tid}/message")
async def api_task_message(tid: str, req: TextReq):
    """Send a follow-up into a task's thread. Goes to the lead (or into a conversation); reopens a finished task."""
    try: return {"task_id": await swarm.continue_task(tid, req.text)}
    except ValueError as e: raise HTTPException(404, str(e))


class TopicReq(BaseModel): topic: str = ""; size: int = 4
class SubtaskReq(BaseModel): text: str; agent: str = ""
class TemplateReq(BaseModel): template: str; text: str = ""
class SettingsReq(BaseModel):
    bidding: Optional[str] = None
    review: Optional[bool] = None
    run_mode: Optional[str] = None
    paid: Optional[str] = None
    run_allow: Optional[List[str]] = None
class RunDecisionReq(BaseModel): decision: str; pattern: str = ""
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
    """Start a task from a template (`fix-tests`, `docs`, `review`, `feature`); `text` is appended to it."""
    try: return {"task_id": await swarm.submit_template(req.template, req.text)}
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/api/settings")
async def api_settings(req: SettingsReq):
    """Change orchestration settings: `bidding` (full|quick), `review` (bool), `run_mode` (off|ask|all), `run_allow`."""
    try: return swarm.update_settings(req.bidding, req.review, req.run_mode, req.run_allow, req.paid)
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/api/runs/{rid}")
async def api_run_decision(rid: str, req: RunDecisionReq):
    """Answer a pending @RUN: `allow` (once), `always` (add `pattern`, or the command, to the allowlist) or `deny`."""
    if req.decision not in ("allow", "always", "deny"): raise HTTPException(400, "decision: allow | always | deny")
    try: return {"decision": await swarm.decide_run(rid, req.decision, req.pattern)}
    except ValueError as e: raise HTTPException(404, str(e))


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
    """Run `gh auth login` (browser + device code) in an idle Goober's terminal; git then uses it for private repos."""
    states = agent_mgr.all_states()
    idle = [a["name"] for a in states if a.get("installed") and not a.get("interactive") and a.get("status") == "IDLE"]
    if not idle: raise HTTPException(409, "No idle terminal right now; try again in a moment.")
    name = "DERP" if "DERP" in idle else idle[0]
    try: await agent_mgr.start_interactive(name, mode="auth", custom_cmd=["gh", "auth", "login", "-h", "github.com", "-p", "https", "-w"])
    except RuntimeError as e: raise HTTPException(409, str(e))
    _gh["at"] = 0.0   # re-check soon
    return {"ok": True, "terminal": name}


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


# ---------------- The Gooberverse (other swarms, over iroh) ----------------
def _verse_call(fn):
    try: return fn()
    except (ValueError, RuntimeError) as e: raise HTTPException(400, str(e))


async def _verse_await(coro):
    try: return await coro
    except (ValueError, RuntimeError) as e: raise HTTPException(400, str(e))


@app.websocket("/ws/link")
async def ws_link(ws: WebSocket):
    """The goober-link daemon (in the VM) connects here. Only from inside the VM."""
    if not ws.client or ws.client.host not in ("127.0.0.1", "::1"):
        await ws.close(code=1008); return
    await verse.serve(ws)


@app.get("/api/verse")
async def api_verse():
    """This swarm's Gooberverse identity, friends (with online state), requests and pending joins."""
    return verse.state()


@app.post("/api/verse/me")
async def api_verse_me(req: VerseMeReq):
    """Set this swarm's name and colour (friends see them)."""
    _verse_call(lambda: verse.set_me(req.name, req.color)); return verse.state()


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
    replaced before sending). They accept or decline; you get the changed files back to review and apply."""
    return {"output": await _verse_await(verse.ask_help(fid, req.brief, req.files, req.whole))}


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


@app.delete("/api/verse/list/{kind}/{req_id}")
async def api_verse_dismiss(kind: str, req_id: str):
    """Remove a finished help request from the list (kind: help = for you, asks = yours)."""
    return {"output": _verse_call(lambda: verse.dismiss(kind, req_id))}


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
async def api_plaza_say(req: TextReq):
    """Post in the plaza (checked for your secrets first)."""
    await _verse_await(verse.plaza_say(req.text)); return {"ok": True}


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
