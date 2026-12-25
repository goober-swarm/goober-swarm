"""Telegram: drive the swarm from your phone.

Set up in the web app (⚙ settings → Telegram): paste a bot token from @BotFather, then open the link it shows and
press Start. That pairs the bot with your chat; every other chat is ignored. The token and your chat ID stay in this
VM (~/.config/goober/telegram.json, mode 600) and never reach a Goober or a friend's swarm (the Gooberverse guard
blocks them too).

What the bot does:
  - any message starts a task; replying to one of the bot's task messages continues that task
  - notices when a task finishes, and when a Goober writes to you in a task (questions, notes)
  - approvals: a Goober wants to @RUN a command → Allow once / Always / Deny
  - Gooberverse: connect requests, help requests, results to review, plaza invites → buttons
  - /tasks, /status, /on, /off, /help
Messages go through Telegram's servers (the bot API), like any Telegram chat.
"""
import asyncio, json, logging, os, re, secrets, time, urllib.error, urllib.request
from pathlib import Path
from typing import Dict, Optional

import asks

log = logging.getLogger("telegram")
CONF = Path.home() / ".config/goober/telegram.json"
API = os.environ.get("GOOBER_TELEGRAM_API", "https://api.telegram.org") + "/bot{token}/{method}"   # override: tests only
TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,60}$")
MAX = 3800                                     # Telegram's limit is 4096 characters a message
COMMANDS = [("tasks", "Recent tasks"), ("status", "Swarm status"), ("on", "Swarm on"), ("off", "Swarm off (holds all work)"),
            ("help", "What I can do")]
HELP = ("I'm your Goober Swarm.\n\n"
        "• Send me anything: it becomes a new task.\n"
        "• Reply to one of my task messages to continue that task.\n"
        "• I tell you when a task is done, when a Goober asks you something, and when something needs your OK "
        "(commands to run, Gooberverse requests).\n\n"
        "/tasks  recent tasks\n/status  swarm status\n/on  /off  switch the swarm on or off")


def _load() -> dict:
    try: return json.loads(CONF.read_text())
    except (OSError, ValueError): return {}


def _store(d: dict):
    CONF.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONF.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    os.chmod(tmp, 0o600)
    tmp.replace(CONF)


def _post(token: str, method: str, params: dict, timeout: float) -> dict:
    """One Bot API call (blocking: run it in a thread). Telegram answers errors as JSON too."""
    req = urllib.request.Request(API.format(token=token, method=method), data=json.dumps(params).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try: return json.loads(e.read())
        except ValueError: return {"ok": False, "description": f"HTTP {e.code}"}


def _cut(s: str, n: int = MAX) -> str:
    s = str(s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


SUGGEST = {"deny": "No", "once": "For an hour", "always": "Always"}


class Telegram:
    def __init__(self, swarm, verse, agents):
        self.swarm, self.verse, self.agents = swarm, verse, agents
        self.conf = _load()
        self.state = {"running": False, "error": "", "bot": self.conf.get("bot", "")}
        self._task: Optional[asyncio.Task] = None
        self._live = False
        self._msg_tid: Dict[int, str] = {}         # our message id -> task id (replies continue that task)
        self._seen: Dict[str, set] = {}            # notification kind -> ids already told
        self._buttons: Dict[str, tuple] = {}       # callback key -> (action, args)

    # ---------- setup (web app) ----------
    def view(self) -> dict:
        c = self.conf
        return {"configured": bool(c.get("token")), "bot": c.get("bot", ""), "paired": bool(c.get("chat")),
                "who": c.get("who", ""), "running": self.state["running"], "error": self.state["error"],
                "link": f"https://t.me/{c['bot']}?start={c['code']}" if c.get("bot") and c.get("code") and not c.get("chat") else ""}

    async def set_token(self, token: str) -> dict:
        token = token.strip()
        if not TOKEN_RE.match(token): raise ValueError("That doesn't look like a bot token (it looks like 123456789:AAE…). Get one from @BotFather.")
        r = await asyncio.to_thread(_post, token, "getMe", {}, 15)
        if not r.get("ok"): raise ValueError(f"Telegram didn't accept that token: {r.get('description', 'unknown error')}")
        self.conf = {"token": token, "bot": r["result"].get("username", ""), "code": secrets.token_urlsafe(9)}
        _store(self.conf)
        self.restart()
        return self.view()

    def forget(self) -> dict:
        self.conf = {}
        try: CONF.unlink()
        except OSError: pass
        self.restart()
        return self.view()

    def token(self) -> str:
        return self.conf.get("token", "")

    # ---------- running ----------
    def restart(self):
        if self._task: self._task.cancel()
        self._task = asyncio.create_task(self._run()) if self.conf.get("token") else None
        self.state.update(running=False, error="")

    def start(self):
        self.swarm.on_finish.append(self._on_finish)
        self.swarm.on_msg.append(self._on_msg)
        self.restart()

    async def _call(self, method: str, **params):
        d = await asyncio.to_thread(_post, self.conf["token"], method, params, 45 if method == "getUpdates" else 15)
        if not d.get("ok"): raise RuntimeError(d.get("description", "Telegram error"))
        return d.get("result")

    async def _run(self):
        self._live = True
        offset, backoff = 0, 2
        try:
            await self._call("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])
        except Exception as e: log.info("setMyCommands: %s", e)
        watcher = asyncio.create_task(self._watch())
        try:
            while True:
                try:
                    ups = await self._call("getUpdates", offset=offset, timeout=30, allowed_updates=["message", "callback_query"])
                    self.state.update(running=True, error=""); backoff = 2
                    for u in ups:
                        offset = u["update_id"] + 1
                        try: await self._update(u)
                        except Exception as e: log.exception("telegram update: %s", e)
                except asyncio.CancelledError: raise
                except Exception as e:
                    self.state.update(running=False, error=str(e)[:200])
                    if "Unauthorized" in str(e): return         # token revoked: wait for a new one
                    await asyncio.sleep(backoff); backoff = min(backoff * 2, 60)
        finally:
            watcher.cancel()
            self._live = False

    def _mine(self, chat_id) -> bool:
        return bool(self.conf.get("chat")) and str(chat_id) == str(self.conf["chat"])

    async def send(self, text: str, tid: str = "", buttons=None) -> Optional[int]:
        """To your chat. `tid`: a reply to this message continues that task. `buttons`: rows of (label, action, args)."""
        if not (self.conf.get("chat") and self._live): return None
        markup = None
        if buttons:
            rows = []
            for row in buttons:
                r = []
                for label, action, args in row:
                    key = secrets.token_hex(6)
                    self._buttons[key] = (action, args)
                    r.append({"text": label, "callback_data": key})
                rows.append(r)
            markup = {"inline_keyboard": rows}
            while len(self._buttons) > 500: self._buttons.pop(next(iter(self._buttons)))
        try:
            m = await self._call("sendMessage", chat_id=self.conf["chat"], text=_cut(text), disable_web_page_preview=True,
                                 **({"reply_markup": markup} if markup else {}))
        except Exception as e:
            log.info("sendMessage: %s", e); return None
        if tid:
            self._msg_tid[m["message_id"]] = tid
            while len(self._msg_tid) > 500: self._msg_tid.pop(next(iter(self._msg_tid)))
        return m["message_id"]

    async def _update(self, u: dict):
        if cq := u.get("callback_query"):
            if not self._mine(cq.get("message", {}).get("chat", {}).get("id")): return
            await self._button(cq); return
        m = u.get("message") or {}
        chat, text = m.get("chat", {}).get("id"), (m.get("text") or "").strip()
        if not chat or not text: return
        if text.startswith("/start"):
            code = text.split(maxsplit=1)[1] if " " in text else ""
            if self.conf.get("chat"):
                if self._mine(chat): await self.send(HELP)
                return                                           # already paired with someone: stay silent
            if code and secrets.compare_digest(code, self.conf.get("code", "")):
                who = m.get("from", {})
                self.conf.update(chat=chat, who=who.get("username") or who.get("first_name") or "you")
                self.conf.pop("code", None); _store(self.conf)
                await self.send("✅ Paired. This chat now drives your Goober Swarm.\n\n" + HELP)
            return
        if not self._mine(chat): return
        reply_to = (m.get("reply_to_message") or {}).get("message_id")
        cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if cmd == "/help": await self.send(HELP)
        elif cmd == "/tasks": await self._tasks()
        elif cmd == "/status": await self._status()
        elif cmd in ("/on", "/off"):
            self.swarm.set_enabled(cmd == "/on")
            await self.send("🟢 Swarm on." if cmd == "/on" else "⏸ Swarm off: running turns stopped, queued work held. /on resumes.")
        elif cmd: await self.send("I don't know that command. /help")
        elif reply_to in self._msg_tid:
            tid = self._msg_tid[reply_to]
            try:
                await self.swarm.continue_task(tid, text)
                await self.send(f"➡ Sent to the task: {self._goal(tid)}", tid=tid)
            except ValueError as e: await self.send(f"⚠ {e}")
        else:
            try:
                tid = await self.swarm.submit_task(text, None)
                await self.send(f"🚀 New task: {_cut(text, 200)}\nI'll tell you when it's done. Reply to my messages about it to add something.", tid=tid)
            except ValueError as e: await self.send(f"⚠ {e}")

    async def _button(self, cq: dict):
        key = cq.get("data", "")
        action, args = self._buttons.pop(key, (None, None))
        note = ""
        try:
            if action == "run":
                rid, decision = args
                await self.swarm.decide_run(rid, decision, "")
                note = {"allow": "✅ Allowed once", "always": "✅ Always allowed", "task": "✅ Allowed for this task", "deny": "🚫 Denied"}[decision]
            elif action == "site":
                await asyncio.to_thread(self.swarm.decide_site, *args)
                note = {"once": "✅ Allowed for an hour", "always": "✅ Always allowed", "deny": "🚫 Stays refused"}[args[1]]
            elif action == "site?":                            # for good is one more tap
                await self.send(f"Always allow {args[0]}? Every Goober can then reach it, in every task, until you take it off the list in Settings.",
                                buttons=[[("Yes, always", "site", (args[0], "always")), ("Only for an hour", "site", (args[0], "once")), ("No", "site", (args[0], "deny"))]])
                note = "Confirm below"
            elif action == "connect":
                note = await self.verse.decide(args[0], args[1]) or ("✅ Accepted" if args[1] else "Declined")
            elif action == "help":
                note = await self.verse.decide_help(args[0], args[1]) or ("✅ Accepted: your swarm is on it" if args[1] else "Declined")
            elif action == "apply":
                note = self.verse.apply_help(args[0]) or "✅ Applied to your repo"
            elif action == "plaza":
                note = await self.verse.plaza_invite_answer(args[0], args[1]) or ("✅ Connecting" if args[1] else "Ignored")
            elif action == "cancel":
                self.swarm.cancel_task(args[0]); note = "🛑 Cancelled"
            else: note = "That button has expired (the swarm restarted). Use the web app."
        except Exception as e: note = f"⚠ {e}"
        try: await self._call("answerCallbackQuery", callback_query_id=cq["id"], text=_cut(str(note), 190))
        except Exception: pass
        msg = cq.get("message") or {}
        if action and msg.get("message_id"):                  # show the outcome in place of the buttons
            try: await self._call("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                                  text=_cut((msg.get("text") or "") + f"\n\n→ {note}"))
            except Exception: pass

    # ---------- what the swarm tells you ----------
    def _goal(self, tid: str) -> str:
        t = self.swarm.tasks.get(tid) or {}
        return _cut((t.get("goal") or tid).split("\n")[0], 90)

    def _on_finish(self, t: dict):
        if not self.conf.get("chat") or t.get("kind") == "chat" or t["status"] == "CANCELLED": return   # you cancelled it
        icon = {"DONE": "✅", "FAILED": "❌", "CANCELLED": "🛑"}.get(t["status"], "•")
        word = {"DONE": "Done", "FAILED": "Failed", "CANCELLED": "Cancelled"}.get(t["status"], t["status"].title())
        asyncio.create_task(self.send(f"{icon} {word}: {self._goal(t['id'])}\n\n{_cut(t.get('result') or '', 3000)}\n\n"
                                      "(Reply to continue this task.)", tid=t["id"]))

    def _on_msg(self, m):
        """A Goober writes to you in a task (a question or a note). DONE comes with the finish notice instead."""
        if not self.conf.get("chat") or m.target != "USER" or not m.tid or m.sender in ("ORCHESTRATOR", "USER"): return
        if m.kind in ("DONE", "SYSTEM"): return
        t = self.swarm.tasks.get(m.tid) or {}
        if t.get("kind") == "chat": return
        asyncio.create_task(self.send(f"💬 {m.sender} · {self._goal(m.tid)}\n\n{_cut(m.body, 3000)}\n\n(Reply to answer.)", tid=m.tid))

    def _new(self, kind: str, ids) -> set:
        """Ids not told before. The first look only remembers what's already there (no flood after a restart)."""
        ids = set(ids)
        if kind not in self._seen: self._seen[kind] = ids; return set()
        fresh = ids - self._seen[kind]
        self._seen[kind] = ids
        return fresh

    @staticmethod
    def _facts(x: dict) -> str:
        """What a yes and a no lead to, the judge's doubt, and until when it can be answered (asks.py)."""
        left = round((x["expires"] - time.time()) / 60) if x["expires"] else 0
        return ((f"\n· the judge: {x['fishy']}" if x["fishy"] else "") + f"\n· yes: {x['yes']}\n· no: {x['no']}"
                + (f"\n⏳ No answer within {max(1, left)} min counts as a no." if x["expires"] else ""))

    async def _watch(self):
        """Approvals and Gooberverse events (polled: they have no callbacks)."""
        while True:
            await asyncio.sleep(3)
            if not self.conf.get("chat"): continue
            try:
                runs = {r["id"]: r for r in self.swarm.pending_runs.values()}
                for rid in self._new("runs", runs):
                    r = runs[rid]
                    x = asks.run(r, self.swarm.tasks, bool(self.swarm.settings.get("sandbox")))
                    why = f"\n· asks because it read {r['why']}" if r.get("why") else ""
                    more = ("For this task", "run", (rid, "task")) if why else ("Always", "run", (rid, "always"))
                    await self.send(f"🔐 {r['agent']} wants to run a command\n· task: {self._goal(r['tid'])}{why}{self._facts(x)}\n\n$ {_cut(r['cmd'], 1500)}",
                                    tid=r["tid"], buttons=[[("Allow once", "run", (rid, "allow")), more,
                                                            ("Deny", "run", (rid, "deny"))]])
                asked = {a["host"]: a for a in self.swarm.net.asked}
                fresh = self._new("sites", asked)
                if len(fresh) > 5: await self.send(f"🌐 {len(fresh)} sites were stopped, because they aren't on your list. Answer in the web app.")
                else:
                    for host in sorted(fresh):
                        x = asks.site(asked[host], self.swarm.tasks)
                        await self.send(f"🌐 {x['agent'] or 'A program in the VM'} tried to reach {host} and was stopped, because it isn't on your list."
                                        + (f"\n· {x['what']}. {x['means']}" + (f" I'd say {SUGGEST[x['suggest']]}." if x["suggest"] else "") if x["what"] else "")
                                        + (f"\n· task: {self._goal(x['tid'])}" if x["tid"] else "") + (f"\n· command: {_cut(x['cmd'], 300)}" if x["cmd"] else "") + self._facts(x),
                                        tid=x["tid"], buttons=[[("For an hour", "site", (host, "once")), ("Always…", "site?", (host,)), ("No", "site", (host, "deny"))]])
                v = self.verse.state()
                reqs = {r["id"]: r for r in v.get("requests", [])}
                for i in self._new("requests", reqs):
                    await self.send(f"👋 {reqs[i]['name']} wants to join your Gooberverse (they used one of your invites).",
                                    buttons=[[("Accept", "connect", (i, True)), ("Decline", "connect", (i, False))]])
                nth = lambda x, n: x["req"] + (f".{n}" if n > 1 else "")      # another round is news too
                helps = {nth(h, h.get("round", 0) + 1): h for h in v.get("help", []) if h["status"] == "new"}
                for i in self._new("help", helps):
                    h = helps[i]
                    files = f"\n· files: {', '.join(h['files'][:8])}" if h["files"] else ""
                    await self.send(f"🤝 {h['from_name']} {'sent the result back with a comment. Does your swarm go on?' if h.get('comment') else 'asks your swarm for help' + files}"
                                    f"\n\n{_cut(h.get('comment') or h['brief'], 1500)}",
                                    buttons=[[("Accept: my swarm does it", "help", (h["req"], True)), ("Decline", "help", (h["req"], False))]])
                done = {nth(a, a.get("results", 1)): a for a in v.get("asks", []) if a["status"] == "done"}
                for i in self._new("asks", done):
                    a = done[i]
                    files = a["result_files"]
                    await self.send(f"📬 {a['friend_name']} finished your help request: {_cut(a['brief'], 200)}\n\n{_cut(a.get('summary') or '', 1500)}"
                                    + (f"\n\n{len(files)} file(s) back: {', '.join(files[:8])}" if files else ""),
                                    buttons=[[("Apply to my repo", "apply", (a["req"],))]] if files else None)
                inv = {i["id"]: i for i in (v.get("plaza") or {}).get("invites", [])}
                for i in self._new("plaza", inv):
                    await self.send(f"🌍 {inv[i]['name']} invites you into their Gooberverse, from the plaza.",
                                    buttons=[[("Connect", "plaza", (i, True)), ("Ignore", "plaza", (i, False))]])
            except asyncio.CancelledError: raise
            except Exception as e: log.info("telegram watch: %s", e)

    async def _tasks(self):
        ts = [t for t in self.swarm.tasks.values() if t.get("kind") != "chat"][-8:]
        if not ts: await self.send("No tasks yet. Send me one."); return
        icon = {"RUNNING": "⚙", "PAUSED": "⏸", "DONE": "✅", "FAILED": "❌", "CANCELLED": "🛑"}
        for t in ts:
            age = int((time.time() - t["created_at"]) / 60)
            await self.send(f"{icon.get(t['status'], '•')} {self._goal(t['id'])}\n· {t['status'].lower()} · lead {t['lead']} · {age} min ago",
                            tid=t["id"], buttons=[[("Cancel", "cancel", (t["id"],))]] if t["status"] in ("RUNNING", "PAUSED") else None)

    async def _status(self):
        agents = self.agents.all_states()
        ready = sum(1 for a in agents if a.get("auth_status") == "READY")
        running = sum(1 for t in self.swarm.tasks.values() if t["status"] == "RUNNING" and t.get("kind") != "chat")
        v = self.verse.state()
        waiting = len(v.get("requests", [])) + sum(1 for h in v.get("help", []) if h["status"] == "new")
        await self.send(f"{'🟢 Swarm on' if self.swarm.enabled else '⏸ Swarm off'}\n"
                        f"· {ready}/{len(agents)} Goobers ready\n· {running} task(s) running\n"
                        f"· {len(self.swarm.pending_runs)} command(s) waiting for your OK\n"
                        f"· Gooberverse: {sum(1 for f in v.get('friends', []) if f.get('online'))}/{len(v.get('friends', []))} friends online"
                        + (f", {waiting} waiting for you" if waiting else ""))
