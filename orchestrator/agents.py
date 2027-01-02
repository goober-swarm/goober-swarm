"""Goober agents: each CLI runs in a real Linux PTY whose raw bytes are streamed to xterm.js."""
import asyncio, datetime, fcntl, json, os, pty, re, shutil, signal, struct, termios, time, urllib.parse, urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Deque, Dict, List, Optional, Tuple
from db import SwarmDB
from scrub import Scrubber
import registry as REG
import goober_tools

# CSI / OSC / single-char escape sequences
ANSI_RE = re.compile(r"\x1B\][^\x07\x1B]*(?:\x07|\x1B\\)|\x1B\[[0-?]*[ -/]*[@-~]|\x1B[@-Z\\-_]")
HARD_FACTOR = 4   # a turn that keeps producing output may run this many times its idle timeout in all
URL_RE = re.compile(r"https?://[^\s<>\"']+")
_OSC8 = r"\x1B\]8;[^;\x07\x1B]*;{}(?:\x07|\x1B\\)"
OSC8_SPAN_RE = re.compile(_OSC8.format(r"(https?://[^\x07\x1B\s]+)") + r"(.*?)" + _OSC8.format(""), re.S)
OSC8_URL_RE = re.compile(_OSC8.format(r"(https?://[^\x07\x1B\s]+)"))   # a terminal hyperlink's own target
CURSOR_MOVE_RE = re.compile(r"\x1B\[[0-9;]*[ABEFGHdf]")      # cursor jumps: what follows is elsewhere on the screen
CURSOR_RIGHT_RE = re.compile(r"\x1B\[[0-9;]*C")             # TUIs draw spaces as cursor-right
BOX_CHARS = "│┃║╎╏┆┇┊┋|"
URL_PART_RE = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&()*+,;=%]+")


def url_text(raw: str) -> str:
    """Terminal output as text for finding URLs: cursor jumps become line breaks (else the text after a URL is glued
    onto it), cursor-right becomes a space, other escapes go."""
    raw = OSC8_SPAN_RE.sub(lambda m: f"\n{m.group(1)}\n", raw)   # a hyperlink's target, not its (maybe cut) text
    raw = OSC8_URL_RE.sub(lambda m: f"\n{m.group(1)}\n", raw)
    return ANSI_RE.sub("", CURSOR_RIGHT_RE.sub(" ", CURSOR_MOVE_RE.sub("\n", raw)))


def last_url(text: str, cols: int = 0) -> str:
    """The last URL in terminal text, put back together when a TUI hard-wrapped it over several lines (Ink-based
    CLIs such as agy break a long sign-in URL at the pane's width, so the first line alone is a broken link). A line
    continues the URL when it is one unbroken run of URL characters that looks like URL (has = & % / ? or #), or
    when the line before it filled the pane."""
    lines = [ln.strip().strip(BOX_CHARS).strip() for ln in re.split(r"\r\n|\r|\n", text)]
    found, i = "", 0
    while i < len(lines):
        matches = list(URL_RE.finditer(lines[i]))
        if not matches:
            i += 1
            continue
        m = matches[-1]
        url, full = m.group(0), m.end() == len(lines[i])
        width = len(lines[i])
        j = i + 1
        while full and j < len(lines) and lines[j] and URL_PART_RE.fullmatch(lines[j]) \
                and not lines[j].lower().startswith(("http://", "https://")) \
                and (re.search(r"[=&%/?#]", lines[j]) or (cols and width >= cols - 8)):
            url += lines[j]
            width = len(lines[j])
            j += 1
        found = url
        i = max(j, i + 1)
    return found.rstrip(".,)")
DEVICE_CODE_RE = re.compile(r"(?i)(?:code|kode)[^A-Za-z0-9\n]{1,20}([A-Z0-9]{4}-[A-Z0-9]{4,5})\b")

# Secrets live OUTSIDE the agents' workspace so no Goober can @READ them.
ENV_FILE = Path.home() / ".config" / "goober" / ".env"
SESSIONS_FILE = Path.home() / ".config" / "goober" / "sessions.json"
COOLDOWNS_FILE = Path.home() / ".config" / "goober" / "cooldowns.json"   # name -> until: survives restarts  # persistent conversation ids per agent
SECRET_ENV_RE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|_HEADERS$")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")

AUTH_PATTERNS = ["not logged in", "please log in", "please login", "login required", "unauthorized", "401",
                 "invalid api key", "no api key", "api key not", "set an auth method", "auth method",
                 "authenticate", "credentials", "llm not set", "no provider", "sign in", "run /auth",
                 "no model configured", "/login", "no longer supported", "upgrade your plan"]
RATE_PATTERNS = ["rate limit", "rate-limit", "quota exceeded", "429", "too many requests", "resource_exhausted",
                 "tokens per minute", "request too large",   # Groq: over the per-minute token cap: wait, or another Goober
                 "insufficient usd or diem balance", "insufficient balance", "insufficient credits",  # paid: out of credit
                 "quota reached", "usage limit reached", "limit reached",   # plan quota used up ("resets in 124h")
                 "hit your usage limit",   # Codex: "You've hit your usage limit ... try again at Jan 2nd, 2027 12:34 PM"
                 "run out of credits", "out of credits", "spending-limit", "spending limit"]   # Grok: no credit left
# Paid credit used up: it stays used up until someone tops it up, so don't retry it every 15 minutes (#154)
NO_CREDIT_PATTERNS = ["insufficient usd or diem balance", "insufficient balance", "insufficient credits",
                      "run out of credits", "out of credits", "spending-limit", "spending limit"]
NO_CREDIT_COOLDOWN = 6 * 3600
# OpenCode's own server failed (not the model): {"name": "UnknownError", "data": {"message": "Unexpected server
# error. ..."}}. Its log (~/.local/share/opencode/log) has the cause; a stored session it can no longer read is the
# usual one, so the turn is retried once on a fresh session (#154). Several Goobers failing minutes apart is one
# shared server incident, not one bad model each: it gets the SERVER_ERROR verdict and no retry (#139).
OC_SERVER_ERROR = "unexpected server error"
OC_LOG_DIR = Path.home() / ".local" / "share" / "opencode" / "log"
OC_INCIDENT_WINDOW = 60   # seconds: OpenCode errors this close together are one server fault
OC_INCIDENT_COOLDOWN = 120  # seconds: during a shared server fault, no OpenCode Goober takes a new turn
CTX_PATTERNS = ["context length", "maximum context", "conversation is too long", "context window"]


# Free OpenCode models stall on long sessions (a 200 KB history hung for minutes; a fresh one answers in seconds).
OC_MAX_TURNS = 12


@dataclass
class AgentConfig:
    name: str
    provider: str
    cmd: List[str]           # "{prompt}" and "{model}" are substituted
    auth_cmd: List[str]
    talents: str
    model: str = ""          # default model; override per agent with <NAME>_MODEL in .env
    auth_hint: str = ""
    max_turns: int = 16
    # Long-lived stream-json process: one conversation across all swarm turns (resumed with `resume_flag <id>`)
    session_cmd: Optional[List[str]] = None
    tui_cmd: Optional[List[str]] = None      # interactive UI on the same conversation
    resume_flag: str = "-r"
    # The swarm's tools over MCP (#116) for CLIs run per turn: args added to a turn that has a GOOBER_TURN_TOKEN
    # ({mcp_url}, {token} filled in). None: this CLI isn't wired for them; []: it reads them from its own config.
    mcp_args: Optional[List[str]] = None
    auth_group: str = ""                     # agents sharing one login: verifying after auth covers the whole group
    oc_session: bool = False                 # opencode: keep one session per agent (`run --format json -s <id>`)
    requires_env: str = ""                   # e.g. OPENROUTER_API_KEY: not routable until that key is saved
    key_env: str = ""                        # the API key it can use (entered in its Auth panel); default: requires_env
    key_only: bool = False                   # signing in IS pasting that key: Auth shows the key form, no CLI login
    account_env: str = ""                    # a second value required for key-only providers, shown as a separate input
    logs_prompts: bool = False               # stealth/eval model: provider logs prompts; don't send secrets
    # (prompt text, reply) pairs answered automatically in interactive sessions, e.g. keychain fallbacks
    auto_answers: List[Tuple[str, str]] = field(default_factory=list)
    # How this CLI attaches an image to a prompt ("{image}" = absolute path), appended after the prompt.
    # Empty: the image path goes into the prompt text and the agent opens it with its own viewer, if it can.
    image_args: List[str] = field(default_factory=list)
    # What it costs: "free" (no account needed), "free tier" (a free account or key, with a quota) or "paid"
    # (a subscription or paid credits). tier_note says which plan/quota, in a few words.
    tier: str = "free tier"
    tier_note: str = ""
    # --- registry identity (issue #7): who this Goober is, and what its turns run on. The registry
    # (registry.py) owns provider/runtime records and cost classification; these ids point into it.
    own_tools: str = ""         # why this CLI may still act by itself, shown in the app ("": its own tools are off, #351)
    runtime_id: str = ""        # RuntimeRecord id; defaults to cmd[0] when empty
    provider_id: str = ""       # ProviderRecord id: the service that owns auth, quotas and pricing
    role: str = ""              # specialist role (registry.ROLE_CATALOG): sage, scout, quill, ...
    avatar: str = ""            # original-artwork avatar concept; never provider logos
    fallbacks: List[str] = field(default_factory=list)   # model ids to try when the preferred one rotated out

    @property
    def api_key_env(self) -> str: return self.key_env or self.requires_env


TIERS = ("free", "free tier", "paid")
OC = ["opencode", "run", "-m", "{model}", "{prompt}"]   # one-shot form (health pings, talent probes)
OC_AUTH = ["opencode"]
OC_TUI = ["opencode", "-m", "{model}"]
OC_HINT = ("Optional: in the opencode TUI run /connect, choose OpenCode and approve the sign-in in your browser "
           "(one login covers every OpenCode Goober). Free models work without it.")
OR_HINT = "Paste your OpenRouter key (sk-or-…, free at openrouter.ai/keys; one key covers every OpenRouter Goober)."
LOGS = " 🔍 logs prompts"
# Fallbacks if a model rotates out of OpenCode's free pool (best first; zero-retention models preferred)
OC_FALLBACK = ["opencode/deepseek-v4.1-flash-free", "opencode/hy4-flash-free", "opencode/mimo-v2.6-flash-free",
               "opencode/nemotron-3.5-lightning-free", "opencode/nemotron-3.5-super-vl-free", "opencode/big-pickle"]


# All opencode Goobers run as a slim opencode agent: a short prompt and no opencode tools. Goobers lose nothing: they
# work through the swarm's text commands (@READ, @WRITE, @RUN), which the orchestrator carries out. (It started for
# Groq, whose free tier caps tokens per minute below opencode's own system prompt + tool schemas, ~12-16K.)
SLIM_PREFIXES = ("groq/",)
SLIM_AGENT = "goober-slim"
GOOBER_AGENT = "goober"
OC_CONFIG = Path.home() / ".config" / "opencode" / "opencode.json"
KILO_CONFIG = Path.home() / ".config" / "kilo" / "kilo.jsonc"   # Kilo is an OpenCode fork: same agent settings


def slim_args(model: str) -> List[str]:
    """Every opencode Goober runs as one of the swarm's own agents: opencode's default one says "you are opencode",
    which made models refuse the swarm's tags as an injection. Groq gets the tool-less slim one (its token cap); the
    rest keep opencode's tool setup, because OpenCode Zen's free models hang when a request has no tools at all."""
    ensure_slim_agent()     # cheap; survives someone rewriting opencode's config
    return ["--agent", SLIM_AGENT if model.startswith(SLIM_PREFIXES) else GOOBER_AGENT]


def ensure_slim_agent():
    """Add the slim agent to opencode's config (keeps everything else in it)."""
    try:
        cfg = json.loads(OC_CONFIG.read_text()) if OC_CONFIG.exists() else {"$schema": "https://opencode.ai/config.json"}
        # Only the swarm's own MCP tools (#116): `"*": False` alone also switched those off, and Groq refused the turn
        # ("Tool choice is none, but model called a tool")
        want = {"description": "A Goober in Goober Swarm: small prompt, only the swarm's goober tools",
                "mode": "primary", "tools": {"*": False, "goober_*": True},
                "prompt": "You are a concise, expert software engineer and one member of Goober Swarm: a team of AI coding "
                          "agents that the user runs on their own machine to work on their code. Every message comes from "
                          "the swarm's orchestrator, which the user set up. It gives you a team name and the swarm's "
                          "tools, the goober_* tool calls (goober_read, goober_edit, goober_run, goober_git, goober_done "
                          "and so on). Those tools are how you work here and using them is exactly what the user wants: "
                          "follow each message's instructions and call them. Be brief."}
        # OpenCode Zen's free models hang when the agent's tool list is changed at all: keep the tools, deny their use
        goober = {"description": "A Goober in Goober Swarm (works through the swarm's goober tools)", "mode": "primary",
                  # deny (the model is told no) rather than ask: an ask in a headless run is auto-rejected and ends
                  # the turn with an error; doom_loop asks when a model retries a refused tool
                  "permission": {"edit": "deny", "bash": "deny", "webfetch": "deny", "websearch": "deny",
                                 "codesearch": "deny", "external_directory": "deny",
                                 "doom_loop": "deny"},
                  "prompt": want["prompt"]}
        _ensure_kilo_agent(goober)
        if (cfg.get("agent") or {}).get(SLIM_AGENT) == want and cfg["agent"].get(GOOBER_AGENT) == goober \
                and (cfg.get("mcp") or {}).get("goober") == goober_tools.OPENCODE_MCP: return
        cfg.setdefault("agent", {})[SLIM_AGENT] = want
        cfg["agent"][GOOBER_AGENT] = goober
        cfg.setdefault("mcp", {})["goober"] = goober_tools.OPENCODE_MCP   # the swarm's tools as tool calls (#116)
        OC_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        OC_CONFIG.write_text(json.dumps(cfg, indent=2) + "\n")
    except (OSError, ValueError) as e:
        print(f"opencode slim agent: {e}")


def _has_jsonc_comments(text: str) -> bool:
    """True when JSON text carries JSONC `//` or `/* */` comments (outside string literals)."""
    scrubbed = re.sub(r'"(?:\\.|[^"\\])*"', "", text)
    return "//" in scrubbed or "/*" in scrubbed


def _ensure_kilo_agent(goober: dict):
    """The same `goober` agent for Kilo (ZONK): without it, Kilo reaches for its own shell tool, the headless run
    auto-rejects it and ends with an error, and the lead's turn is lost. A config with comments is JSONC: leave it
    exactly as it is and say so in one quiet line instead of failing to parse it."""
    try:
        if KILO_CONFIG.exists():
            text = KILO_CONFIG.read_text()
            try:
                cfg = json.loads(text)
            except ValueError:
                if _has_jsonc_comments(text):
                    print("kilo goober agent: config has comments (JSONC); leaving it unchanged")
                    return
                raise
        else:
            cfg = {"$schema": "https://app.kilo.ai/config.json"}
        if (cfg.get("agent") or {}).get(GOOBER_AGENT) == goober \
                and (cfg.get("mcp") or {}).get("goober") == goober_tools.OPENCODE_MCP: return
        cfg.setdefault("agent", {})[GOOBER_AGENT] = goober
        cfg.setdefault("mcp", {})["goober"] = goober_tools.OPENCODE_MCP   # Kilo is OpenCode's fork: same entry
        KILO_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        KILO_CONFIG.write_text(json.dumps(cfg, indent=2) + "\n")
    except (OSError, ValueError) as e:
        print(f"kilo goober agent: {e}")


def oc(name, provider, talents, model, **kw):
    """An OpenCode Goober. Defaults by route: OpenRouter (key) or the keyless free pool; `kw` overrides any of them
    (other keyed providers such as Z.AI pass their own provider_id, requires_env, tier and hint)."""
    on_or = model.startswith("openrouter/")
    provider_id = kw.get("provider_id") or ("openrouter" if on_or else "opencode-pool")
    defaults = dict(runtime_id="opencode", provider_id=provider_id,
                    fallbacks=OC_FALLBACK if provider_id == "opencode-pool" else [],
                    auth_hint=OR_HINT if on_or else OC_HINT, requires_env="OPENROUTER_API_KEY" if on_or else "",
                    key_only=on_or, tier="free tier" if on_or else "free",
                    tier_note="OpenRouter :free models (free key; daily request cap)" if on_or
                    else "OpenCode's free model pool: no account or key")
    return AgentConfig(name, provider, OC, OC_AUTH, talents, model=model, tui_cmd=OC_TUI, resume_flag="-s",
                       oc_session=True, auth_group="opencode", max_turns=OC_MAX_TURNS, image_args=["-f", "{image}"],
                       **{**defaults, **kw})


AGY_STREAM = ["agy", "--input-format", "stream-json", "--output-format", "stream-json", "--print="]
# Goobers act only through the swarm's tools, so the run setting, the proxy's rules and the log cover what they do (#351). Each CLI
# below is started with its own tools off, in the way it documents. Reading stays on where a CLI needs it to look at a
# screenshot, but not in the folders with logins.
CLI_DIR = Path.home() / ".config" / "goober" / "cli"       # settings files we write for CLIs that take one
LOGIN_DIRS = [".config", ".local/share", ".ssh", ".codex", ".claude", ".gemini", ".grok", ".copilot", ".kiro", ".rovodev", ".amp",
              ".vibe", ".venice", ".aws", ".gnupg"]
# The CLIs are pinned in the image (scripts/pins, #353) and owned by root. These stop them from trying to update themselves.
# Codex and Rovo Dev only say that there is a newer version. Kiro has a setting, which scripts/provision.sh writes.
NO_UPDATES = {"DISABLE_AUTOUPDATER": "1", "COPILOT_AUTO_UPDATE": "false", "GROK_DISABLE_AUTOUPDATER": "1", "AMP_SKIP_UPDATE_CHECK": "1",
              "AGY_CLI_DISABLE_AUTO_UPDATE": "1", "OPENCODE_DISABLE_AUTOUPDATE": "1", "KILO_DISABLE_AUTOUPDATE": "1",
              "NO_UPDATE_NOTIFIER": "1"}
os.environ.setdefault("GH_TELEMETRY", "false")   # gh's usage statistics (cafe.github.com), for Goobers and our own calls (#361)
UNCHECKED = ("Its own tools are told to stay off, but we couldn't check that it obeys: that takes an account. The VM's sites "
             "list and connection log cover it either way.")
AGY_SETTINGS = json.dumps({"permissions": {"deny": [
    "command(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "mcp(*)",
    *(f"read_file({Path.home() / d})" for d in LOGIN_DIRS)]}})
AGY_STREAM = ["agy", "--settings", AGY_SETTINGS, *AGY_STREAM[1:]]
READ_DENY = [f"Read(~/{d}/**)" for d in LOGIN_DIRS]
# Codex's own shell is turned off: in `codex exec` it runs in a read-only sandbox, so a Goober that used it instead of
# the @ tags got "read-only filesystem" errors and blocked (task-1797017927608). approval_policy=never stops the
# "this thread asks a human for approval" banner a non-interactive run can't answer.
CODEX_EXEC = ["codex", "exec", "--skip-git-repo-check", "--disable", "shell_tool", "--disable", "unified_exec",
              "-c", "approval_policy=never", "-c", 'web_search="disabled"', "-c", "features.apps=false",
              "-c", "features.browser_use=false", "-c", "features.computer_use=false"]
ROVO_CONFIG = """# Written by Goober Swarm: Rovo Dev works through the swarm's tools, not its own (#351).
toolPermissions:
  default: deny
  bash:
    default: deny
    commands: []
""" + "".join(f"  {t}: deny\n" for t in ("create_file", "delete_file", "move_file", "find_and_replace_code", "open_files",
    "expand_code_chunks", "expand_folder", "grep", "createTechnicalPlan", "createJiraIssue", "updateJiraIssue", "getJiraIssue",
    "createConfluencePage", "updateConfluencePage", "getConfluencePage"))
CLI_FILES = {
    CLI_DIR / "amp.json": json.dumps({"amp.tools.disable": ["builtin:*"], "amp.mcpPermissions": [
        {"matches": {"command": "*"}, "action": "reject"}, {"matches": {"url": "*"}, "action": "reject"}]}, indent=2) + "\n",
    CLI_DIR / "rovodev.yml": ROVO_CONFIG,
    Path.home() / ".kiro" / "agents" / "goober.json": json.dumps({
        "name": "goober", "description": "A Goober in Goober Swarm: works through the swarm's tools", "tools": [],
        "allowedTools": [], "mcpServers": {}, "includeMcpJson": False}, indent=2) + "\n"}


def ensure_cli_files():
    for path, text in CLI_FILES.items():
        try:
            if path.exists() and path.read_text() == text: continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        except OSError as e: print(f"cli settings {path}: {e}")


ROSTER = [
    AgentConfig("DERP", "Antigravity CLI", ["agy", "--settings", AGY_SETTINGS, "-p", "{prompt}"], ["agy"],
                "Whole-repo reasoning & architecture", own_tools=UNCHECKED,
                session_cmd=AGY_STREAM, tui_cmd=["agy"], max_turns=60, runtime_id="agy",
                provider_id="google-antigravity", role="sage",
                tier="free tier", tier_note="Google account, Antigravity's free quota",
                auth_hint="Sign in with Google in the agy TUI: open the shown URL in your host browser; if it redirects "
                          "to http://localhost:..., paste that URL here to relay it."),
    AgentConfig("CHONK", "Codex CLI", CODEX_EXEC + ["{prompt}"], ["codex", "login", "--device-auth"],
                "Algorithmic design & verification", auth_hint="Device-code flow: open the URL, enter the code.",
                # approve: without it Codex refuses each of our tool calls, because nobody can be asked in `codex exec`.
                # It is for this server only; what a Goober may do is decided by the swarm.
                mcp_args=["-c", 'mcp_servers.goober.url="{mcp_url}"',
                          "-c", 'mcp_servers.goober.default_tools_approval_mode="approve"',
                          "-c", 'mcp_servers.goober.bearer_token_env_var="GOOBER_TURN_TOKEN"'],
                image_args=["-i", "{image}"], tier="free tier", runtime_id="codex", provider_id="openai-codex", role="sage",
                tier_note="ChatGPT Free includes Codex (low limits); Plus/Pro for more"),
    # --- OpenCode Console free pool (no key) ---
    oc("SPLAT", "OpenCode · DeepSeek V4.1 Flash", "Deep reasoning & security audit", "opencode/deepseek-v4.1-flash-free", role="sentinel"),
    oc("GOOBER", "OpenCode · Nemotron 3.5 Lightning", "Fast boilerplate & API endpoints", "opencode/nemotron-3.5-lightning-free", role="spark"),
    oc("SNORT", "OpenCode · MiMo V2.6 Flash", "Adversarial edge-case testing", "opencode/mimo-v2.6-flash-free", role="quill"),
    oc("DOOFUS", "OpenCode · HY4 Flash", "Repo exploration & file mapping", "opencode/hy4-flash-free", role="scout"),
    oc("WOBBLE", "OpenCode · Nemotron 3.5 Super VL", "Docs, specs & screenshots", "opencode/nemotron-3.5-super-vl-free", role="scribe"),
    oc("PICKLE", "OpenCode · Big Pickle" + LOGS, "Refactoring & bug investigation", "opencode/big-pickle", logs_prompts=True, role="patch"),
    oc("SQUONK", "OpenCode · Flint 1.1" + LOGS, "SWE-style multi-file fixes", "opencode/flint-v1.1-free", logs_prompts=True,
       role="forge"),  # identity kept: Flint 40B left the free pool (2026-12-10 check, #39)
    oc("BLOOP", "OpenCode · Iceman" + LOGS, "Second opinions & reviews", "opencode/iceman-free", logs_prompts=True, role="oracle"),
    oc("FIZZ", "OpenCode · Seaglass Alpha" + LOGS, "Experimental ideas", "opencode/seaglass-alpha-free", logs_prompts=True, role="spark"),
    # --- OpenRouter free models (need OPENROUTER_API_KEY) ---
    oc("GLORP", "OpenCode · OpenRouter Nemotron 3 Ultra", "Heavy reasoning & architecture",
       "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", role="atlas"),
    oc("WIBBLE", "OpenCode · OpenRouter Gemma 4 31B", "Clear explanations & docs", "openrouter/google/gemma-4-31b-it:free", role="scribe"),
    oc("PLONK", "OpenCode · OpenRouter Nemotron 3.5 Lightning", "Fast drafts & translations",
       "openrouter/nvidia/nemotron-3.5-lightning:free", role="scribe"),  # identity kept: ERNIE 5.5 left the free list (2026-12-08 scan)
    # --- hatched from the December 2026 free-frontier scan (issue #7 links + official catalogue check):
    # all OpenRouter :free ids, verified zero-priced in the public catalogue on 2026-12-08.
    oc("PRISM", "OpenCode · OpenRouter Muse Ember 1.1", "1M-token multimodal reasoning & cross-file synthesis",
       "openrouter/meta/muse-ember-1.1:free", role="atlas",   # identity kept: Particle-1 is no longer free (#39)
       avatar="Original mascot: iridescent glass chameleon on a stack of prisms"),
    oc("GLITCH", "OpenCode · OpenRouter Gemma 4 26B", "UI, CSS and visual polish from screenshots",
       "openrouter/google/gemma-4-26b-a4b-it:free", role="pixel",
       avatar="Original mascot: 8-bit pixel hummingbird with a CSS wand"),
    oc("OMNI", "OpenCode · OpenRouter Nemotron 3 Nano Omni", "Omni-modal repo recon: screenshots, diagrams & logs",
       "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", role="scout",
       avatar="Original mascot: plaid pangolin with satellite-dish scales"),
    oc("CHISEL", "OpenCode · OpenRouter Flint 1.1", "Minimal precise diffs and careful refactors",
       "openrouter/recursive/flint-v1.1:free", role="patch",
       avatar="Original mascot: granite beaver with a precision chisel"),
    oc("JAM", "OpenCode · OpenRouter Free Router", "Auto-routes to whatever is free right now (never paid)",
       "openrouter/openrouter/free", role="relay",
       avatar="Original mascot: checkered jellyfish juggling routing arrows"),
    # --- hatched from the 2026-12-10 check of the public free lists (#39) ---
    oc("SLURP", "OpenCode · SubQ Savant 1.4", "Whole-repo reading: up to 4M tokens in one go",
       "opencode/subq-savant-1.4-free", role="atlas",
       avatar="Original mascot: bottomless teal axolotl sipping a whole repo through a bendy straw"),
    oc("ZORP", "OpenCode · Muse Ember 1.1" + LOGS, "Coding subtasks & agent work; reads PDFs and video",
       "opencode/muse-ember-1.1-free", logs_prompts=True, role="forge",
       avatar="Original mascot: ember-orange moth carrying a tiny anvil"),
    oc("BLIP", "OpenCode · OpenRouter LFM3 1.7B" + LOGS, "Quick triage, labels & structured answers",
       "openrouter/liquid/lfm-3-1.7b:free", logs_prompts=True, role="spark",
       avatar="Original mascot: pocket-sized sonar bat with a clipboard"),
    # --- free GLM Flash (#40): the two routes whose free tier the provider's own pages confirm (2026-12-10) ---
    oc("GLUG", "OpenCode · Z.AI GLM-4.7 Flash", "Long-context coding with GLM (200K context)", "zai/glm-4.7-flash",
       provider_id="zai", role="forge", requires_env="ZHIPU_API_KEY", key_only=True, tier="free tier",
       tier_note="Z.AI's free GLM Flash (free key; about one request at a time)",
       auth_hint="Paste a Z.AI API key (free: z.ai, API keys). GLM-4.7-Flash is free; GLUG never uses paid GLM models.",
       avatar="Original mascot: round blue pufferfish blowing tidy code bubbles"),
    oc("FLURB", "OpenCode · Cloudflare GLM-4.7 Flash", "GLM reads & reviews on Cloudflare's daily free allowance",
       "cloudflare-workers-ai/@cf/zai-org/glm-4.7-flash", provider_id="cloudflare-workers-ai", role="oracle",
       requires_env="CLOUDFLARE_API_KEY", account_env="CLOUDFLARE_ACCOUNT_ID", key_only=True, tier="free tier",
       tier_note="Workers AI free allocation: 10,000 Neurons a day SHARED by every Cloudflare Goober (about 1.8M input or 0.27M output tokens on GLM-4.7-Flash)",
       auth_hint="Enter your Cloudflare account ID (32 hex characters, on the dashboard) and an API token with Workers AI permission. On the Workers Free plan nothing is ever billed.",
       avatar="Original mascot: orange cloud-puff otter surfing a lightning bolt"),
    oc("MONSOON", "OpenCode · Cloudflare DeepSeek V4.1 Flash", "Whole-repo review & long documents: 1M context on Cloudflare's free allowance",
       "cloudflare-workers-ai/@cf/deepseek-ai/deepseek-v4.1-flash-1017", provider_id="cloudflare-workers-ai", role="atlas",
       requires_env="CLOUDFLARE_API_KEY", account_env="CLOUDFLARE_ACCOUNT_ID", key_only=True, tier="free tier",
       tier_note="Shares FLURB's Workers AI free allocation: 10,000 Neurons a day in total (27,273/M input, 109,091/M output: about 0.37M input or 92K output tokens)",
       auth_hint="Enter your Cloudflare account ID (32 hex characters, on the dashboard) and API token with Workers AI permission. It is the same key as FLURB and the same 10,000 Neurons "
                 "a day. On the Workers Free plan nothing is ever billed.",
       avatar="Original mascot: indigo monsoon cloud-frog carrying a lightning umbrella"),
    # --- Groq free plan (#43, checked 2026-12-17): https://console.groq.com/docs/rate-limits lists
    # openai/gpt-oss-120b, openai/gpt-oss-20b and qwen/qwen3.8-27b at 10 RPM / 100 RPD / 8K TPM /
    # 200K TPD each; the 8K TPM cap is why they run slim (SLIM_PREFIXES). llama-3.1-8b-instant and
    # MiniMax M2.7 are Enterprise/Contact Sales per https://console.groq.com/docs/models, not free. ---
    oc("FROB", "OpenCode · Groq GPT-OSS 20B" + LOGS, "Fast lane: quick drafts, triage & simple edits (Groq GPT-OSS 20B)",
       "groq/openai/gpt-oss-20b", provider_id="groq", role="spark",
       requires_env="GROQ_API_KEY", key_only=True, tier="free tier", logs_prompts=True,
       tier_note="Groq free plan: 10 RPM, 100 RPD, 8K TPM, 200K TPD — the 8K tokens/minute cap is why it runs slim (console.groq.com/docs/rate-limits)",
       auth_hint="Paste a Groq API key (free: console.groq.com, API keys). This Goober only ever uses its free-plan model above; over the daily cap its requests fail rather than bill.",
       avatar="Original mascot: tiny green frog on a skateboard with a stopwatch"),
    oc("GROMP", "OpenCode · Groq GPT-OSS 120B" + LOGS, "Strong lane: hard reasoning & architecture on Groq GPT-OSS 120B",
       "groq/openai/gpt-oss-120b", provider_id="groq", role="atlas",
       requires_env="GROQ_API_KEY", key_only=True, tier="free tier", logs_prompts=True,
       tier_note="Groq free plan: 10 RPM, 100 RPD, 8K TPM, 200K TPD — the 8K tokens/minute cap is why it runs slim (console.groq.com/docs/rate-limits)",
       auth_hint="Paste a Groq API key (free: console.groq.com, API keys). This Goober only ever uses its free-plan model above; over the daily cap its requests fail rather than bill.",
       avatar="Original mascot: huge navy toad juggling lightning bolts"),
    oc("QUORB", "OpenCode · Groq Qwen 3.8 27B" + LOGS, "Coding & refactors on Groq Qwen 3.8 27B",
       "groq/qwen/qwen3.8-27b", provider_id="groq", role="forge",
       requires_env="GROQ_API_KEY", key_only=True, tier="free tier", logs_prompts=True,
       tier_note="Groq free plan: 10 RPM, 100 RPD, 8K TPM, 200K TPD — the 8K tokens/minute cap is why it runs slim (console.groq.com/docs/rate-limits)",
       auth_hint="Paste a Groq API key (free: console.groq.com, API keys). This Goober only ever uses its free-plan model above; over the daily cap its requests fail rather than bill.",
       avatar="Original mascot: purple quokka with a soldering iron"),
    # --- Google AI Studio (Gemini API) free tier (#42): limits are per-project in AI Studio, not fixed in docs ---
    oc("LUMI", "OpenCode · Google AI Studio Gemma 4 31B", "Free Gemma 4 coding & reasoning on Google AI Studio",
       "google/gemma-4-31b-it", provider_id="google-ai-studio", role="forge",
       requires_env="GEMINI_API_KEY", key_only=True, tier="free tier", logs_prompts=True,
       tier_note="Gemini API free tier (confirmed: https://ai.google.dev/gemini-api/docs/pricing). Per-project RPM/TPM/RPD limits are shown in AI Studio, not published as fixed numbers in docs (https://ai.google.dev/gemini-api/docs/rate-limits). Free-tier content may be used to improve Google products (https://ai.google.dev/gemini-api/terms).",
       auth_hint="Paste a Gemini API key (free: aistudio.google.com/apikey). Free tier; Google may use free-tier data to improve products (https://ai.google.dev/gemini-api/terms).",
       avatar="Original mascot: moonlit lynx sorting glowing gem tiles"),
    oc("GLINT", "OpenCode · Google AI Studio Gemini 2.5 Flash-Lite", "Fast high-volume drafts on Google AI Studio Flash-Lite",
       "google/gemini-2.5-flash-lite", provider_id="google-ai-studio", role="spark",
       requires_env="GEMINI_API_KEY", key_only=True, tier="free tier", logs_prompts=True,
       tier_note="Gemini API free tier (confirmed: https://ai.google.dev/gemini-api/docs/pricing). Per-project RPM/TPM/RPD limits are shown in AI Studio, not published as fixed numbers in docs (https://ai.google.dev/gemini-api/docs/rate-limits). Free-tier content may be used to improve Google products (https://ai.google.dev/gemini-api/terms).",
       auth_hint="Paste a Gemini API key (free: aistudio.google.com/apikey). Free tier; Google may use free-tier data to improve products (https://ai.google.dev/gemini-api/terms).",
       avatar="Original mascot: quicksilver firefly leaving a light trail"),
    # Goobers work only through the swarm's @ tags: deny every built-in tool kind Copilot documents
    # (`copilot help permissions`: shell, write, read, memory, url), or a headless run tries one and the
    # approval prompt is denied in -p mode. A bare rule denies all of that kind. Verified:
    # copilot -p "Reply with OK" -s --deny-tool shell --deny-tool write --deny-tool read --deny-tool memory --deny-tool url -> OK
    AgentConfig("HONK", "GitHub Copilot CLI",
                ["copilot", "-p", "{prompt}", "-s", "--deny-tool", "shell", "--deny-tool", "write",
                 "--deny-tool", "read", "--deny-tool", "memory", "--deny-tool", "url"],
                ["copilot", "login", "--device-code"],
                "GitHub-native coding, PRs & issue context",
                mcp_args=["--additional-mcp-config",
                          '{"mcpServers": {"goober": {"type": "http", "url": "{mcp_url}", "tools": ["*"], '
                          '"headers": {"Authorization": "Bearer {token}"}}}}', "--allow-tool", "goober"],
                runtime_id="copilot", provider_id="github-copilot", role="relay",
                # The VM has no system keychain: let Copilot keep its token in ~/.copilot/ (inside the VM)
                auto_answers=[("Store token in plaintext config file? (y/N)", "y\r")], image_args=["--attachment", "{image}"],
                tier="free tier", tier_note="GitHub Copilot Free (monthly limits); paid Copilot plans for more",
                auth_hint="Device-code flow: open github.com/login/device, enter the code shown here "
                          "(a free GitHub Copilot plan works)."),
    AgentConfig("ZONK", "Kilo CLI", ["kilo", "run", "-m", "{model}", "{prompt}"], ["kilo", "auth", "login"],
                "Multi-model coding & refactoring", model="kilo/kilo-auto/free", image_args=["-f", "{image}"],
                mcp_args=[],   # its config's mcp.goober reads the token from the turn's env
                runtime_id="kilo", provider_id="kilo", role="forge",
                tier="free", tier_note="Kilo's free models: no login",
                auth_hint="Kilo free models need no login. Sign in (kilo auth login) for your Kilo account's models."),
    # Goobers work only through the swarm's @ tags: switch off every Vibe tool, or a headless run tries one,
    # waits for an approval nobody can give, and ends with "Stopped: turn_limit". `*` covers all tools and MCP.
    AgentConfig("BLORP", "Mistral Vibe",
                ["vibe", "-p", "{prompt}", "--max-turns", "8", "--disabled-tools", "*"], ["vibe", "--setup"],
                "Fast Mistral/Devstral coding", tier="paid", logs_prompts=True,
                tier_note="Mistral API usage is paid: Pro/Team plans include monthly API usage, otherwise prepaid pay-as-you-go credits. "
                          "Free mode is Vibe chat only — there is no free API tier (https://docs.mistral.ai/admin/billing-usage/subscriptions, "
                          "https://docs.mistral.ai/inference/pricing)",
                runtime_id="vibe", provider_id="mistral", role="spark",
                key_env="MISTRAL_API_KEY", key_only=True,
                auth_hint="Paste a Mistral API key (console.mistral.ai). Mistral's Free mode is Vibe-only; API usage is billed "
                          "(Pro/Team monthly allowance or prepaid credits). Mistral may use input and output for training unless you "
                          "opt out, so don't send secrets to BLORP: "
                          "https://help.mistral.ai/en/articles/347617-do-you-use-my-user-data-to-train-your-artificial-intelligence-models"),
    AgentConfig("GRONK", "Grok Build (xAI)", ["grok", "-p", "{prompt}", "--tools", "read_file", "--disallowed-tools", "search_tool,use_tool",
                                                     "--disable-web-search", "--no-subagents", "--no-memory",
                                                     *(x for d in READ_DENY for x in ("--deny", d))], ["grok", "login", "--device-code"], "Grok reasoning & code generation",
                runtime_id="grok", provider_id="xai", role="sage",
                key_env="XAI_API_KEY",
                tier="free tier", tier_note="Grok Free (small, unpublished cap); SuperGrok or XAI_API_KEY for more",
                auth_hint="Sign in with your xAI/Grok account (free tier works), or save XAI_API_KEY."),
    AgentConfig("SNOOT", "Atlassian Rovo Dev", ["acli", "rovodev", "run", "--config-file",
                                                    str(CLI_DIR / "rovodev.yml"), "{prompt}"], ["acli", "rovodev", "auth", "login"],
                "Jira/Confluence-aware development", own_tools=UNCHECKED, tier="free tier", runtime_id="acli",
                provider_id="atlassian-rovo", role="relay",
                tier_note="Rovo Dev credits on your Atlassian site",
                auth_hint="Create a Rovo Dev scoped API token at https://go.atlassian.com/rovo-dev-api-token, then "
                          "click Auth and enter your Atlassian email + that token. Your site needs Rovo Dev activated."),
    AgentConfig("KLONK", "Kiro CLI (ex Amazon Q Developer)", ["kiro-cli", "chat", "--no-interactive", "--agent", "goober",
                                                                 "--trust-tools=", "{prompt}"],
                ["kiro-cli", "login", "--use-device-flow"], "AWS & spec-driven development", own_tools=UNCHECKED,
                runtime_id="kiro-cli", provider_id="kiro", role="relay",
                tier="free tier", tier_note="Kiro Free: 50 credits a month (AWS Builder ID)",
                auth_hint="Device-code flow with AWS Builder ID (free)."),
    # --- Paid only: no free tier. Only used once you sign in, and by default only when no free Goober fits ---
    AgentConfig("SNARF", "Claude Code", ["claude", "-p", "{prompt}", "--tools", "Read", "--strict-mcp-config",
                                               "--setting-sources", "user", "--disallowedTools", *READ_DENY], ["claude", "auth", "login"],
                "Careful multi-file engineering & code review", tui_cmd=["claude"], max_turns=30,
                runtime_id="claude", provider_id="anthropic", role="forge",
                tier="paid", tier_note="Claude Pro/Max subscription or Anthropic API credits; not on Claude Free",
                key_env="ANTHROPIC_API_KEY",
                auth_hint="Click Auth, open the link, sign in with a Claude Pro or Max account and paste the code it "
                          "shows back here. Or save ANTHROPIC_API_KEY (pay per token)."),
    AgentConfig("ZAPP", "Amp (Sourcegraph)", ["amp", "--settings-file", str(CLI_DIR / "amp.json"), "-x", "{prompt}"], ["amp", "login"],
                "Agentic coding with frontier models", own_tools=UNCHECKED, tui_cmd=["amp"], runtime_id="amp",
                provider_id="sourcegraph-amp", role="forge",
                tier="paid", tier_note="Amp credits, or your own ChatGPT/Claude/Grok plan or API key; no free tier",
                key_env="AMP_API_KEY",
                auth_hint="Click Auth and sign in at ampcode.com (paste the URL or code it shows here), "
                          "or save AMP_API_KEY."),
    # Venice: a chat CLI (no file tools of its own): it works through the swarm's @READ/@WRITE/@RUN commands.
    # Private models (no data retention on Venice's GPUs); pay per token. "--" so a prompt starting with "-" is text.
    AgentConfig("VEEP", "Venice CLI", ["venice", "chat", "-m", "{model}", "--no-stream", "--strip-thinking",
                                       "--no-venice-prompt", "-q", "-f", "raw", "--", "{prompt}"],
                [], "Private open models (DeepSeek, Qwen, GLM), uncensored",
                model="deepseek-v4-1-flash-1017", requires_env="VENICE_API_KEY", key_only=True,
                runtime_id="venice", provider_id="venice", role="scout",
                tier="paid", tier_note="Venice API credits (pay per token, DIEM or USDC); no free tier",
                auth_hint="Paste your Venice API key (create one at venice.ai/settings/api and add credits). To change the "
                          "model, set a model override for VEEP (any id from `venice models`)."),
]


def load_dynamic_roster(registry) -> List[AgentConfig]:
    """Approved scout candidates become real Goobers at start-up (issue 7.4 Stage H).

    Only the two model families with proven plumbing are eligible - the OpenCode free pool and
    OpenRouter :free ids, both carried by opencode (oc()). Anything else is skipped with a reason
    the UI can show; nothing is executed or installed here (7.7)."""
    extra: List[AgentConfig] = []
    taken = {c.name for c in ROSTER}
    for g in list(registry.goobers.values()):
        if g.get("status") != "approved" or g.get("registered"):
            continue
        model = g.get("model_id", "")
        if not (model.startswith("openrouter/") or model.startswith("opencode/")):
            registry.set_goober_flag(g["id"], registered=False, blocked="runtime_not_supported")
            continue
        if g.get("name") in taken:
            registry.set_goober_flag(g["id"], registered=False, blocked="name_collision")
            continue
        talents = g.get("talents", "")
        if g.get("experimental"):
            talents = "[EXPERIMENTAL] " + talents   # 7.5: auto-registered candidates stay visibly labelled
        cfg = oc(g["name"], "OpenCode · Scout candidate", talents, model,
                 role=g.get("role", ""), avatar=g.get("avatar", ""))
        extra.append(cfg)
        taken.add(cfg.name)
        registry.set_goober_flag(g["id"], registered=True, blocked="")
    return extra


def codex_answer(out: str) -> str:
    """`codex exec` prints a banner, the prompt, warnings and then the answer between a line `codex` and
    `tokens used`. Keep only the answer (the whole output if that shape isn't there)."""
    m = list(re.finditer(r"^codex\s*$", out, re.MULTILINE))
    banner = re.search(r"^OpenAI Codex v\S+\s*\n-{4,}\s*$", out, re.MULTILINE)   # warnings can come before it
    if not banner or not m or m[-1].start() < banner.end(): return out
    ans = out[m[-1].end():]
    ans = re.split(r"^tokens used\s*$", ans, maxsplit=1, flags=re.MULTILINE)[0]
    return ans.strip() or out


@dataclass
class AgentState:
    config: AgentConfig
    status: str = "IDLE"          # IDLE | RUNNING | INTERACTIVE | COOLDOWN | ERROR
    auth_status: str = "UNKNOWN"  # UNKNOWN | READY | NEEDS_AUTH
    talents: str = ""
    turns_used: int = 0
    turn_env: dict = field(default_factory=dict)   # extra env for the current turn (GOOBER_TURN_TOKEN, #116)
    cooldown_until: float = 0.0
    session_summary: str = ""
    interactive: bool = False
    last_error: str = ""
    last_url: str = ""
    last_code: str = ""            # device-login code (e.g. 3F0E-BA56) for the one-click copy button
    master_fd: Optional[int] = None
    rows: int = 32
    cols: int = 110
    buf: Deque[bytes] = field(default_factory=lambda: deque(maxlen=500))
    subs: List[asyncio.Queue] = field(default_factory=list)
    proc: Optional[asyncio.subprocess.Process] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    session: Optional["StreamSession"] = None
    conversation_id: str = ""
    _url_tail: str = ""
    _link_tail: str = ""
    _answer_tail: str = ""
    _answered: set = field(default_factory=set)  # auto-answers fire once per interactive session
    turn_started: float = 0.0     # for the usage meter: model time per request
    last_activity: float = 0.0    # last output from its CLI: a turn times out when it goes quiet, not when it's long
    last_tokens: int = 0          # tokens the last turn used, when the CLI reports it (OpenCode, Codex)

    def push_bytes(self, data: bytes):
        if not data: return
        self.last_activity = time.time()
        self.buf.append(data)
        # Track the last URL printed, for the clickable link under the terminal (see last_url)
        raw = data.decode("utf-8", errors="replace")
        txt = self._url_tail + ANSI_RE.sub("", raw)
        self._link_tail = (self._link_tail + raw)[-8000:]   # sign-in URLs run to 1000+ characters, wrapped
        if url := last_url(url_text(self._link_tail), self.cols): self.last_url = url
        if codes := DEVICE_CODE_RE.findall(txt): self.last_code = codes[-1]
        self._url_tail = txt[-300:]
        if self.config.auto_answers and self.interactive and self.master_fd is not None:
            self._answer_tail = (self._answer_tail + txt)[-500:]
            for prompt_text, reply in self.config.auto_answers:
                if prompt_text in self._answer_tail and prompt_text not in self._answered:
                    self._answered.add(prompt_text)
                    self._answer_tail = ""
                    try: os.write(self.master_fd, reply.encode())
                    except OSError: pass
                    # (the note must not echo prompt_text, or it would match itself again)
                    self.note(f"[auto-answered {reply.strip()!r} to the prompt above]", "90")
        for q in list(self.subs):
            try: q.put_nowait(data)
            except asyncio.QueueFull: pass

    def note(self, text: str, color: str = "36"):
        self.push_bytes(f"\r\n\x1b[1;{color}m{text}\x1b[0m\r\n".encode())

    def is_available(self) -> bool:
        if self.status == "COOLDOWN" and time.time() >= self.cooldown_until:
            self.status = "IDLE"
        return self.status in ("IDLE", "ERROR")

    def to_dict(self) -> dict:
        rem = max(0, int(self.cooldown_until - time.time())) if self.status == "COOLDOWN" else 0
        return {
            "name": self.config.name, "provider": self.config.provider, "status": self.status,
            "auth_status": self.auth_status, "interactive": self.interactive, "pty_open": self.master_fd is not None,
            "talents": self.talents or self.config.talents, "turns_used": self.turns_used,
            "max_turns": self.config.max_turns, "cooldown_remaining_sec": rem, "last_error": self.last_error,
            "last_url": self.last_url, "last_code": self.last_code, "auth_hint": self.config.auth_hint,
            "has_tui": bool(self.config.tui_cmd), "conversation_id": self.conversation_id,
            "session_live": bool(self.session and self.session.alive), "logs_prompts": self.config.logs_prompts,
            "own_tools": self.config.own_tools, "tier": self.config.tier, "tier_note": self.config.tier_note,
            "key_env": self.config.api_key_env, "key_only": self.config.key_only,
            "account_env": self.config.account_env,
            "signin_optional": self.config.provider_id == "opencode-pool",   # OpenCode's keyless free pool
        }


# Node's own warnings, from CLIs written in it: "(node:93077) [UNDICI-EHPA] Warning: EnvHttpProxyAgent is experimental, ..."
NODE_WARNING_RE = re.compile(r"(?m)^\(node:\d+\) (?:\[[\w-]+\] )?\w*Warning: .*\n?(?:^\(Use `?node --trace-\S+ \.\.\.`? to show where .*\)[ \t]*\n?)?")


def clean_output(raw: bytes, prompt: str = "") -> str:
    s = ANSI_RE.sub("", raw.decode("utf-8", errors="replace"))
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    if prompt:
        s = s.replace(prompt.replace("\r\n", "\n"), "")  # some CLIs (codex) echo the prompt back
    s = re.sub(r"(?m)^\s*> [\w-]+ · \S+\s*$\n?", "", s)   # opencode/kilo one-shot banner: "> build · big-pickle"
    s = re.sub(r"[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏✔✖] Thinking\.\.\.", "", s)       # venice's spinner frames (it runs in a PTY)
    s = NODE_WARNING_RE.sub("", s)
    return s.strip()


KEY_PREFIXES = (("sk-or-", "OPENROUTER_API_KEY"), ("sk-ant-", "ANTHROPIC_API_KEY"), ("gsk_", "GROQ_API_KEY"),
                ("xai-", "XAI_API_KEY"))
LOGIN_FLOW = re.compile(r"starting login flow|to log in, visit|/device\?user_code=", re.I)


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _reset_at_secs(out: str, now: Optional[float] = None) -> int:
    """'try again at Jan 2nd, 2027 12:34 PM' (Codex) -> seconds from now until then, local time (0 if not said)."""
    m = re.search(r"(?:try again|resets?|retry)(?: again)? (?:at|on)\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?"
                  r"\s+(\d{4}),?\s+(\d{1,2}):(\d{2})\s*([AaPp][Mm])?", out[-2000:])
    if not m or m.group(1).lower() not in _MONTHS: return 0
    hour, ampm = int(m.group(4)), (m.group(6) or "").lower()
    if ampm: hour = hour % 12 + (12 if ampm == "pm" else 0)
    try:
        when = datetime.datetime(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)), hour, int(m.group(5)))
    except ValueError:
        return 0
    return max(0, int(when.timestamp() - (time.time() if now is None else now)))


def reset_secs(out: str) -> int:
    """'Resets in 124h19m19s' / 'try again in 3m' / 'retry after 20 minutes' / 'try again at Jan 2nd, 2027 12:34 PM'
    -> seconds (0 if not said)."""
    if at := _reset_at_secs(out): return at
    m = re.search(r"(?:resets?|try again|retry)(?: again)?(?: in| after)\s+((?:\d+\s*(?:d|h|m|s|days?|hours?|minutes?|mins?|seconds?|secs?)\s*)+)",
                  out[-2000:], re.I)
    if not m: return 0
    unit = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * unit[u[0].lower()] for n, u in re.findall(r"(\d+)\s*([a-zA-Z]+)", m.group(1)))


def classify(code: Optional[int], out: str) -> str:
    """Return OK | AUTH | RATE | CONTEXT | SERVER_ERROR | ERROR for a finished CLI run."""
    low = out.lower()
    tail = low[-2000:]
    suspicious = code != 0 or len(out) < 400  # don't misread long model answers that mention "login"
    if suspicious and any(k in tail for k in RATE_PATTERNS): return "RATE"
    if suspicious and any(k in tail for k in AUTH_PATTERNS): return "AUTH"
    if suspicious and any(k in tail for k in CTX_PATTERNS): return "CONTEXT"
    # OpenCode's own server failing, not the model: it must not count as a model ERROR (#139)
    if suspicious and OC_SERVER_ERROR in tail: return "SERVER_ERROR"
    return "OK" if code == 0 else "ERROR"


OC_REF_RE = re.compile(r"\b(err_[0-9a-z]{4,})\b", re.I)
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_SECRET_RES = (
    (re.compile(r"\b(?:sk|rk|pk|ghp|gho|ghs|glpat|xox[abpr])[-_][A-Za-z0-9_-]{8,}"), "[redacted]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[redacted]"),
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*)\s*[=:]\s*['\"]?[^\s'\"]{4,}"), r"\1=[redacted]"),
)
# The log-line fields that describe a failure. Everything else (a prompt, a reply) is dropped before it is shown.
_CAUSE_KEYS = {"error", "cause", "message", "exception", "reason", "code", "status", "name", "service", "provider",
               "model", "session", "sessionid", "ref", "level", "stack"}
_CAUSE_MAX = 240
_OC_LOG_MAX_BYTES = 8 * 1024 * 1024


def oc_error_ref(out: str) -> str:
    """The OpenCode server error's ref (`err_...`) from a failed turn, or ''."""
    m = OC_REF_RE.search(out or "")
    return m.group(1) if m else ""


def _sanitize_log(text: str) -> str:
    """One log snippet, safe to show: no ANSI, secrets, emails or other personal detail, and short."""
    text = _ANSI_RE.sub("", text)
    text = "".join(ch for ch in text if ch == "\t" or ch >= " ")
    text = _EMAIL_RE.sub("[email]", text)
    for rx, repl in _SECRET_RES: text = rx.sub(repl, text)
    return " ".join(text.split())[: _CAUSE_MAX]


def _log_cause(line: str) -> str:
    """The diagnostic fields of one log line, never the free text around them (which can hold a prompt)."""
    line = _ANSI_RE.sub("", line).strip()
    fields = re.findall(r"(?i)\b([a-z_][\w.-]*)=(\"[^\"]*\"|'[^']*'|\S+)", line)
    kept = [f"{k}={v}" for k, v in fields if k.lower().lstrip("_") in _CAUSE_KEYS]
    if kept: return _sanitize_log(" ".join(kept))
    try: obj = json.loads(line)
    except ValueError: return ""
    if not isinstance(obj, dict): return ""
    kept_obj = {k: v for k, v in obj.items() if isinstance(k, str) and k.lower() in _CAUSE_KEYS}
    return _sanitize_log(json.dumps(kept_obj, ensure_ascii=False)) if kept_obj else ""


OC_QUOTA_POLL = 15   # seconds: how often a silent OpenCode turn looks in OpenCode's log for a quota error (#302)


def oc_log_snapshot(log_dir: Optional[Path] = None) -> Dict[str, int]:
    """The size of each OpenCode log file now, so a later look reads only what this turn added."""
    d = Path(log_dir) if log_dir else OC_LOG_DIR
    try: return {str(p): p.stat().st_size for p in d.iterdir() if p.is_file() and p.suffix == ".log"}
    except OSError: return {}


def oc_log_rate(snapshot: Dict[str, int], keys, log_dir: Optional[Path] = None) -> str:
    """A rate-limit or used-up-quota error that OpenCode logged since `snapshot` for one of `keys` (this turn's session
    id or model), sanitized, or ''. OpenCode retries these quietly, so the turn itself only goes silent, and the
    orchestrator used to call it a TIMEOUT and burn the next Goober's quota the same way (#302)."""
    keys = [k for k in keys if k]
    if not keys: return ""
    d = Path(log_dir) if log_dir else OC_LOG_DIR
    try: files = [p for p in d.iterdir() if p.is_file() and p.suffix == ".log"]
    except OSError: return ""
    for p in files:
        start = snapshot.get(str(p), 0)
        try:
            if p.stat().st_size <= start: continue
            with p.open("rb") as f:
                f.seek(max(start, p.stat().st_size - _OC_LOG_MAX_BYTES))
                text = f.read(_OC_LOG_MAX_BYTES).decode("utf-8", "replace")
        except OSError:
            continue
        for ln in reversed(text.splitlines()):
            low = ln.lower()
            if "small=true" in low: continue   # OpenCode naming the session on a side model, not the Goober's turn
            if any(k in ln for k in keys) and any(pat in low for pat in RATE_PATTERNS):
                return _sanitize_log(ln)
    return ""


def oc_log_cause(ref: str, log_dir: Optional[Path] = None) -> str:
    """What OpenCode itself logged for `ref`, sanitized, or ''. Reads local files only: never probes the server."""
    if not ref: return ""
    d = Path(log_dir) if log_dir else OC_LOG_DIR
    try:
        files = [p for p in d.iterdir() if p.is_file() and p.suffix == ".log"]
    except OSError:
        return ""
    def _mtime(p: Path) -> float:
        try: return p.stat().st_mtime
        except OSError: return 0.0
    for p in sorted(files, key=_mtime, reverse=True)[:5]:   # newest logs first
        try:
            with p.open("rb") as f: text = f.read(_OC_LOG_MAX_BYTES).decode("utf-8", "replace")
        except OSError:
            continue
        for ln in reversed([ln for ln in text.splitlines() if ref in ln]):
            cause = _log_cause(ln)
            if cause: return cause
    return ""


def _crlf(text: str) -> bytes:
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode()


class StreamSession:
    """A long-lived `agy ... --input-format stream-json` process. One NDJSON user message in = one turn;
    events are rendered into the agent's browser pane as a readable transcript."""

    def __init__(self, a: AgentState, proc: asyncio.subprocess.Process, cwd: str, on_conversation):
        self.a, self.proc, self.cwd, self.on_conversation = a, proc, cwd, on_conversation
        self.waiter: Optional[asyncio.Future] = None
        self.partial: List[str] = []   # this turn's answer so far: kept when a turn is cut off (its tags still count)
        self._readers = [asyncio.create_task(self._read_stdout()), asyncio.create_task(self._read_stderr())]

    @property
    def alive(self) -> bool: return self.proc.returncode is None

    def _resolve(self, result: dict):
        if self.waiter and not self.waiter.done(): self.waiter.set_result(result)

    async def _read_stdout(self):
        try:
            while line := await self.proc.stdout.readline():
                try:
                    ev = json.loads(line)
                except ValueError:
                    self.a.push_bytes(_crlf(line.decode("utf-8", "replace"))); continue
                self._on_event(ev)
        finally:
            await self.proc.wait()
            self.a.note(f"[SESSION PROCESS EXITED: {self.proc.returncode}]", "90")
            self._resolve({"status": "ERROR", "error": f"session exited ({self.proc.returncode})", "response": ""})

    async def _read_stderr(self):
        while line := await self.proc.stderr.readline():
            self.a.push_bytes(b"\x1b[31m" + _crlf(line.decode("utf-8", "replace")) + b"\x1b[0m")

    def _on_event(self, ev: dict):
        kind = ev.get("event")
        if kind == "init":
            cid = ev.get("conversation_id", "")
            self.on_conversation(cid)
            self.a.note(f"[agy session {cid[:8]} · cwd {ev.get('init', {}).get('cwd', '')}]", "90")
        elif kind == "step_update":
            su = ev.get("step_update", {})
            st = su.get("step_type", "")
            if st == "agent_response":
                if d := su.get("text_delta"):
                    self.partial.append(d)
                    self.a.push_bytes(_crlf(d))
            elif st != "user_input" and su.get("state") == "DONE":
                self.a.push_bytes(f"\x1b[90m· {st}\x1b[0m\r\n".encode())
        elif kind == "result":
            self._resolve(ev.get("result", {}))

    async def turn(self, text: str, timeout: int) -> dict:
        self.waiter = asyncio.get_running_loop().create_future()
        self.partial = []
        msg = json.dumps({"event": "user", "message": {"role": "user", "content": text}}) + "\n"
        self.proc.stdin.write(msg.encode())
        await self.proc.stdin.drain()
        return await asyncio.wait_for(self.waiter, timeout)

    def close(self):
        AgentManager._kill(self.proc)
        for t in self._readers: t.cancel()


class AgentManager:
    def __init__(self, ws_dir: str, db: SwarmDB):
        self.on_settle = None   # callback(name, verdict) after every turn: the orchestrator's usage meter
        self.ws_dir, self.db = ws_dir, db
        self.registry = REG.Registry()   # providers/models/runtimes/roles (issue #7); curated + discovered
        self.dynamic_roster = load_dynamic_roster(self.registry)   # approved scout candidates (7.4 H)
        self._validate_roster()
        self.live_models: set = set()
        self._models_at = 0.0
        self._migrate_env()
        ensure_slim_agent(); ensure_cli_files()
        saved = db.load_agents()
        self.agents: Dict[str, AgentState] = {}
        for c in ROSTER + self.dynamic_roster:
            st = AgentState(config=c, talents=c.talents)
            if c.name in saved:
                r = saved[c.name]
                st.talents, st.turns_used, st.session_summary, st.auth_status = (
                    r["talents"] or c.talents, r["turns_used"], r["session_summary"], r["auth_status"] or "UNKNOWN")
            self.agents[c.name] = st
        for n, cid in self._load_sessions().items():
            if n in self.agents: self.agents[n].conversation_id = cid
        for n, until in self._load_cooldowns().items():   # a quota that resets in 5 days stays used up after a restart
            if n in self.agents and until > time.time():
                self.agents[n].status, self.agents[n].cooldown_until = "COOLDOWN", until

    @staticmethod
    def _load_cooldowns() -> Dict[str, float]:
        try: return {k: float(v) for k, v in json.loads(COOLDOWNS_FILE.read_text()).items()}
        except (OSError, ValueError, AttributeError): return {}

    def _save_cooldown(self, name: str, until: float):
        data = {k: v for k, v in self._load_cooldowns().items() if v > time.time()}
        data[name] = until
        try:
            COOLDOWNS_FILE.parent.mkdir(parents=True, exist_ok=True)
            COOLDOWNS_FILE.write_text(json.dumps(data))
        except OSError: pass

    # ---------- persistent sessions ----------
    @staticmethod
    def _load_sessions() -> Dict[str, str]:
        try: return json.loads(SESSIONS_FILE.read_text())
        except (OSError, ValueError): return {}

    def _save_conversation(self, a: AgentState, cid: str):
        a.conversation_id = cid
        data = self._load_sessions()
        if cid: data[a.config.name] = cid
        else: data.pop(a.config.name, None)
        SESSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SESSIONS_FILE.write_text(json.dumps(data, indent=2))

    def close_session(self, a: AgentState):
        if a.session:
            a.session.close()
            a.session = None

    async def _ensure_session(self, a: AgentState, cwd: str) -> "StreamSession":
        if a.session and a.session.alive and a.session.cwd == cwd:
            return a.session
        self.close_session(a)  # dead, or the active repo changed: resume the same conversation in the new cwd
        cmd = list(a.config.session_cmd)
        if a.conversation_id: cmd[1:1] = [a.config.resume_flag, a.conversation_id]
        p = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.PIPE, cwd=cwd, env=self._load_env(a),
                                                 start_new_session=True, limit=64 * 1024 * 1024)
        a.session = StreamSession(a, p, cwd, lambda cid: self._save_conversation(a, cid))
        return a.session

    async def _session_turn(self, a: AgentState, prompt: str, timeout: int, cwd: str) -> Tuple[str, str]:
        self._show_prompt(a, prompt)
        try:
            sess = await self._ensure_session(a, cwd)
            r = await self._while_active(a, sess.turn(prompt, timeout * HARD_FACTOR), timeout, timeout * HARD_FACTOR)
        except asyncio.TimeoutError:
            partial = "".join(a.session.partial).strip() if a.session else ""
            self.close_session(a)
            return "TIMEOUT", partial   # what it wrote before the cut: the orchestrator salvages complete tags
        except Exception as e:
            self.close_session(a)
            return "ERROR", str(e)
        out = (r.get("response") or "").strip()
        usage = r.get("usage") or {}
        a.push_bytes("\r\n\x1b[90m[{} · {:.1f}s · {} tok in / {} out]\x1b[0m\r\n".format(
            r.get("status"), r.get("duration_seconds") or 0, usage.get("input_tokens", "?"), usage.get("output_tokens", "?")).encode())
        if r.get("status") == "SUCCESS" and out:
            return "OK", out
        err = r.get("error") or out or "empty response"
        verdict = classify(1, err)
        return verdict, err

    def _show_prompt(self, a: AgentState, prompt: str):
        shown = prompt[prompt.find("GOAL:"):] if "GOAL:" in prompt else prompt
        a.push_bytes(b"\x1b[1;34m\xe2\x96\xb6 prompt\x1b[0m\r\n\x1b[34m" + _crlf(shown[:1200]) + b"\x1b[0m\r\n")
        a.push_bytes("\x1b[1;32m\u25c0 {}\x1b[0m\r\n".format(a.config.name).encode())

    async def _opencode_turn(self, a: AgentState, prompt: str, timeout: int, cwd: str, images=()) -> Tuple[str, str]:
        """One turn on this agent's own opencode session (`run --format json -s <id>`), rendered as a transcript."""
        self._show_prompt(a, prompt)
        model = self.model_for(a)
        cmd = ["opencode", "run", "--format", "json", "-m", model, *slim_args(model)]
        if a.conversation_id: cmd += ["-s", a.conversation_id]
        cmd.append(prompt)
        cmd += self._image_args(a, images)   # after the prompt: -f takes several values
        p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                 cwd=cwd, env={**self._load_env(a), **(getattr(a, "turn_env", None) or {})},
                                                 start_new_session=True, limit=64 * 1024 * 1024)
        a.proc = p
        texts: List[str] = []
        errs: List[str] = []
        stats: dict = {}
        log_from = oc_log_snapshot()   # taken before the request: only this turn's log lines count
        quota = {"why": ""}

        def _quota_keys():   # this turn's session id once it has one, and the model id (OpenCode logs both)
            return [a.conversation_id, model, model.split("/", 1)[-1]]

        async def _watch_quota():
            # OpenCode retries a rate limit or a used-up quota without saying anything. While the turn is silent,
            # look in its log; on such an error end the turn as RATE now instead of waiting out the idle timeout.
            while p.returncode is None:
                await asyncio.sleep(OC_QUOTA_POLL)
                if time.time() - a.last_activity < OC_QUOTA_POLL: continue   # it is talking
                why = await asyncio.to_thread(oc_log_rate, log_from, _quota_keys())
                if why:
                    quota["why"] = why
                    self._kill(p)
                    return

        async def _stdout():
            while line := await p.stdout.readline():
                a.last_activity = time.time()   # every event counts as progress, shown or not
                try:
                    ev = json.loads(line)
                except ValueError:
                    a.push_bytes(_crlf(line.decode("utf-8", "replace"))); continue
                if (sid := ev.get("sessionID")) and sid != a.conversation_id:
                    self._save_conversation(a, sid)
                kind, part = ev.get("type"), ev.get("part") or {}
                if kind == "text":
                    texts.append(part.get("text", ""))
                    a.push_bytes(_crlf(part.get("text", "")) + b"\r\n")
                elif kind == "step_finish":
                    stats.update(tokens=part.get("tokens") or {}, cost=part.get("cost"))
                    tk = part.get("tokens") or {}
                    a.last_tokens += int(tk.get("input") or 0) + int(tk.get("output") or 0) + int(tk.get("reasoning") or 0)
                elif kind == "error":
                    errs.append(json.dumps(ev.get("error", ev))[:600])
                elif kind != "step_start":
                    a.push_bytes(f"\x1b[90m· {kind} {part.get('tool', '')}\x1b[0m\r\n".encode())

        async def _stderr():
            while line := await p.stderr.readline():
                txt = line.decode("utf-8", "replace")
                errs.append(txt)
                a.push_bytes(b"\x1b[31m" + _crlf(txt) + b"\x1b[0m")
        watcher = asyncio.ensure_future(_watch_quota())
        try:
            await self._while_active(a, asyncio.gather(_stdout(), _stderr(), p.wait()), timeout, timeout * HARD_FACTOR)
        except asyncio.TimeoutError:
            self._kill(p)
            why = quota["why"] or await asyncio.to_thread(oc_log_rate, log_from, _quota_keys())
            if why: return "RATE", self._quota_out(why)
            if a.conversation_id:   # a grown session is the usual reason free models stall: start fresh next turn
                self._save_conversation(a, "")
            return "TIMEOUT", "".join(texts).strip()   # what it wrote before the cut: complete tags are salvaged
        finally:
            a.proc = None
            watcher.cancel()
        if quota["why"]: return "RATE", self._quota_out(quota["why"])
        tok = stats.get("tokens") or {}
        a.push_bytes("\x1b[90m[{} · exit {} · {} tok in / {} out · cost {}]\x1b[0m\r\n".format(
            model, p.returncode, tok.get("input", "?"), tok.get("output", "?"), stats.get("cost", "?")).encode())
        out = "".join(texts).strip()
        # OpenCode prints notices like "! permission requested: external_directory (/tmp/*); auto-rejecting" when a
        # model reaches for its own tools. That is noise, not a failure, if the model still answered.
        real = [e for e in errs if e.strip() and not re.search(r"permission requested|auto-reject", e)]
        if out and (p.returncode == 0 or not real):
            return "OK", out
        err = "\n".join(errs) or out or "empty response"
        if a.conversation_id and "session" in err.lower():  # stale/deleted session: start fresh next turn
            self._save_conversation(a, "")
        return classify(1, err), err

    # ---------- env / secrets ----------
    @staticmethod
    def _quota_out(why: str) -> str:
        """The turn's output for a quota error found in OpenCode's log: names it as a rate limit for classify()/
        reset_secs() and keeps the provider's own words (they may say when it resets)."""
        return f"OpenCode logged a rate limit or used-up quota (it retries quietly, so the turn went silent): {why}"

    def _migrate_env(self):
        old = Path(self.ws_dir) / ".env"
        if old.exists() and not ENV_FILE.exists():
            ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
            ENV_FILE.write_text(old.read_text())
            old.unlink()
        if ENV_FILE.exists(): ENV_FILE.chmod(0o600)
        self._adopt_cli_keys()

    def _adopt_cli_keys(self):
        """One place for API keys: move keys that a CLI saved in its own file (Venice's `config init`, Vibe's setup)
        into ~/.config/goober/.env. The CLIs read them from the environment, which every turn gets from that file."""
        have = self.read_env_file()
        for rel, env, kind in ((".venice/config.json", "VENICE_API_KEY", "json:api_key"), (".vibe/.env", "MISTRAL_API_KEY", "env")):
            f = Path.home() / rel
            try:
                if not f.is_file(): continue
                if kind.startswith("json:"):
                    d = json.loads(f.read_text()); val = d.pop(kind[5:], "")
                    rest = json.dumps(d, indent=2) + "\n"
                else:
                    lines = f.read_text().splitlines()
                    val = next((ln.split("=", 1)[1].strip().strip('"\'') for ln in lines if ln.startswith(env + "=")), "")
                    rest = "".join(ln + "\n" for ln in lines if not ln.startswith(env + "="))
                if not val: continue
                if not have.get(env): self.save_env_key(env, val, reverify=False)
                f.write_text(rest)
            except (OSError, ValueError) as e:
                print(f"adopt {rel}: {e}")

    def read_env_file(self) -> Dict[str, str]:
        env: Dict[str, str] = {}
        if ENV_FILE.exists():
            for line in ENV_FILE.read_text().splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
        return env

    def _opencode_env(self, a: AgentState) -> dict:
        return {**self._load_env(a), **(getattr(a, "turn_env", None) or {})}

    @staticmethod
    def own_keys(c: AgentConfig, env: Dict[str, str]) -> Dict[str, str]:
        """`env` without other providers' keys (#351): a CLI that is tricked can't hand out what it never had."""
        mine = {c.requires_env, c.key_env, c.account_env}
        if "GEMINI_API_KEY" in mine: mine.add("GOOGLE_GENERATIVE_AI_API_KEY")
        names = {c.cmd[0], c.runtime_id, c.provider_id}
        prefixes = tuple({re.split(r"[^a-z0-9]", n)[0].upper() + "_" for n in names if n} | ({"GH_"} if "copilot" in names else set()))
        others = {k for o in ROSTER for k in (o.requires_env, o.key_env, o.account_env)}
        others = (others | {"GOOGLE_GENERATIVE_AI_API_KEY"}) - mine
        return {k: v for k, v in env.items() if k in mine or
                not (k in others or SECRET_ENV_RE.search(k) and not k.startswith(prefixes))}

    def _load_env(self, a: Optional[AgentState] = None, interactive: bool = False) -> dict:
        """The environment for `a`'s CLI, or for the orchestrator's own questions (which models are there)."""
        local_bin = str(Path.home() / ".local" / "bin")
        path = os.environ.get("PATH", "")
        env = {**os.environ, **self.read_env_file(),
               "PATH": path if local_bin in path.split(":") else f"{path}:{local_bin}", "TERM": "xterm-256color", "COLORTERM": "truecolor", "PYTHONUNBUFFERED": "1", **NO_UPDATES}
        if not env.get("GOOGLE_GENERATIVE_AI_API_KEY") and env.get("GEMINI_API_KEY"):
            env["GOOGLE_GENERATIVE_AI_API_KEY"] = env["GEMINI_API_KEY"]
        if a: env = self.own_keys(a.config, env)
        if interactive:
            env.update({"NO_BROWSER": "true", "BROWSER": "echo"})  # print OAuth URLs instead of trying to open a browser
        return env

    def env_summary(self) -> Dict[str, str]:
        """Key names with masked values (never return secrets to the UI)."""
        return {k: (v[:6] + "…" + v[-4:] if len(v) > 14 else "set") for k, v in self.read_env_file().items()}

    def save_env_key(self, key: str, val: str, reverify: bool = True):
        key, val = key.strip().upper(), val.strip()
        if not ENV_KEY_RE.match(key): raise ValueError(f"Bad env key: {key}")
        if "\n" in val or "\r" in val: raise ValueError("Value must be a single line")
        ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
        lines = [ln for ln in (ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []) if not ln.startswith(key + "=")]
        if val: lines.append(f"{key}={val}")
        ENV_FILE.write_text("\n".join(lines) + "\n")
        ENV_FILE.chmod(0o600)
        if not reverify: return          # at startup: nothing to re-check yet
        prefix = {"OPENROUTER_API_KEY": "openrouter/", "GROQ_API_KEY": "groq/", "ZHIPU_API_KEY": "zai/",
                  "CLOUDFLARE_API_KEY": "cloudflare-workers-ai/"}.get(key)
        affected = [a.config.name for a in self.agents.values() if prefix and self.model_for(a).startswith(prefix)]
        if prefix: asyncio.create_task(self.refresh_models(force=True))  # new provider -> new models in the list
        if key.endswith("_MODEL") and self.get(key[:-6]): affected = [key[:-6]]
        affected += [a.config.name for a in self.agents.values() if a.config.api_key_env == key and a.config.name not in affected]
        async def _reverify():
            await self.refresh_models(force=True)  # new provider keys change `opencode models`
            await asyncio.gather(*[self.verify(n) for n in affected], return_exceptions=True)
        for n in affected:
            self.get(n).note(f"[ENV] {key} {'saved' if val else 'cleared'} -> verifying…", "33")
        if affected: asyncio.create_task(_reverify())

    def _validate_roster(self):
        """Every Goober must point at known registry records; unknown ids get registered as unverified
        (permissive on purpose: a hand-edited ROSTER entry or custom provider must never crash the swarm)."""
        for c in list(ROSTER) + self.dynamic_roster:
            rid = c.runtime_id or c.cmd[0]
            if rid not in self.registry.runtimes:
                self.registry.add_runtime(REG.RuntimeRecord(id=rid, name=rid, verified=False))
            if c.provider_id and c.provider_id not in self.registry.providers:
                self.registry.add_provider(REG.ProviderRecord(id=c.provider_id, name=c.provider.split("\u00b7")[0].strip(),
                                                              protocol="cli", verified=False))
            if c.model and c.model not in self.registry.models:
                self.registry.add_model(REG.ModelRecord(id=c.model, provider_id=c.provider_id or "unknown",
                                                        classification=(REG.PAID if c.tier == "paid" else REG.UNKNOWN),
                                                        logs_prompts=c.logs_prompts))
            if c.role and c.role not in REG.ROLES:
                c.role = ""   # a typo must not show up as a broken role in the dex

    def _record_usage(self, a: AgentState, verdict: str):
        """One row per finished turn: the provider/model ledger the quota-aware scheduler builds on (issue 6)."""
        try:
            model = self.model_for(a)
            prov = self.registry.provider_of_model(model)
            self.db.record_usage((a.config.provider_id or (prov.id if prov else "")) or a.config.provider,
                                 model, verdict, a.last_tokens)
        except Exception:
            pass

    def _oc_incident(self, name: str, ref: str, now: Optional[float] = None) -> bool:
        """Remember one OpenCode server error and say whether it belongs to a shared incident: another Goober (or
        the same ref) failed within OC_INCIDENT_WINDOW seconds. Then a fresh session cannot help: the server is the
        problem, so the turn is not retried (#139)."""
        now = time.time() if now is None else now
        seen = getattr(self, "_oc_seen", None)
        if seen is None: seen = self._oc_seen = []
        seen[:] = [x for x in seen if now - x[0] < OC_INCIDENT_WINDOW]
        shared = any(n != name or (ref and r == ref) for _, n, r in seen)
        seen.append((now, name, ref))
        return shared

    def _oc_server_out(self, name: str, out: str) -> Tuple[bool, str]:
        """Diagnose OpenCode's own server failure in `out`: correlate its ref with the local log (no live probe),
        add the sanitized cause, and say whether it is part of a shared incident."""
        ref = oc_error_ref(out)
        shared = self._oc_incident(name, ref)
        cause = oc_log_cause(ref)
        if "OpenCode's own server failed" not in out:
            out += ("\nOpenCode's own server failed (not the model): the cause is in its log, "
                    "~/.local/share/opencode/log/ on the machine running the swarm.")
        if cause and cause not in out:
            out += f"\nOpenCode server log{f' ({ref})' if ref else ''}: {cause}"
        seen = getattr(self, "_oc_reason", None)
        if seen is None: seen = self._oc_reason = {}
        seen[name] = (f"OpenCode server error (not the model): {cause}" if cause else
                      "OpenCode server error (not the model): the cause is in its log, "
                      "~/.local/share/opencode/log/")
        return shared, out

    def _oc_cooldown_all(self, seconds: int = OC_INCIDENT_COOLDOWN) -> None:
        """During a shared OpenCode server fault every OpenCode Goober is briefly unavailable: reroute to another
        agent instead of burning the handoffs on the same broken server (#139)."""
        now = time.time()
        for n, a in self.agents.items():
            if a.config.oc_session:
                a.status, a.cooldown_until = "COOLDOWN", now + seconds
                self._save_cooldown(n, a.cooldown_until)

    def model_for(self, a: AgentState) -> str:
        m = self.read_env_file().get(f"{a.config.name}_MODEL") or a.config.model
        live = self.live_models
        if live and m.startswith("opencode/") and m not in live:  # rotated out of the free pool
            return next((f for f in (a.config.fallbacks or OC_FALLBACK) if f in live), m)
        return m

    async def refresh_models(self, force: bool = False) -> set:
        """Live `opencode models` list (the free pool rotates). Cached for 10 minutes."""
        if not force and time.time() - self._models_at < 600: return self.live_models
        try:
            p = await asyncio.create_subprocess_exec("opencode", "models", stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.DEVNULL, cwd=self.ws_dir, env=self._load_env())
            out, _ = await asyncio.wait_for(p.communicate(), 90)
            models = {ln.strip() for ln in out.decode(errors="replace").splitlines() if "/" in ln and " " not in ln.strip()}
            if models: self.live_models, self._models_at = models, time.time()
        except Exception:
            pass
        return self.live_models

    def command_for(self, a: AgentState, prompt: str, images=()) -> Tuple[List[str], dict]:
        env = {**self._load_env(a), **(getattr(a, "turn_env", None) or {})}
        template = a.config.cmd
        model = self.model_for(a)
        cmd = [part.replace("{prompt}", prompt).replace("{model}", model) for part in template]
        if a.config.cmd[0] == "opencode": cmd[2:2] = slim_args(model)    # opencode run --agent goober-slim …
        elif a.config.cmd[:2] == ["kilo", "run"]:
            ensure_slim_agent()
            cmd[2:2] = ["--agent", GOOBER_AGENT]                             # kilo run --agent goober …
        token = env.get("GOOBER_TURN_TOKEN", "")
        mcp = [x.replace("{mcp_url}", goober_tools.MCP_URL).replace("{token}", token)
               for x in (a.config.mcp_args or [])] if token else []
        return cmd + mcp + self._image_args(a, images), env

    @staticmethod
    def _image_args(a: AgentState, images) -> List[str]:
        return [x.replace("{image}", str(img)) for img in images for x in a.config.image_args]

    @staticmethod
    def with_image_note(a: AgentState, prompt: str, images) -> str:
        """For CLIs without an attach flag: name the files so the agent can open them with its own image viewer."""
        if not images or a.config.image_args: return prompt
        return prompt + "\n\n[IMAGES] Look at these image files with your own image/file viewer (allowed for these " \
                        "files only):\n" + "\n".join(str(i) for i in images)

    # ---------- PTY plumbing ----------
    def get(self, name: str) -> Optional[AgentState]: return self.agents.get(name.upper())

    def installed(self, a: AgentState) -> bool:
        exe = a.config.cmd[0]
        return shutil.which(exe, path=self._load_env()["PATH"]) is not None

    def routable(self, a: AgentState) -> bool:
        """Can the swarm send this agent headless turns right now?"""
        return self.installed(a) and self.has_required_env(a)

    def has_required_env(self, a: AgentState) -> bool:
        env = self.read_env_file()
        return all(env.get(k) for k in (a.config.requires_env, a.config.account_env) if k)

    def all_states(self) -> List[dict]:
        for a in self.agents.values(): a.is_available()
        out = []
        for a in self.agents.values():
            d = a.to_dict()
            d["installed"] = self.installed(a)
            if not d["installed"]: d["status"] = "NOT_INSTALLED"
            elif not self.has_required_env(a): d["status"] = "NEEDS_KEY"
            if a.config.model:
                d["model"] = self.model_for(a)
            # registry identity (issue 9): the dex can show provider, runtime, role and cost class
            prov = self.registry.providers.get(a.config.provider_id)
            d["runtime_id"] = a.config.runtime_id or a.config.cmd[0]
            d["provider_id"] = a.config.provider_id
            d["role"] = a.config.role
            d["classification"] = prov.classification if prov else REG.UNKNOWN
            d["provider_verified"] = bool(prov and prov.verified)
            out.append(d)
        return out

    def persist(self, a: AgentState):
        self.db.save_agent(a.config.name, a.talents or a.config.talents, a.turns_used, a.session_summary, a.auth_status)

    def reset_context(self, name: str, summary: str = ""):
        if a := self.get(name):
            a.turns_used, a.session_summary = 0, summary
            self.persist(a)
            if a.config.session_cmd or a.config.oc_session:  # start a fresh conversation next turn
                self.close_session(a)
                self._save_conversation(a, "")
            a.note(f"[WATCHDOG] Context rolled over for {a.config.name}.", "33")

    async def _spawn(self, a: AgentState, cmd: List[str], env: dict, cwd: str) -> Tuple[asyncio.subprocess.Process, int]:
        mfd, sfd = pty.openpty()
        fcntl.ioctl(sfd, termios.TIOCSWINSZ, struct.pack("HHHH", a.rows, a.cols, 0, 0))
        os.set_blocking(mfd, False)

        def _child_setup():  # new session + controlling TTY, so Ctrl-C / job control / TUIs behave
            # The PTY by its own descriptor, not fd 0: under uvloop (uvicorn[standard]) preexec_fn runs before stdin
            # is redirected, so fd 0 is still the server's /dev/null and the TUI never got resizes (SIGWINCH).
            try:
                os.setsid()
                fcntl.ioctl(sfd, termios.TIOCSCTTY, 0)
            except OSError as e:  # never block the spawn over it; just say so in the terminal
                os.write(2, f"[warn: no controlling tty: {e}]\r\n".encode())
        try:
            p = await asyncio.create_subprocess_exec(*cmd, stdin=sfd, stdout=sfd, stderr=sfd, cwd=cwd, env=env,
                                                     preexec_fn=_child_setup)
        except Exception:
            os.close(mfd)
            raise
        finally:
            os.close(sfd)
        a.proc, a.master_fd = p, mfd
        return p, mfd

    def _pump(self, a: AgentState, mfd: int, sink: Optional[List[bytes]] = None) -> asyncio.Future:
        """Non-blocking PTY reader on the event loop (no executor threads)."""
        loop = asyncio.get_running_loop()
        done = loop.create_future()

        def _on_readable():
            try:
                data = os.read(mfd, 65536)
            except BlockingIOError:
                return
            except OSError:  # EIO once the child side is closed
                data = b""
            if not data:
                loop.remove_reader(mfd)
                if not done.done(): done.set_result(None)
                return
            a.push_bytes(data)
            if sink is not None: sink.append(data)
        loop.add_reader(mfd, _on_readable)
        return done

    async def _finish(self, mfd: int, pump: asyncio.Future):
        try: await asyncio.wait_for(asyncio.shield(pump), 2)
        except asyncio.TimeoutError: pass
        try: asyncio.get_running_loop().remove_reader(mfd)
        except Exception: pass
        try: os.close(mfd)
        except OSError: pass

    @staticmethod
    def _kill(p: Optional[asyncio.subprocess.Process]):
        if p and p.returncode is None:
            try: os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                try: p.kill()
                except ProcessLookupError: pass

    def write_pty(self, name: str, data: bytes) -> bool:
        a = self.get(name)
        if not a or a.master_fd is None: return False
        try:
            os.write(a.master_fd, data)
            return True
        except OSError:
            return False

    def resize_pty(self, name: str, rows: int, cols: int):
        a = self.get(name)
        if not a or rows < 2 or cols < 10: return
        a.rows, a.cols = min(rows, 500), min(cols, 1000)
        if a.master_fd is not None:
            try: fcntl.ioctl(a.master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", a.rows, a.cols, 0, 0))
            except OSError: pass

    def kill(self, name: str) -> bool:
        a = self.get(name)
        if not a or not (a.proc or a.session): return False
        self._kill(a.proc)
        self.close_session(a)
        a.note("[KILLED]", "31")
        return True

    async def relay_localhost_url(self, name: str, url: str) -> str:
        """Replay an OAuth redirect (http://localhost:PORT/...) inside the VM, where the CLI's callback server listens."""
        u = urllib.parse.urlparse(url.strip())
        if u.scheme != "http" or u.hostname not in ("localhost", "127.0.0.1"):
            return "Refused: only http://localhost or http://127.0.0.1 callback URLs can be relayed."
        a = self.get(name)

        def _go():
            with urllib.request.urlopen(url.strip(), timeout=15) as r:
                return r.status
        try:
            status = await asyncio.get_running_loop().run_in_executor(None, _go)
            msg = f"[OAUTH CALLBACK RELAYED -> HTTP {status}]"
        except Exception as e:
            msg = f"[OAUTH CALLBACK ERROR] {e}"
        if a: a.note(msg, "33")
        return msg

    def save_agent_key(self, name: str, key: str) -> str:
        """The one way to enter an API key: in a Goober's Auth panel. Saved to ~/.config/goober/.env (VM only) under
        the Goober's own key name, unless the key's prefix says it belongs to another provider (gsk_ → GROQ_API_KEY).
        Empty = remove. Every Goober using that key is re-checked."""
        a = self.get(name)
        if not a: raise KeyError(name)
        t = key.strip()
        if a.config.account_env and t:          # "ACCOUNT_ID:TOKEN": both values this provider needs
            account, sep, token = t.partition(":")
            if not sep or not re.fullmatch(r"[0-9a-f]{32}", account.strip().lower()):
                raise ValueError(f"Paste ACCOUNT_ID:TOKEN for {a.config.name}: the 32-character account ID, a colon, "
                                 "then the API token.")
            t = token.strip()
            if len(t) < 16 or re.search(r"\s", t): raise ValueError("That doesn't look like an API token.")
            self.save_env_key(a.config.account_env, account.strip().lower())
        env = next((k for p, k in KEY_PREFIXES if t.startswith(p)), "") or a.config.api_key_env
        if not env: raise ValueError(f"{a.config.name} doesn't use an API key: click Auth to sign in with its CLI.")
        if t and (len(t) < 16 or re.search(r"\s", t)): raise ValueError("That doesn't look like an API key.")
        self.save_env_key(env, t)
        return env

    async def submit_input(self, name: str, text: str) -> str:
        """Smart paste box: API keys go to .env, localhost callbacks get relayed, anything else is typed + Enter."""
        a = self.get(name)
        if not a: raise KeyError(name)
        t = text.strip()
        for prefix, key in KEY_PREFIXES:
            if t.startswith(prefix):
                self.save_env_key(key, t); return f"Saved {key}"
        if re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?/", t):
            return await self.relay_localhost_url(name, t)
        if a.master_fd is None and (a.config.session_cmd or a.config.oc_session):
            if a.lock.locked(): raise RuntimeError(f"{a.config.name} is mid-turn; wait until it is IDLE.")
            asyncio.create_task(self.run_raw(name, t))
            return f"Sent to {a.config.name}'s session"
        if a.master_fd is None:
            raise RuntimeError("No terminal session is running. Click Auth or Shell first.")
        self.write_pty(name, t.encode() + b"\r")
        return f"Typed {len(t)} chars + Enter"

    # ---------- interactive sessions ----------
    async def start_interactive(self, name: str, mode: str = "auth", custom_cmd: Optional[List[str]] = None):
        a = self.get(name)
        if not a: raise KeyError(name)
        if mode not in ("auth", "shell", "tui"): raise ValueError("mode must be auth, shell or tui")
        if mode == "tui" and not a.config.tui_cmd: raise ValueError(f"{a.config.name} has no TUI session mode")
        if a.lock.locked() and not a.interactive:
            raise RuntimeError(f"{a.config.name} is busy running a prompt; try again when it is IDLE.")
        if a.proc: self._kill(a.proc)
        if mode in ("auth", "tui"): self.close_session(a)  # the TUI takes over the conversation; resumed next turn
        if custom_cmd: cmd = custom_cmd
        elif mode == "shell": cmd = ["bash", "-l"]
        elif mode == "tui":
            cmd = [x.replace("{model}", self.model_for(a)) for x in a.config.tui_cmd]
            cmd += [a.config.resume_flag, a.conversation_id] if a.conversation_id else []
        else:
            cmd = a.config.auth_cmd
            if not cmd: raise ValueError(f"{a.config.name} signs in with an API key: paste it in its Auth panel.")
        a.status, a.interactive = "INTERACTIVE", True
        a.last_code, a._answered, a._answer_tail = "", set(), ""
        a.note(f"=== [INTERACTIVE {mode.upper()}: {' '.join(cmd)}] ===")
        if mode == "auth" and a.config.auth_hint: a.note(f"Hint: {a.config.auth_hint}", "90")
        try:
            p, mfd = await self._spawn(a, cmd, self._load_env(a, interactive=True), self.ws_dir)
        except Exception as e:
            a.status, a.interactive = "ERROR", False
            a.note(f"[ERR] {e}", "31")
            return

        async def _run():
            pump = self._pump(a, mfd)
            code = await p.wait()
            await self._finish(mfd, pump)
            if a.proc is p:  # not superseded by a newer session
                a.interactive, a.proc, a.master_fd, a.status = False, None, None, "IDLE"
            a.note(f"[SESSION EXITED: {code}]", "33")
            if mode == "auth" and custom_cmd is None:
                group = [x.config.name for x in self.agents.values()
                         if a.config.auth_group and x.config.auth_group == a.config.auth_group] or [a.config.name]
                await asyncio.gather(*[self.verify(n) for n in group], return_exceptions=True)
        asyncio.create_task(_run())

    # ---------- headless prompts ----------
    async def run_raw(self, name: str, prompt: str, timeout: int = 180, cwd: Optional[str] = None,
                      oneshot: bool = False, images=(), extra_env: Optional[dict] = None) -> Tuple[str, str]:
        """Run one prompt. Returns (verdict, cleaned_output); verdict is OK|AUTH|RATE|CONTEXT|ERROR|BUSY|TIMEOUT.
        Agents with a session_cmd use their persistent conversation unless oneshot=True (health pings, probes)."""
        a = self.get(name)
        if not a: raise ValueError(f"Unknown Goober: {name}")
        if a.interactive: return "BUSY", f"{a.config.name} has an interactive session open"
        if not self.installed(a): return "ERROR", f"{a.config.cmd[0]} is not installed in the VM"
        if not self.has_required_env(a):
            return "AUTH", f"{' and '.join(k for k in (a.config.requires_env, a.config.account_env) if k)} must be set"
        prompt = self.with_image_note(a, prompt, images)
        a.turn_env = dict(extra_env or {})   # (opencode turns) e.g. GOOBER_TURN_TOKEN for the swarm's tools (#116)
        if a.config.logs_prompts:
            # 🔍 its provider keeps prompts: secrets, emails and user names go out as placeholders, come back real
            sc = Scrubber(known=[v for k, v in self.read_env_file().items() if not k.endswith("_MODEL")])
            prompt = sc.scrub(prompt)
            if sc.counts: a.note(f"[🔍 replaced before sending: {sc.summary()}]", "90")
            verdict, out = await self._run_locked(a, name, prompt, timeout, cwd, oneshot, images)
            return verdict, sc.restore(out)
        return await self._run_locked(a, name, prompt, timeout, cwd, oneshot, images)

    async def _run_locked(self, a: AgentState, name: str, prompt: str, timeout: int, cwd: Optional[str], oneshot: bool,
                          images) -> Tuple[str, str]:
        async with a.lock:
            if a.turns_used >= a.config.max_turns: self.reset_context(name, "Max turns reached; continuing.")
            a.status = "RUNNING"
            a.turn_started, a.last_tokens = time.time(), 0
            a.turns_used += 1
            self.persist(a)
            sessioned = (a.config.session_cmd or a.config.oc_session) and not oneshot
            a.note(f"=== [{a.config.name} TURN {a.turns_used}{' · session' if sessioned else ''}] ===", "35")
            shared = False
            if sessioned:
                if a.config.session_cmd: verdict, out = await self._session_turn(a, prompt, timeout, cwd or self.ws_dir)
                else:
                    had_session = bool(a.conversation_id)
                    verdict, out = await self._opencode_turn(a, prompt, timeout, cwd or self.ws_dir, images)
                    if verdict == "SERVER_ERROR" or (verdict == "ERROR" and OC_SERVER_ERROR in out.lower()):
                        # OpenCode's own server failed. A single error on a stored session is usually that session
                        # it can no longer read: drop it and retry once on a fresh one (#154). Several Goobers
                        # failing within a minute are one shared server fault, though: a fresh session cannot
                        # help and no other OpenCode Goober should be tried either (#139).
                        shared, out = self._oc_server_out(name, out)
                        if not shared and had_session:
                            a.note(f"[OpenCode server error on the stored session; retrying on a fresh one: "
                                   f"{out[-300:]}]", "33")
                            self._save_conversation(a, "")
                            verdict, out = await self._opencode_turn(a, prompt, timeout, cwd or self.ws_dir, images)
                            if verdict == "SERVER_ERROR" or (verdict == "ERROR" and OC_SERVER_ERROR in out.lower()):
                                shared, out = self._oc_server_out(name, out)
                        if shared:
                            self._oc_cooldown_all()
                result = self._settle(a, name, verdict, out, 0 if verdict == "OK" else 1)
                if shared: self._oc_cooldown_all()   # _settle may have reset the status; cool down after it
                return result
            cmd, env = self.command_for(a, prompt, images)
            chunks: List[bytes] = []
            code: Optional[int] = None
            try:
                p, mfd = await self._spawn(a, cmd, env, cwd or self.ws_dir)
            except Exception as e:
                a.status, a.last_error = "ERROR", str(e)
                a.note(f"[SPAWN ERROR] {e}", "31")
                return "ERROR", str(e)
            pump = self._pump(a, mfd, chunks)
            try:
                if oneshot: code = await asyncio.wait_for(p.wait(), timeout=timeout)   # pings and bids: strict
                else: code = await self._while_active(a, p.wait(), timeout, timeout * HARD_FACTOR)
            except asyncio.TimeoutError:
                self._kill(p)
                await p.wait()
            finally:
                await self._finish(mfd, pump)
                a.proc, a.master_fd = None, None
            out = clean_output(b"".join(chunks), prompt)
            if a.config.cmd[0] == "codex":
                if m := re.search(r"^tokens used\s*\n\s*([\d,]+)", out, re.MULTILINE):
                    a.last_tokens = int(m.group(1).replace(",", ""))
                out = codex_answer(out)
            verdict = "TIMEOUT" if code is None else classify(code, out)
            if verdict == "TIMEOUT" and LOGIN_FLOW.search(out[-1500:]):
                verdict = "AUTH"   # it started an interactive login and waited for it (amp without a login does this)
            a.note(f"[EXIT {code} -> {verdict}]", "32" if verdict == "OK" else "31")
            return self._settle(a, name, verdict, out, code)

    @staticmethod
    async def _while_active(a: AgentState, aw, idle: float, hard: float):
        """Await `aw` while the Goober keeps producing output: TimeoutError after `idle` seconds without any (it hung,
        or its free pool queued us), or after `hard` seconds in all. A slow model that is still streaming or working
        through steps is not cut off at `idle` and its turn is not thrown away."""
        task = asyncio.ensure_future(aw)
        start = time.time()
        a.last_activity = start
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=min(2.0, idle))
                if done: return task.result()
                now = time.time()
                if now - a.last_activity > idle or now - start > hard: raise asyncio.TimeoutError
        finally:
            if not task.done():
                task.cancel()
                try: await task
                except BaseException: pass

    def _settle(self, a: AgentState, name: str, verdict: str, out: str, code: Optional[int]) -> Tuple[str, str]:
        """Shared bookkeeping after a turn: status, auth, cooldown, persistence."""
        self._record_usage(a, verdict)
        if self.on_settle:
            try: self.on_settle(name, verdict, out)
            except Exception: pass
        a.last_error = "" if verdict == "OK" else f"{verdict} (exit {code}): {out[-200:]}"
        if verdict == "OK":
            a.auth_status, a.status = "READY", "IDLE"
        elif verdict == "AUTH":
            a.auth_status, a.status = "NEEDS_AUTH", "ERROR"
        elif verdict == "RATE":   # wait as long as the provider says ("Resets in 124h19m"), else 15 minutes
            low = out[-2000:].lower()
            fallback = NO_CREDIT_COOLDOWN if any(k in low for k in NO_CREDIT_PATTERNS) else 900
            a.status, a.cooldown_until = "COOLDOWN", time.time() + (reset_secs(out) or fallback)
            self._save_cooldown(name, a.cooldown_until)
        elif verdict == "CONTEXT":
            self.reset_context(name, "Context exhausted; rolled over.")
            a.status = "IDLE"
        else:
            a.status = "ERROR"
        self.persist(a)
        return verdict, out

    async def run_prompt(self, name: str, prompt: str, timeout: int = 180, cwd: Optional[str] = None) -> str:
        verdict, out = await self.run_raw(name, prompt, timeout, cwd)
        if verdict == "OK": return out
        return f"@BLOCKED:{verdict} on {name.upper()}: {out[-300:]}"

    async def verify(self, name: str) -> str:
        """Health ping one agent; flips auth_status to READY / NEEDS_AUTH."""
        a = self.get(name)
        if not a or a.interactive or not self.routable(a): return "SKIPPED"
        verdict, out = await self.run_raw(name, "Reply with ONLY the word: OK", timeout=90, oneshot=True)
        a.turns_used = max(0, a.turns_used - 1)  # health pings don't count against context
        if verdict == "OK" and "ok" not in out.lower():
            verdict = "ERROR"
        if verdict in ("OK", "AUTH", "RATE"):    # RATE: the provider took the login (a limit or no credit; cooling down)
            a.auth_status = "NEEDS_AUTH" if verdict == "AUTH" else "READY"
        elif verdict == "ERROR" and a.auth_status == "UNKNOWN":
            a.auth_status = "NEEDS_AUTH"
        self.persist(a)
        a.note(f"[HEALTH] {verdict} -> {a.auth_status}", "32" if verdict == "OK" else "31")
        return verdict

    async def health_check_all(self):
        await self.refresh_models(force=True)
        sem = asyncio.Semaphore(3)  # don't stampede the VM / providers

        async def _one(n):
            async with sem: await self.verify(n)
        await asyncio.gather(*[_one(n) for n in self.agents], return_exceptions=True)
