"""What a question to the person says, once for the web app, the phone and Telegram (#361): who asks, for which task, what it is
about, what we'd answer, and what a yes and a no lead to."""
from typing import Dict

NO = "It doesn't happen. {who} is told, and finds another way or goes on without it."


def _goal(tasks: Dict[str, dict], tid: str) -> str:
    return next((x.strip("# ").strip()[:160] for x in str((tasks.get(tid) or {}).get("goal") or "").splitlines() if x.strip("# ").strip()), "")


def site(a: dict, tasks: Dict[str, dict]) -> dict:
    """A row of Network.asked."""
    tid, agent, _ = f"{a.get('who') or ''}~~".split(",")[0].split("~")[:3]
    k, by = a.get("about") or {}, a.get("by")
    what = {"command": "Every command the swarm runs may reach it. Commands have none of your logins.",
            "browser": "Every page the swarm opens may use it."}.get(by, "Every program in the swarm's VM may reach it.")
    return {"host": a["host"], "agent": agent, "tid": tid if tid in tasks else "", "goal": _goal(tasks, tid), "by": by or "swarm", "cmd": a.get("cmd", ""),
            "at": a.get("at") or a.get("t") or 0, "expires": a.get("expires") or 0, "what": k.get("what", "")[:1].upper() + k.get("what", "")[1:], "suggest": k.get("suggest", ""),
            "means": k.get("means", ""), "fishy": a.get("fishy", ""), "yes": what, "no": "It stays refused, and you aren't asked about it again." + (f" {agent} is told, and finds another way." if agent else "")}


def run(r: dict, tasks: Dict[str, dict], sandbox: bool) -> dict:
    """One of pending_runs."""
    if r.get("pr"): yes = "The task's branch becomes a pull request on GitHub, in your name. Nothing is merged."
    elif r.get("clone"): yes = "The repository is copied into the workspace. Its files can hold instructions from a stranger."
    elif r.get("git"):
        yes = {"COMMIT": "The work is tested, and pushed to the task's own branch on GitHub with a pull request. Nothing is merged.",
               "COMMENT": "A comment is posted on GitHub in your name.", "CREATE_ISSUE": "An issue is created on GitHub in your name."}[r["git"][0]]
    elif r.get("job"):
        yes = "It runs in the background until it is done, for at most 24 hours, in the sandbox: on a copy of the project, without your logins and keys. You can stop it in the task."
    else:
        yes = "It runs once" + (", in the sandbox: on a copy of the project, without your logins and keys." if sandbox else ", in the VM, where it can read your logins and keys.")
    return {"tid": r["tid"], "agent": r["agent"], "goal": _goal(tasks, r["tid"]), "cmd": r["cmd"][:1500], "at": r["ts"], "expires": r.get("expires") or 0,
            "why": r.get("why") or "", "fishy": r.get("fishy") or "", "yes": yes, "no": NO.format(who=r["agent"])}
