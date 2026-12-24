"""The web app's page in front of a real Verse, for browser tests: no FastAPI, and one asyncio loop with fake_link.py.

`steps` are what happens outside the page. The browser script asks for one with POST /test/<name>."""
import asyncio
import json
import mimetypes
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

STATIC = Path(__file__).resolve().parents[1] / "static"

async def _room(v, b): return {"room": await v.start_room(b["friend"], b["topic"])}


#: The Gooberverse part of main.py: (method, path) -> what it calls on the Verse.
ROUTES = [
    ("POST", r"/api/verse/me", lambda v, b: v.set_me(b["name"], b["color"], b["line"])),
    ("POST", r"/api/verse/invite", lambda v, b: {"link": v.invite()}),
    ("POST", r"/api/verse/join", lambda v, b: v.join(b["link"])),
    ("GET", r"/api/verse/said", lambda v, b: v.goobers_said()),
    ("POST", r"/api/verse/plaza", lambda v, b: v.set_plaza(b["on"], b["talk"], b["per_hour"])),
    ("GET", r"/api/verse/rooms/([^/]+)", lambda v, b, i: v.thread(i)),
    ("DELETE", r"/api/verse/rooms/([^/]+)", lambda v, b, i: v.close_room(i)),
    ("POST", r"/api/verse/rooms", lambda v, b: _room(v, b)),
    ("POST", r"/api/verse/rooms/([^/]+)/say", lambda v, b, i: v.say(i, b["text"])),
    ("POST", r"/api/verse/friends/([^/]+)/talk", lambda v, b, i: v.set_talk(i, b["on"], b.get("per_hour", 20), b.get("rounds", 4))),
    ("DELETE", r"/api/verse/friends/([^/]+)", lambda v, b, i: v.remove(i)),
    ("POST", r"/api/verse/help-preview", lambda v, b: v.help_preview(b["brief"], b["files"], b["whole"])),
    ("POST", r"/api/verse/friends/([^/]+)/help", lambda v, b, i: v.ask_help(i, b["brief"], b["files"], b["whole"], b.get("room", ""), b.get("seen", ""))),
    ("POST", r"/api/verse/requests/([^/]+)", lambda v, b, i: v.decide(i, b["accept"])),
    ("POST", r"/api/verse/help/([^/]+)", lambda v, b, i: v.decide_help(i, b["accept"])),
    ("GET", r"/api/verse/asks/([^/]+)", lambda v, b, i: v.ask_detail(i)),
    ("POST", r"/api/verse/asks/([^/]+)/apply", lambda v, b, i: v.apply_help(i)),
    ("POST", r"/api/verse/asks/([^/]+)/back", lambda v, b, i: v.send_back(i, b["comment"])),
    ("DELETE", r"/api/verse/list/([^/]+)/([^/]+)", lambda v, b, kind, i: v.dismiss(kind, i)),
    ("POST", r"/api/verse/plaza/say", lambda v, b: v.plaza_say(b["text"], label=b["label"])),
    ("POST", r"/api/verse/plaza/invite/([^/]+)", lambda v, b, i: v.plaza_invite(i)),
    ("POST", r"/api/verse/plaza/mute/([^/]+)", lambda v, b, i: v.mute(i, b["mute"])),
    ("POST", r"/api/verse/plaza/invites/([^/]+)", lambda v, b, i: v.plaza_invite_answer(i, b["accept"])),
]


class Web:
    def __init__(self, side, steps: dict):
        self.side, self.steps, self.calls = side, steps, []

    async def start(self) -> str:
        self.server = await asyncio.start_server(self._one, "127.0.0.1", 0)
        return "http://127.0.0.1:%d" % self.server.sockets[0].getsockname()[1]

    def stop(self): self.server.close()

    def status(self) -> dict:
        return {"active_repo": str(self.side.repo), "github": {}, "verse": self.side.verse.state(), "agents": [], "tasks": [], "feed": [],
                "enabled": True, "settings": {"run_allow": [], "allowed_repositories": []}, "pending_runs": [], "env": {}, "registry": {}, "devices": {"why": "off", "devices": [], "waiting": [], "links": []}}

    async def _answer(self, method: str, path: str, body: dict):
        if path == "/api/auth/session": return {"csrf_token": "C"}
        if path == "/api/status": return self.status()
        if m := re.fullmatch(r"/test/(\w+)", path): await self.steps[m[1]](); return {}
        for how, pattern, call in ROUTES:
            if how == method and (m := re.fullmatch(pattern, path)):
                self.calls.append((method, path))
                out = call(self.side.verse, body, *map(unquote, m.groups()))
                if asyncio.iscoroutine(out): out = await out
                return {"output": out} if isinstance(out, str) else out or {}
        return None

    async def _one(self, reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            method, target, _ = head.split("\r\n")[0].split(" ")
            size = re.search(r"(?im)^content-length: (\d+)", head)
            raw = await reader.readexactly(int(size[1])) if size else b""
            path, code, kind = urlsplit(target).path, 200, "application/json"
            try:
                out = await self._answer(method, path, json.loads(raw or b"{}") or {})
                data = json.dumps(out if out is not None else {"detail": "not in this test"}).encode()
            except (ValueError, RuntimeError) as e: code, data, out = 400, json.dumps({"detail": str(e)}).encode(), {}
            if out is None:
                file = STATIC / {"/": "index.html", "/m": "mobile.html"}.get(path, path.replace("/m/", "phone/", 1).lstrip("/"))
                if method == "GET" and file.is_file(): kind, data = mimetypes.guess_type(file)[0] or "text/plain", file.read_bytes()
                elif not path.startswith("/api/"): code = 404
            writer.write(f"HTTP/1.1 {code} -\r\nContent-Type: {kind}; charset=utf-8\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode() + data)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError): pass
        finally: writer.close()
