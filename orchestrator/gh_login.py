"""Headless GitHub CLI device-code sign-in.

`gh auth login -w` wants a terminal and tries to open a browser, which the VM does not have. This runs it
without a TTY and with BROWSER=true, reads the one-time code and the device URL from its output, and keeps
the state (idle | waiting | ok | error). Once gh exits 0 it runs `gh auth setup-git`, so git uses the login
for private repos. Only one sign-in runs at a time; a second start returns the one already running.
"""
import os
import re
import subprocess
import threading
import time

CMD = ["gh", "auth", "login", "-h", "github.com", "-p", "https", "-w"]
SETUP_CMD = ["gh", "auth", "setup-git"]
CODE_RE = re.compile(r"one-time code:\s*([A-Za-z0-9]{4}-[A-Za-z0-9]{4})")
URL_RE = re.compile(r"(https://github\.com/login/device)")


class Login:
    """One headless `gh auth login`, with its state readable from any thread."""

    def __init__(self, popen=None, setup=None, timeout=20.0):
        self._popen = popen or (lambda args, **kw: subprocess.Popen(args, **kw))
        self._setup = setup or self._run_setup_git
        self._timeout = float(timeout)
        self._lock = threading.Lock()
        self._thread = None
        self._proc = None
        self._state = {"state": "idle", "code": "", "url": "", "error": ""}

    @staticmethod
    def _run_setup_git():
        res = subprocess.run(SETUP_CMD, capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            raise RuntimeError(f"`gh auth setup-git` exited with status {res.returncode}.")

    def view(self) -> dict:
        """A copy of the current state: {state, code, url, error}."""
        with self._lock:
            return dict(self._state)

    def start(self) -> dict:
        """Begin a sign-in (or return the running one). Missing `gh` is reported as state=error, not raised."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return dict(self._state)
            self._state = {"state": "waiting", "code": "", "url": "", "error": ""}
            env = dict(os.environ, BROWSER="true", NO_COLOR="1", GH_NO_UPDATE_NOTIFIER="1")
            try:
                proc = self._popen(CMD, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, bufsize=1, env=env,
                                   start_new_session=True)
            except OSError as e:
                self._state = {"state": "error", "code": "", "url": "",
                               "error": f"Couldn't start `gh auth login`: {e}"}
                return dict(self._state)
            self._proc = proc
            try:   # gh with these flags does not prompt, but a newline keeps it from waiting on stdin
                proc.stdin.write("\n")
                proc.stdin.flush()
                proc.stdin.close()
            except (OSError, ValueError):
                pass
            self._thread = threading.Thread(target=self._run, args=(proc,), daemon=True)
            self._thread.start()
            return dict(self._state)

    def _run(self, proc):
        timer = threading.Timer(self._timeout, self._timed_out, args=(proc,))
        timer.daemon = True
        timer.start()
        try:
            for line in proc.stdout or ():
                self._feed(line)
                with self._lock:
                    if self._state["code"] and self._state["url"]:
                        timer.cancel()
        except (OSError, ValueError):
            pass
        finally:
            timer.cancel()
        try:
            rc = proc.wait()
        except Exception:
            rc = -1
        with self._lock:
            if self._state["state"] == "error":
                return   # a timeout (or a clear error) already won
            code, url = self._state["code"], self._state["url"]
        if rc == 0:
            try:
                self._setup()
            except Exception as e:
                with self._lock:
                    self._state = {"state": "error", "code": code, "url": url,
                                   "error": f"Signed in, but git could not be set up to use the login: {e}"}
                return
            with self._lock:
                self._state = {"state": "ok", "code": code, "url": url, "error": ""}
        else:
            with self._lock:
                if self._state["state"] != "error":
                    self._state = {"state": "error", "code": code, "url": url,
                                   "error": f"`gh auth login` exited with status {rc}."}

    def _feed(self, line: str):
        code, url = CODE_RE.search(line), URL_RE.search(line)
        if not code and not url:
            return
        with self._lock:
            if code and not self._state["code"]:
                self._state["code"] = code.group(1)
            if url and not self._state["url"]:
                self._state["url"] = url.group(1)

    def _timed_out(self, proc):
        with self._lock:
            if self._state["state"] != "waiting" or (self._state["code"] and self._state["url"]):
                return
            self._state = {"state": "error", "code": self._state["code"], "url": self._state["url"],
                           "error": f"GitHub did not show a sign-in code within {self._timeout:g} s. "
                                    "Check that `gh` is installed in the VM and try again."}
        try:
            proc.kill()
        except Exception:
            pass


_login = Login()


def start() -> dict:
    """POST /api/git/auth: begin a sign-in, or return the one already running."""
    return _login.start()


def state() -> dict:
    """GET /api/git/auth: idle | waiting | ok | error, with the code and URL while waiting."""
    return _login.view()
