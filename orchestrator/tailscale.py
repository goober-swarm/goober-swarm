"""Tailscale: put the VM on your own tailnet, to open the swarm from your phone or laptop anywhere.

tailscaled is not limited by the VM's firewall, and whoever may control it can use it to connect anywhere (`tailscale nc`,
an exit node). So the VM's user can't reach it (#347): goober-tailscale.socket, run by root, answers four fixed words.
In a VM from before that, the VM's user is Tailscale's operator and runs the same commands itself. `up` starts a login
in the background; tailscaled finishes it once the user signs in at the URL it shows. The VM's own DNS is left alone
(--accept-dns=false). The web UI listens on every interface (port 5700), so the swarm is then at
http://<this machine's tailnet name>:5700 for every device on the tailnet and nobody else.
"""
import asyncio, json, os, shutil, socket, subprocess
from typing import Optional

HOSTNAME = "goober-swarm"
PORT = 5700
HELPER = "/run/goober-tailscale.sock"
UP = ("up", f"--hostname={HOSTNAME}", "--accept-dns=false")
_up: Optional[asyncio.Task] = None


def _done(args, out: str) -> subprocess.CompletedProcess:
    """The helper's answer: the command's output, and its exit code as the last line."""
    text, _, code = out.rstrip("\n").rpartition("\n")
    return subprocess.CompletedProcess(args, 0 if code == "0" else 1, text, "" if code == "0" else text)


def _run(*args: str, timeout: int = 15) -> subprocess.CompletedProcess:
    if not os.path.exists(HELPER):
        return subprocess.run(["tailscale", *args], capture_output=True, text=True, timeout=timeout)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(HELPER)
            s.sendall(args[0].encode() + b"\n")
            return _done(args, b"".join(iter(lambda: s.recv(65536), b"")).decode(errors="replace"))
    except socket.timeout as e:
        raise subprocess.TimeoutExpired(args, timeout) from e


async def _login() -> subprocess.CompletedProcess:
    """`tailscale up`: ends when the person has signed in."""
    if not os.path.exists(HELPER):
        p = await asyncio.create_subprocess_exec("tailscale", *UP, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try: out = (await p.communicate())[0].decode(errors="replace")
        except asyncio.CancelledError:
            p.terminate()
            raise
        return subprocess.CompletedProcess(UP, p.returncode, out, out)
    reader, writer = await asyncio.open_unix_connection(HELPER)
    try:
        writer.write(b"up\n")
        return _done(UP, (await reader.read()).decode(errors="replace"))
    finally:
        writer.close()


def status() -> dict:
    if not shutil.which("tailscale"):
        return {"installed": False, "state": "NotInstalled",
                "error": "Tailscale isn't installed in this VM (VMs from v2.6.0 have it). Rebuild the VM, or install it "
                         "by hand: see the docs (Open it from anywhere)."}
    try: p = _run("status", "--json")
    except (OSError, subprocess.TimeoutExpired) as e: return {"installed": True, "state": "Error", "error": str(e)}
    try: d = json.loads(p.stdout)
    except ValueError:
        return {"installed": True, "state": "Stopped" if "stopped" in p.stderr.lower() else "Error",
                "error": (p.stderr or p.stdout).strip()[:300]}
    me = d.get("Self") or {}
    ips = me.get("TailscaleIPs") or []
    v4 = next((ip for ip in ips if "." in ip), ips[0] if ips else "")
    dns = (me.get("DNSName") or "").rstrip(".")
    state = d.get("BackendState", "")
    return {"installed": True, "state": state, "auth_url": d.get("AuthURL") or "", "ip": v4, "dns": dns,
            "tailnet": (d.get("CurrentTailnet") or {}).get("Name", ""), "online": bool(me.get("Online")),
            "url": f"http://{dns or v4}:{PORT}" if state == "Running" and (dns or v4) else "",
            "ip_url": f"http://{v4}:{PORT}" if state == "Running" and v4 else "",
            "login_running": bool(_up and not _up.done())}


async def up() -> dict:
    """Connect: start (or resume) the login. Returns once there's a sign-in URL or the VM is connected."""
    global _up
    st = status()
    if not st["installed"]: raise RuntimeError(st["error"])
    if st["state"] == "Running": return st
    if not (_up and not _up.done()): _up = asyncio.create_task(_login())
    for _ in range(30):
        await asyncio.sleep(0.5)
        st = status()
        if st["state"] == "Running" or st.get("auth_url"): return st
        if _up.done() and (_up.cancelled() or _up.exception() or _up.result().returncode):
            out = "" if _up.cancelled() else str(_up.exception() or _up.result().stdout).strip()
            if "access denied" in out.lower() or "operator" in out.lower():
                out += ("\nThe VM's user isn't allowed to control Tailscale yet. In the VM's terminal run: "
                        "sudo tailscale set --operator=$USER")
            raise RuntimeError(out[:600] or "tailscale up failed")
    return st


def down() -> dict:
    """Disconnect from the tailnet (stays signed in: Connect again needs no login)."""
    p = _run("down")
    if p.returncode: raise RuntimeError((p.stderr or p.stdout).strip()[:300])
    return status()


def logout() -> dict:
    """Sign out: the VM leaves the tailnet (remove it in the Tailscale admin console too, if you like)."""
    global _up
    if _up and not _up.done(): _up.cancel()
    p = _run("logout", timeout=30)
    if p.returncode: raise RuntimeError((p.stderr or p.stdout).strip()[:300])
    return status()
