#!/usr/bin/env python3
"""Generate the Goober Swarm documentation (docs/docs/ of the website repo) from the code + docs-src/*.md.

The public site lives in its own repo, github.com/goober-swarm/goober-swarm.github.io (served from its docs/):
the landing page is written by hand there; the docs pages and the landing page's Goober gallery are generated here.
Clone it next to this repo, or set GOOBER_SITE to its docs/ folder. CI does this on every push to main.

Reference sections are extracted from the source, so they can't drift from it:
  {{roster}}        orchestrator/agents.py ROSTER        {{agent_fields}}  AgentConfig fields + comments
  {{http_api}}      @app routes in orchestrator/main.py  {{mcp_tools}}     @mcp.tool functions in main.py
  {{tags}}          UCP-1 tags (protocol.TAG_LINES)      {{limits}}        protocol/agents constants
  {{vm_commands}}   ./vm.sh usage                         {{ports}}         QEMU port forwards in vm.sh
  {{build_steps}}   provision.sh steps                    {{lead_order}}    protocol.LEAD_ORDER
  {{env_keys}}      API keys per Goober + prefixes               {{chat_topics}}   protocol.CHAT_TOPICS

Usage: python3 scripts/gen_docs.py          (write the site's docs/docs/ and gallery)
       python3 scripts/gen_docs.py --check  (exit 1 if they are out of date)
Standard library only.
"""
import ast, html, json, os, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = "https://goober.supernihil.party/"          # where people see it; GitHub Pages only publishes it
SITE = Path(os.environ.get("GOOBER_SITE") or ROOT.parent / "goober-swarm.github.io" / "docs").resolve()
ORCH, SRC, OUT = ROOT / "orchestrator", ROOT / "docs-src", SITE / "docs"
REPO = "https://github.com/goober-swarm/goober-swarm"
sys.path.insert(0, str(ORCH))
import agents, browser, protocol, registry  # noqa: E402  (stdlib-only modules)

# Page order = sidebar order. (file stem, title)
PAGES = [("index", "Overview"), ("install", "Install"), ("concepts", "How the swarm works"), ("webapp", "The web app"), ("phone-app", "The phone app"),
         ("goobers", "The Goobers"), ("gooberverse", "The Gooberverse"), ("protocol", "UCP-1 protocol"), ("configuration", "Configuration & security"), ("security", "Security and risks"), ("command-sandbox", "The command sandbox"), ("vm-access", "The VM: access & recovery"),
         ("providers", "Providers & discovery"), ("api", "HTTP API"), ("mcp", "MCP server"), ("development", "Development"), ("use-cases", "Use cases")]

esc = html.escape


# ---------------------------------------------------------------- tiny markdown
def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def inline(s: str) -> str:
    parts = re.split(r"(`[^`]+`)", s)
    out = []
    for p in parts:
        if p.startswith("`") and p.endswith("`") and len(p) > 1:
            out.append(f"<code>{esc(p[1:-1])}</code>"); continue
        p = esc(p, quote=False)
        p = re.sub(r"\s*\{#([\w-]+)\}", r'<span class="anchor" id="\1"></span>', p)  # inline anchor
        p = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', p)
        p = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", p)
        p = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", p)
        out.append(p)
    return "".join(out)


def markdown(md: str, toc: list) -> str:
    """Headings (`## Title {#id}`), paragraphs, lists, fenced code, tables, `> ` notes, raw HTML lines."""
    lines, out, i = md.split("\n"), [], 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            i += 1; continue
        if ln.startswith("```"):
            lang, buf = ln[3:].strip(), []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(lines[i]); i += 1
            out.append(f'<pre class="lang-{esc(lang or "text")}"><code>{esc(chr(10).join(buf))}</code></pre>')
            i += 1; continue
        if m := re.match(r"^(#{1,4})\s+(.*?)\s*(?:\{#([\w-]+)\})?\s*$", ln):
            level, text, anchor = len(m.group(1)), m.group(2), m.group(3) or slug(m.group(2))
            if level == 2: toc.append((anchor, re.sub(r"`", "", text)))
            out.append(f'<h{level} id="{anchor}">{inline(text)}<a class="hl" href="#{anchor}">¶</a></h{level}>')
            i += 1; continue
        if ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells): rows.append(cells)
                i += 1
            head = "".join(f"<th>{inline(c)}</th>" for c in rows[0])
            body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
            out.append(f'<div class="tw"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
            continue
        if ln.startswith("> "):
            buf = []
            while i < len(lines) and lines[i].startswith(">"):
                buf.append(lines[i][1:].strip()); i += 1
            kind = "warn" if buf[0].startswith("⚠") else "note"
            out.append(f'<div class="{kind}">{inline(" ".join(buf))}</div>'); continue
        if re.match(r"^(\s*)([-*]|\d+\.)\s", ln):
            ordered = bool(re.match(r"^\s*\d+\.", ln))
            items = []
            while i < len(lines) and (re.match(r"^\s*([-*]|\d+\.)\s", lines[i]) or (lines[i].startswith("  ") and items)):
                if re.match(r"^\s*([-*]|\d+\.)\s", lines[i]):
                    items.append(re.sub(r"^\s*([-*]|\d+\.)\s", "", lines[i]))
                else:
                    items[-1] += " " + lines[i].strip()
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{inline(x)}</li>" for x in items) + f"</{tag}>"); continue
        if ln.startswith("<"):
            out.append(ln); i += 1; continue
        buf = []
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#|```|\||> |\s*([-*]|\d+\.)\s|<)", lines[i]):
            buf.append(lines[i].strip()); i += 1
        out.append(f"<p>{inline(' '.join(buf))}</p>")
    return "\n".join(out)


# ---------------------------------------------------------------- extractors
def _main_ast():
    return ast.parse((ORCH / "main.py").read_text())


def _models(tree) -> dict:
    """Pydantic request models in main.py: name -> [(field, type, default)]."""
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ClassDef) and any(ast.unparse(b) == "BaseModel" for b in n.bases):
            out[n.name] = [(f.target.id, ast.unparse(f.annotation), ast.unparse(f.value) if f.value else "")
                           for f in n.body if isinstance(f, ast.AnnAssign)]
    return out


def gen_http_api() -> str:
    tree = _main_ast(); models = _models(tree); rows = []
    for f in tree.body:
        if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)): continue
        for d in f.decorator_list:
            if not (isinstance(d, ast.Call) and ast.unparse(d.func).startswith("app.")): continue
            method = ast.unparse(d.func).split(".")[1].upper()
            if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "WEBSOCKET"): continue  # skip on_event hooks
            path = d.args[0].value
            body = []
            for a in f.args.args:
                t = ast.unparse(a.annotation) if a.annotation else ""
                if t in models:
                    body = models[t]
            rows.append((method, path, " ".join((ast.get_docstring(f) or "").split()), body))
    out = []
    for method, path, doc, body in rows:
        anchor = slug(f"{method} {path}")
        fields = ""
        if body:
            fields = ("<p class='fields'>JSON body: " + ", ".join(
                f"<code>{esc(n)}</code> <span class='t'>{esc(t)}{(' = ' + esc(dv)) if dv else ''}</span>" for n, t, dv in body)
                + "</p>")
        out.append(f'<div class="endpoint" id="{anchor}"><div class="sig"><span class="m m-{method}">{method}</span>'
                   f'<code>{esc(path)}</code><a class="hl" href="#{anchor}">¶</a></div>'
                   f'<p>{inline(doc)}</p>{fields}</div>')
    return "\n".join(out)


def gen_mcp_tools() -> str:
    out = []
    for f in _main_ast().body:
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and any("mcp.tool" in ast.unparse(d) for d in f.decorator_list):
            args, defaults = f.args.args, f.args.defaults
            pad = [None] * (len(args) - len(defaults)) + list(defaults)
            params = ", ".join(f"{a.arg}: {ast.unparse(a.annotation)}" + (f" = {ast.unparse(dv)}" if dv else "")
                               for a, dv in zip(args, pad))
            out.append(f'<div class="endpoint" id="{f.name}"><div class="sig"><span class="m m-TOOL">TOOL</span>'
                       f'<code>{esc(f.name)}({esc(params)})</code><a class="hl" href="#{f.name}">¶</a></div>'
                       f'<p>{inline(" ".join((ast.get_docstring(f) or "").split()))}</p></div>')
    return "\n".join(out)


TIER_LABEL = {"free": "🆓 free", "free tier": "🎟 free tier", "paid": "💸 paid only"}


def gen_cost() -> str:
    """The free / free-tier / paid table, grouped."""
    out = []
    for t, title in (("free", "🆓 Free: no account or key"), ("free tier", "🎟 Free tier: a free account or key, with a quota"),
                     ("paid", "💸 Paid only: a subscription or paid credits")):
        rows = "".join(f"<tr><td><a href='#{c.name.lower()}'><b>{c.name}</b></a></td><td>{esc(c.provider)}</td>"
                       f"<td>{esc(c.tier_note)}</td></tr>" for c in agents.ROSTER if c.tier == t)
        out.append(f"<h3>{title}</h3><div class='tw'><table><thead><tr><th>Goober</th><th>CLI</th><th>What you need</th>"
                   f"</tr></thead><tbody>{rows}</tbody></table></div>")
    return "\n".join(out)


def gen_roster() -> str:
    rows, cards = [], []
    for c in agents.ROSTER:
        a = c.name.lower()
        model = c.model or "(CLI default)"
        rows.append(f"<tr><td><a href='#{a}'><b>{c.name}</b></a></td><td>{esc(c.provider)}</td><td>{TIER_LABEL[c.tier]}</td>"
                    f"<td><code>{esc(model)}</code></td>"
                    f"<td>{esc(c.talents)}</td></tr>")
        extras = []
        if c.session_cmd: extras.append("persistent stream-json session (one conversation across all turns)")
        if c.oc_session: extras.append("persistent opencode session per Goober")
        if c.requires_env: extras.append(f"needs <code>{c.requires_env}</code>")
        if c.logs_prompts: extras.append("🔍 the provider logs prompts: don't send secrets")
        if c.auth_group: extras.append(f"shares its login with the <code>{c.auth_group}</code> group")
        cards.append(f"""<div class="goober" id="{a}">
<h3>{c.name} <span class="t">· {esc(c.provider)}</span><a class="hl" href="#{a}">¶</a></h3>
<p>{esc(c.talents)}</p>
<table class="kv"><tr><th>Cost</th><td>{TIER_LABEL[c.tier]}: {esc(c.tier_note)}</td></tr>
<tr><th>Swarm turn</th><td><code>{esc(" ".join(c.cmd))}</code></td></tr>
<tr><th>Auth button</th><td><code>{esc(" ".join(c.auth_cmd))}</code></td></tr>
{f'<tr><th>TUI button</th><td><code>{esc(" ".join(c.tui_cmd))}</code></td></tr>' if c.tui_cmd else ''}
<tr><th>Model</th><td><code>{esc(model)}</code> · override with <code>{c.name}_MODEL</code></td></tr>
<tr><th>Context</th><td>rolls over after {c.max_turns} turns</td></tr>
{f'<tr><th>Notes</th><td>{"; ".join(extras)}</td></tr>' if extras else ''}
<tr><th>Sign-in</th><td>{inline(c.auth_hint) if c.auth_hint else 'none needed'}</td></tr></table></div>""")
    return ("<div class='tw'><table><thead><tr><th>Goober</th><th>CLI</th><th>Cost</th><th>Default model</th><th>Talents (until probed)</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>\n" + "\n".join(cards))


def gen_agent_fields() -> str:
    src = (ORCH / "agents.py").read_text(); lines = src.split("\n"); rows = []
    cls = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ClassDef) and n.name == "AgentConfig")
    for f in cls.body:
        if isinstance(f, ast.AnnAssign):
            line = lines[f.lineno - 1]
            note = line.split("#", 1)[1].strip() if "#" in line else ""
            if not note and f.lineno >= 2 and lines[f.lineno - 2].strip().startswith("#"):
                note = lines[f.lineno - 2].strip().lstrip("# ")
            dv = ast.unparse(f.value) if f.value else "required"
            rows.append(f"<tr><td><code>{f.target.id}</code></td><td><code>{esc(ast.unparse(f.annotation))}</code></td>"
                        f"<td><code>{esc(dv)}</code></td><td>{esc(note)}</td></tr>")
    return ("<div class='tw'><table><thead><tr><th>Field</th><th>Type</th><th>Default</th><th>Meaning</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table></div>")


def gen_tags() -> str:
    rows = []
    for who, text in protocol.TAG_LINES:
        lines = text.splitlines()
        m = re.match(r"\s+(@\S+(?:\s+or\s+@\S+)?)\s+(.*)", lines[0])
        if not m: continue
        tag, meaning = m.group(1), " ".join([m.group(2).strip()] + [x.strip() for x in lines[1:]])
        if tag.startswith("@SHOT"): tag, meaning = "@SHOT:target size | steps", meaning.split("target = ", 1)[-1]
        rows.append(f"<tr><td><code>{esc(tag)}</code></td><td>{esc(meaning)}</td><td>{'lead' if who == 'lead' else 'everyone'}</td></tr>")
    return ("<div class='tw'><table><thead><tr><th>Tag</th><th>Meaning</th><th>Who</th></tr></thead><tbody>" + "".join(rows)
            + "</tbody></table></div>")


def gen_limits() -> str:
    items = [("Agent turns per work task", "no limit: until done or you stop it", "-"),
             ("Nudges before another Goober takes over as lead", protocol.MAX_NUDGES, "protocol.MAX_NUDGES"),
             ("Feed messages kept in memory", protocol.FEED_SIZE, "protocol.FEED_SIZE"),
             ("Reroutes per message before giving up", 2, "SwarmOrchestrator._reroute"),
             ("Files a lead may change itself (while teammates are free)", protocol.LEAD_WRITE_BUDGET, "protocol.LEAD_WRITE_BUDGET"),
             ("Seconds a turn may go without output (and about 4x that in all)", protocol.TURN_IDLE, "protocol.TURN_IDLE"),
             ("Cut-off turns per Goober per task whose finished steps are kept", protocol.MAX_SALVAGE, "protocol.MAX_SALVAGE"),
             ("Seconds one @RUN command may take", protocol.RUN_TIMEOUT, "protocol.RUN_TIMEOUT"),
             ("Seconds a Goober gets to answer a bid", protocol.BID_TIMEOUT, "protocol.BID_TIMEOUT"),
             ("Bid round ends early after (seconds, once 3 bids are in)", protocol.BID_ENOUGH, "protocol.BID_ENOUGH"),
             ("Background dev servers per task (@SERVE)", protocol.MAX_SERVERS, "protocol.MAX_SERVERS"),
             ("Seconds a browser action (@SHOT / @FETCH) may take", browser.SHOT_TIMEOUT, "browser.SHOT_TIMEOUT"),
             ("Cooldown after a rate limit", "15 min", "AgentManager._settle")]
    return ("<div class='tw'><table><thead><tr><th>Limit</th><th>Value</th><th>Defined in</th></tr></thead><tbody>"
            + "".join(f"<tr><td>{a}</td><td><b>{b}</b></td><td><code>{c}</code></td></tr>" for a, b, c in items)
            + "</tbody></table></div>")


def gen_lead_order() -> str:
    return " → ".join(f"<a href='goobers.html#{n.lower()}'>{n}</a>" for n in protocol.LEAD_ORDER)


def gen_chat_topics() -> str:
    return "<ul>" + "".join(f"<li>{esc(t)}</li>" for t in protocol.CHAT_TOPICS) + "</ul>"


def gen_vm_commands() -> str:
    rows = re.findall(r'echo "  ([a-z/ -]+?)\s{2,}(.+?)"', (ROOT / "vm.sh").read_text())
    return ("<div class='tw'><table><thead><tr><th>Command</th><th>What it does</th></tr></thead><tbody>"
            + "".join(f"<tr><td><code>./vm.sh {esc(c.strip())}</code></td><td>{esc(d)}</td></tr>" for c, d in rows)
            + "</tbody></table></div>")


def gen_ports() -> str:
    what = {"22": "SSH into the VM (user aiuser)", "5700": "web app + HTTP API", "5762": "MCP server",
            "9223": "shared headless Chrome (DevTools protocol)"}
    fw = re.findall(r"hostfwd=tcp:127\.0\.0\.1:(\d+)-:(\d+)", (ROOT / "vm.sh").read_text())
    return ("<div class='tw'><table><thead><tr><th>Host (127.0.0.1)</th><th>VM port</th><th>Service</th></tr></thead><tbody>"
            + "".join(f"<tr><td><code>{h}</code></td><td><code>{g}</code></td><td>{what.get(g, '')}</td></tr>" for h, g in fw)
            + "</tbody></table></div>")


def gen_build_steps() -> str:
    # The OS layer's steps, then the CLI layer's: the order they run in on a full build.
    text = "".join((ROOT / "scripts" / f).read_text() for f in ("provision-os.sh", "provision.sh"))
    steps = re.findall(r'echo "==> \[STEP (\d+)/\d+\] (.+?)"', text)
    return "<ol>" + "".join(f"<li>{esc(t)}</li>" for _, t in steps) + "</ol>"


def gen_env_keys() -> str:
    """Every API key a Goober can use (entered in its Auth panel), from the roster and agents.KEY_PREFIXES."""
    prefixes = dict((k, p) for p, k in agents.KEY_PREFIXES)
    users: dict = {}
    for c in agents.ROSTER:
        if c.api_key_env: users.setdefault(c.api_key_env, []).append(c)
    rows = []
    for k in dict.fromkeys(list(users) + list(prefixes)):
        cs = users.get(k, [])
        who = ", ".join(c.name + ("" if c.requires_env == k or c.key_only else " (instead of its login)") for c in cs)
        rows.append(f"<tr><td><code>{k}</code></td><td>{f'<code>{prefixes[k]}…</code>' if k in prefixes else ''}</td>"
                    f"<td>{who or 'OpenCode models whose id starts with groq/'}</td></tr>")
    return ("<div class='tw'><table><thead><tr><th>Key</th><th>Recognised prefix</th><th>Used by</th></tr></thead>"
            "<tbody>" + "".join(rows) + "</tbody></table></div>")


GEN = {"roster": gen_roster, "cost": gen_cost, "agent_fields": gen_agent_fields, "http_api": gen_http_api, "mcp_tools": gen_mcp_tools,
       "tags": gen_tags, "limits": gen_limits, "vm_commands": gen_vm_commands, "ports": gen_ports,
       "build_steps": gen_build_steps, "lead_order": gen_lead_order, "env_keys": gen_env_keys,
       "chat_topics": gen_chat_topics, "n_goobers": lambda: str(len(agents.ROSTER)),
       "env_file": lambda: "~/" + str(agents.ENV_FILE.relative_to(Path.home())),
       "sessions_file": lambda: "~/" + str(agents.SESSIONS_FILE.relative_to(Path.home())),
       "state_file": lambda: "~/" + str(protocol.STATE_FILE.relative_to(Path.home())),
       "bid_timeout": lambda: str(protocol.BID_TIMEOUT), "lead_read_budget": lambda: str(protocol.LEAD_READ_BUDGET),
       "lead_write_budget": lambda: str(protocol.LEAD_WRITE_BUDGET), "turn_minutes": lambda: str(protocol.TURN_MINUTES),
       "turn_idle": lambda: str(protocol.TURN_IDLE), "max_salvage": lambda: str(protocol.MAX_SALVAGE),
       "registry_providers": lambda: str(len(registry.CURATED_PROVIDERS)),
       "registry_models": lambda: str(len(registry.CURATED_MODELS)),
       "registry_runtimes": lambda: str(len(registry.CURATED_RUNTIMES))}


# ---------------------------------------------------------------- page shell
CSS = """
:root{--bg:#0d1117;--side:#010409;--panel:#161b22;--line:#30363d;--fg:#e6edf3;--dim:#8b949e;--blue:#58a6ff}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:20px}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.65 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}
code,pre{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.88em}
:not(pre)>code{background:#1c2128;border:1px solid #2d333b;border-radius:5px;padding:1px 5px}
pre{background:var(--side);border:1px solid var(--line);border-radius:8px;padding:12px 14px;overflow-x:auto;line-height:1.5}
.layout{display:grid;grid-template-columns:290px 1fr;min-height:100vh}
aside{background:var(--side);border-right:1px solid var(--line);position:sticky;top:0;height:100vh;overflow-y:auto;padding:18px 0}
aside .brand{display:flex;align-items:center;gap:8px;padding:0 20px 4px;font:700 18px ui-monospace,monospace;color:var(--blue)}
aside .ver{padding:0 20px 12px;color:var(--dim);font-size:12px}
aside input{margin:0 16px 12px;width:calc(100% - 32px);background:var(--panel);border:1px solid var(--line);color:var(--fg);
 border-radius:6px;padding:7px 10px;font:inherit;font-size:14px}
aside nav a{display:block;padding:6px 20px;color:#c9d1d9;font-size:14.5px;border-left:3px solid transparent}
aside nav a.cur{background:#161b22;border-left-color:#f78166;color:#fff;font-weight:600}
aside nav .toc a{padding:3px 20px 3px 36px;font-size:13px;color:var(--dim)}
aside nav .toc a:hover{color:var(--fg)}
#results a{display:block;padding:5px 20px;font-size:13px;color:#c9d1d9}#results a small{display:block;color:var(--dim)}
main{min-width:0;padding:28px clamp(18px,5vw,60px) 60px;max-width:980px}
.crumbs{color:var(--dim);font-size:13px;display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
h1{font-size:clamp(28px,4vw,38px);margin:10px 0 18px;line-height:1.15}
h2{font-size:24px;margin:42px 0 10px;padding-bottom:6px;border-bottom:1px solid #21262d}h3{font-size:18px;margin:26px 0 6px}
h1 .hl,h2 .hl,h3 .hl,.sig .hl{opacity:0;margin-left:8px;font-weight:400;color:var(--dim)}
h1:hover .hl,h2:hover .hl,h3:hover .hl,.sig:hover .hl{opacity:1}
:target{animation:flash 1.6s ease-out}@keyframes flash{from{background:#1f6feb40}to{background:transparent}}
.tw{overflow-x:auto;margin:12px 0}table{border-collapse:collapse;width:100%;font-size:14.5px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid #21262d;vertical-align:top}
th{color:var(--dim);font-size:12.5px;text-transform:uppercase;letter-spacing:.04em}
table.kv th{width:130px;text-transform:none;letter-spacing:0;font-size:13.5px}
.note,.warn{border-left:4px solid #1f6feb;background:#121d2f;padding:10px 14px;border-radius:6px;margin:14px 0}
.warn{border-left-color:#d29922;background:#2a2213}
.endpoint{border:1px solid var(--line);border-radius:8px;padding:10px 14px;margin:10px 0;background:var(--panel)}
.endpoint p{margin:6px 0 0}.sig{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.m{font:700 11px ui-monospace,monospace;padding:2px 8px;border-radius:4px;background:#30363d}
.m-GET{background:#1f6feb}.m-POST{background:#238636}.m-WEBSOCKET{background:#8957e5}.m-TOOL{background:#9e6a03}
.fields,.t{color:var(--dim);font-size:14px}
.goober{border:1px solid var(--line);border-radius:10px;padding:4px 16px 10px;margin:14px 0;background:var(--panel)}
.goober h3{margin-top:12px}
.pn{display:flex;justify-content:space-between;gap:10px;margin-top:50px;padding-top:18px;border-top:1px solid #21262d}
.pn a{border:1px solid var(--line);border-radius:8px;padding:8px 14px}
footer{color:var(--dim);font-size:13px;margin-top:30px}
#menu{display:none}
@media(max-width:860px){.layout{grid-template-columns:1fr}aside{position:fixed;z-index:5;width:290px;transform:translateX(-100%);
 transition:transform .2s;box-shadow:0 0 40px #000}aside.open{transform:none}
 #menu{display:inline-block;position:sticky;top:8px;z-index:6;background:var(--panel);border:1px solid var(--line);color:var(--fg);
 border-radius:6px;padding:5px 12px;font-size:15px;margin-bottom:6px}}
@media(max-width:640px){
 pre{white-space:pre-wrap;overflow-wrap:anywhere}
 .tw{overflow:visible}.tw table,.tw tbody,.tw tr,.tw td,table.kv,table.kv tbody,table.kv tr,table.kv th,table.kv td{display:block;width:auto}
 .tw thead,.tw tr:has(th){display:none}
 .tw tr{border:1px solid #21262d;border-radius:8px;padding:6px 10px;margin:8px 0}
 .tw td{border:none;padding:3px 0;overflow-wrap:anywhere}
 .tw td[data-th]::before{content:attr(data-th);display:block;color:var(--dim);font-size:11px;text-transform:uppercase;letter-spacing:.04em}
 table.kv tr{border-bottom:1px solid #21262d;padding:4px 0}table.kv th,table.kv td{border:none;padding:2px 0}
 code{overflow-wrap:anywhere}}
"""

JS = """
const idx = %s;
// phones: tables become cards; label each cell with its column heading
document.querySelectorAll('.tw table').forEach(t => {
  const heads = [...t.querySelectorAll('tr:first-child th')].map(th => th.textContent.trim());
  t.querySelectorAll('tr').forEach(tr => [...tr.children].forEach((td, i) => { if (td.tagName === 'TD' && heads[i]) td.dataset.th = heads[i]; }));
});
const q = document.getElementById('q'), res = document.getElementById('results'), nav = document.getElementById('nav');
q.addEventListener('input', () => {
  const t = q.value.trim().toLowerCase();
  nav.style.display = t ? 'none' : ''; res.innerHTML = '';
  if (!t) return;
  const words = t.split(/\\s+/);
  const hits = idx.filter(e => words.every(w => (e.t + ' ' + e.x).toLowerCase().includes(w))).slice(0, 25);
  res.innerHTML = hits.length ? hits.map(e => `<a href="${e.u}">${e.t}<small>${e.p}</small></a>`).join('')
    : '<a>No results</a>';
});
document.getElementById('menu').onclick = () => document.querySelector('aside').classList.toggle('open');
"""


def page_html(stem, title, body, tocs, search_json):
    nav = []
    for s, t in PAGES:
        cur = " class='cur'" if s == stem else ""
        nav.append(f"<a href='{s}.html'{cur}>{esc(t)}</a>")
        if s == stem and tocs[s]:
            nav.append("<div class='toc'>" + "".join(f"<a href='#{a}'>{esc(h)}</a>" for a, h in tocs[s]) + "</div>")
    i = [s for s, _ in PAGES].index(stem)
    prev = f"<a href='{PAGES[i-1][0]}.html'>← {esc(PAGES[i-1][1])}</a>" if i else "<span></span>"
    nxt = f"<a href='{PAGES[i+1][0]}.html'>{esc(PAGES[i+1][1])} →</a>" if i + 1 < len(PAGES) else "<span></span>"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · Goober Swarm docs</title>
<link rel="canonical" href="{HOME}docs/{stem}.html">
<script>if (location.hostname === 'goober-swarm.github.io') location.replace('{HOME}docs/{stem}.html' + location.search + location.hash);</script>
<link rel="icon" href="../favicon.ico" sizes="16x16 32x32 48x48"><link rel="icon" href="../icon-192.png" type="image/png" sizes="192x192">
<link rel="apple-touch-icon" href="../apple-touch-icon.png"><style>{CSS}</style></head>
<body><div class="layout">
<aside><a class="brand" href="index.html"><img src="../img/logo-dark-mark.png" width="28" height="28" alt="">GOOBER SWARM</a><div class="ver">documentation</div>
<input id="q" type="search" placeholder="Search the docs…" aria-label="Search">
<div id="results"></div><nav id="nav">{''.join(nav)}</nav></aside>
<main><button id="menu" aria-label="Menu">☰ Menu</button>
<div class="crumbs"><span><a href="../index.html">Goober Swarm</a> » <a href="index.html">Docs</a> » {esc(title)}</span>
<a href="{REPO}/blob/main/docs-src/{stem}.md">Edit on GitHub</a></div>
<h1 id="top">{esc(title)}</h1>
{body}
<div class="pn">{prev}{nxt}</div>
<footer>Generated by <a href="{REPO}/blob/main/scripts/gen_docs.py"><code>scripts/gen_docs.py</code></a> from
<code>docs-src/</code> and the source code. <a href="{REPO}">GitHub</a></footer>
</main></div><script>{JS % search_json}</script></body></html>
"""


# ---------- the website's Goober-dex gallery (docs/index.html, between GALLERY markers) ----------
# A port of colorOf()/avatar() in orchestrator/static/index.html, so the site shows the same faces as the app.
def _hash(n: str) -> int:
    h = 7
    for ch in n: h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h


def goober_color(i: int) -> str:
    return f"hsl({round((i * 137.508 + 20) % 360)},75%,64%)"


def goober_svg(n: str, c: str) -> str:
    r = _hash(n); b = lambda k: (r >> k) & 3
    eyes = [[32], [24, 40], [20, 32, 44], [26, 38]][b(0)]; ey = 30 + b(2) * 2; big = 7 if b(4) == 0 else 5.5
    body = [f'<ellipse cx="32" cy="38" rx="24" ry="21" fill="{c}"/>',
            f'<path d="M8 58c0-30 10-46 24-46s24 16 24 46z" fill="{c}"/>',
            f'<rect x="9" y="16" width="46" height="42" rx="16" fill="{c}"/>',
            f'<path d="M32 10c14 0 24 12 24 26 0 16-10 24-24 24S8 52 8 36c0-14 10-26 24-26z" fill="{c}"/>'][b(6)]
    top = [f'<path d="M24 16l-4-10M40 16l4-10" stroke="{c}" stroke-width="3"/><circle cx="20" cy="6" r="3" fill="{c}"/><circle cx="44" cy="6" r="3" fill="{c}"/>',
           f'<path d="M14 22l-6-12 14 6zM50 22l6-12-14 6z" fill="{c}"/>', "",
           f'<path d="M22 14q10-12 20 0" stroke="{c}" stroke-width="4" fill="none"/>'][b(8)]
    mouth = ['<path d="M24 48q8 7 16 0" stroke="#0d1117" stroke-width="2.5" fill="none"/>',
             '<ellipse cx="32" cy="49" rx="5" ry="4" fill="#0d1117"/>',
             '<path d="M23 48h18" stroke="#0d1117" stroke-width="2.5"/><path d="M28 48v4h4v-4" fill="#fff"/>',
             '<path d="M24 50q4-5 8 0t8 0" stroke="#0d1117" stroke-width="2.5" fill="none"/>'][b(10)]
    look = (b(12) - 1.5) * 1.2
    eye = "".join(f'<circle cx="{x}" cy="{ey}" r="{big}" fill="#fff"/><circle cx="{x + look:g}" cy="{ey + 1}" r="{big * .45:g}" fill="#0d1117"/>' for x in eyes)
    return f'<svg viewBox="0 0 64 64" aria-hidden="true">{top}{body}{eye}{mouth}</svg>'


def gen_gallery() -> str:
    cards = []
    for i, c in enumerate(agents.ROSTER):
        col = goober_color(i)
        cli, _, model = c.provider.partition("·")
        model = re.sub(r"\s*🔍.*$", "", model).strip() or (c.model or "")
        chips = [f'<span class="ty" style="background:{"#ffb86b" if c.tier == "paid" else "#b9fbc0"}">{TIER_LABEL[c.tier]}</span>',
                 f'<span class="ty" style="background:{col}">{esc(cli.strip())}</span>']
        if model: chips.append(f'<span class="ty">{esc(model)}</span>')
        if c.session_cmd or c.oc_session: chips.append('<span class="ty" style="background:#8ac926">● session</span>')
        if c.logs_prompts: chips.append('<span class="ty" style="background:#ffca3a">🔍 logs prompts</span>')
        if c.image_args: chips.append('<span class="ty" style="background:#bde0fe">🖼 takes images</span>')
        signin = f"needs {c.requires_env}" if c.requires_env else "account login" if c.auth_hint else "no sign-in"
        cards.append(f"""  <a class="dexcard" href="docs/goobers.html#{c.name.lower()}" style="--c:{col}">
    <span class="no">#{i + 1:03d}</span><div class="pic">{goober_svg(c.name, col)}</div>
    <b class="nm">{c.name}</b><div class="tys">{''.join(chips)}</div>
    <p>“{esc(c.talents)}”</p><small>🔑 {esc(signin)} · context {c.max_turns} turns</small></a>""")
    return "\n".join(cards)


GALLERY = (SITE / "index.html", "<!-- GALLERY:START (generated by scripts/gen_docs.py) -->", "<!-- GALLERY:END -->")


def site_html() -> str:
    path, a, b = GALLERY
    s = path.read_text()
    i, j = s.index(a) + len(a), s.index(b)
    return s[:i] + "\n" + gen_gallery() + "\n" + s[j:]


def build() -> dict:
    bodies, tocs, index = {}, {}, []
    for stem, title in PAGES:
        md = (SRC / f"{stem}.md").read_text()
        md = re.sub(r"\{\{(\w+)\}\}", lambda m: GEN[m.group(1)]() if m.group(1) in GEN else m.group(0), md)
        toc: list = []
        body = markdown(md, toc)
        bodies[stem], tocs[stem] = body, toc
        # search index: one entry per h2/h3/endpoint/goober section
        for m in re.finditer(r'<(h2|h3|div class="(?:endpoint|goober)") id="([\w-]+)">([\s\S]*?)(?=<h2 |<h3 |<div class="(?:endpoint|goober)"|$)', body):
            text = re.sub(r"<[^>]+>", " ", m.group(3))
            text = re.sub(r"\s+", " ", html.unescape(text)).replace("¶", "").strip()
            index.append({"u": f"{stem}.html#{m.group(2)}", "p": title, "t": text[:70], "x": text[:400]})
    sj = json.dumps(index, ensure_ascii=False)
    return {f"{s}.html": page_html(s, t, bodies[s], tocs, sj) for s, t in PAGES}


def main():
    if not (SITE / "index.html").exists():
        sys.exit(f"website not found at {SITE}\nclone it next to this repo:\n"
                 "  git clone https://github.com/goober-swarm/goober-swarm.github.io ../goober-swarm.github.io\n"
                 "or set GOOBER_SITE to its docs/ folder")
    files = build()
    site = site_html()
    if "--check" in sys.argv:
        stale = [n for n, c in files.items() if not (OUT / n).exists() or (OUT / n).read_text() != c]
        if GALLERY[0].read_text() != site: stale.append("docs/index.html (gallery)")
        if stale: print("docs out of date:", ", ".join(stale), "\nrun: python3 scripts/gen_docs.py"); sys.exit(1)
        print("docs up to date"); return
    OUT.mkdir(parents=True, exist_ok=True)
    for n, c in files.items(): (OUT / n).write_text(c)
    GALLERY[0].write_text(site)
    print(f"wrote {len(files)} pages to {OUT} and the gallery in {GALLERY[0]}")


if __name__ == "__main__":
    main()
