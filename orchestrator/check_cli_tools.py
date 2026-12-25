"""Which tools do the AI CLIs offer their model (#351)? Starts Claude Code, Grok and Codex exactly as the swarm does, but talking to
a made-up provider on this machine that writes down what they send. No account is needed. Exit code 1 if a CLI offers more
than it should. Run: python3 check_cli_tools.py   Standard library only.
"""
import json, os, re, shutil, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import agents

# Goober -> (environment that points its CLI at us, extra arguments, tools it may offer)
def cases(url):
    codex = ["-c", 'model_provider="check"', "-c", 'model_providers.check.name="check"', "-c", 'model_providers.check.wire_api="responses"',
             "-c", f'model_providers.check.base_url="{url}/v1"']
    return {"SNARF": ({"ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "x"}, [], {"Read", "DeferredToolPlaceholder"}),
            "GRONK": ({"XAI_API_KEY": "x", "GROK_DISABLE_AUTOUPDATER": "1", **{k: url + "/v1" for k in (
                "XAI_BASE_URL", "XAI_API_BASE_URL", "GROK_XAI_API_BASE_URL")}}, [], {"read_file", "session_title"}),
            "CHONK": ({}, codex, None)}   # Codex writes its tools as text: checked for the names of what runs commands or opens sites


def main() -> int:
    seen = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def answer(self, code, body):
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)

        def do_GET(self): self.answer(200, b'{"data": [], "models": []}')

        def do_POST(self):
            seen.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            self.answer(400, b'{"type": "error", "error": {"type": "invalid_request_error", "message": "just checking"}}')
    web = ThreadingHTTPServer(("127.0.0.1", 0), Provider); web.daemon_threads = True
    threading.Thread(target=web.serve_forever, daemon=True).start()
    bad, roster = 0, {c.name: c for c in agents.ROSTER}
    for name, (env, extra, allowed) in cases(f"http://127.0.0.1:{web.server_port}").items():
        cmd = [x.replace("{prompt}", "hi") for x in roster[name].cmd]
        if not shutil.which(cmd[0]): print(f"FAIL  {name}: {cmd[0]} is not installed"); bad += 1; continue
        seen.clear()
        with tempfile.TemporaryDirectory() as d:
            env = {"HOME": d, "PATH": os.environ["PATH"], "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1", **env}
            try: p = subprocess.run(cmd[:-1] + extra + cmd[-1:] if extra else cmd, cwd=d, env=env, capture_output=True, text=True, timeout=40, stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired: p = None      # it keeps retrying: what it sent is enough
        tools, text = set(), ""
        for body in seen:
            try: req = json.loads(body)
            except ValueError: continue
            text += json.dumps([req.get("tools"), req.get("input")])
            tools |= {t.get("name") or t.get("type") or (t.get("function") or {}).get("name") for t in req.get("tools") or []}
        if allowed is None: tools = set(re.findall(r"### `(exec_command|shell|shell_command|web_search|web__\w+)`|\"type\": \"(?:local_shell|web_search)\"", text))
        extra_tools = tools - (allowed or set())
        ok = bool(text) and not extra_tools
        bad += not ok
        print(f"{'ok   ' if ok else 'FAIL '} {name} ({cmd[0]}): " + ("nothing reached the made-up provider: "
              + ((p.stdout + p.stderr)[-600:] if p else "timeout") if not text else f"offers {sorted(tools) or 'none of its shell or web tools'}"), flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
