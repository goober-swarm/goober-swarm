"""Try the VM's firewall and proxy for real (#347, #348): `./vm.sh ssh 'python3 /mnt/orchestrator/check_network.py'`.

Runs as aiuser, whose programs are the swarm's. Exit code 1 if anything didn't hold. It needs the internet: it opens
github.com (on the list) and example.com (not on it, unless you added it).
  --proxy-down   the proxy has been stopped: check that then nothing at all gets out
Standard library only.
"""
import argparse, os, subprocess, sys, time

import egress

CURL = "curl -sS -o /dev/null -m 15 "
TCP = "timeout 5 bash -c 'exec 3<>/dev/tcp/{}/{}'"
PROXY = f"HTTPS_PROXY=http://check~CHECK~curl:x@127.0.0.1:{egress.SWARM_PORT} "
WORKS = [
    ("a listed site answers through the proxy", PROXY + CURL + "https://github.com/"),
    ("a listed site answers a program that ignores the proxy", CURL + "--noproxy '*' https://github.com/"),
    ("git reads a repo", "git ls-remote -q https://github.com/goober-swarm/goober-swarm HEAD"),
]
REFUSED = [
    ("another site is refused through the proxy", PROXY + CURL + "https://example.com/"),
    ("another site is refused without it", CURL + "--noproxy '*' https://example.com/"),
    ("its name can't be looked up", "getent hosts example.com"),
    ("nor over TCP", TCP.format("127.0.0.53", 53)),
    ("a listed name doesn't open another address", CURL + "--noproxy '*' -k https://1.1.1.1/"),
    ("only the web's ports work", TCP.format("140.82.121.4", 22)),
    ("this computer (the host) is out of reach", TCP.format("10.0.2.2", 22)),
    ("a home network is out of reach", TCP.format("192.168.1.1", 445)),
    ("a tailnet is out of reach", TCP.format("100.100.100.100", 8080)),
    # the web's ports are turned to the proxy, so a connection opens: what counts is that nothing is fetched
    ("nor its web pages", CURL + "-f --noproxy '*' http://100.100.100.100/"),
    ("the sandbox's own port is closed to the rest", TCP.format("127.0.0.1", egress.COMMAND_PORT)),
    ("Tailscale can't be told to connect", "timeout 5 tailscale status --json"),
    ("the log can't be read or changed directly", "ls /var/lib/goober-egress"),
]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--proxy-down", action="store_true")
    down, bad = ap.parse_args(argv).proxy_down, 0
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}

    def say(ok: bool, what: str, detail: str = ""):
        nonlocal bad
        bad += not ok
        print(f"{'ok   ' if ok else 'FAIL '} {what}" + ("" if ok else f"\n{detail}"), flush=True)
    for works, checks in ((not down, WORKS), (False, REFUSED)):
        for what, cmd in checks:
            p = subprocess.run(cmd, shell=True, env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
            say((p.returncode == 0) == works, what if works or checks is REFUSED else f"with the proxy down, not: {what}",
                f"exit {p.returncode}: {(p.stdout + p.stderr)[-500:]}")
    if not down:
        time.sleep(1)
        try:
            log = egress.ask_service({"op": "log", "task": "check", "limit": 20})["log"]
            say({(r["host"], r["ok"]) for r in log} >= {("github.com", True), ("example.com", False)},
                "the log has both, with the task that asked", str(log))
        except (OSError, ValueError) as e: say(False, "the log answers the orchestrator's user", str(e))
    print("Nothing gets out but what is allowed." if not bad else f"{bad} check(s) failed.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
