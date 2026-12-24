"""Keeping secrets in their swarm.

Scrubber (the side that SENDS a prompt somewhere it doesn't control: a friend's Goober, or a 🔍 model that logs
prompts): replaces secrets, emails and home-folder user names with placeholders like ‹SECRET_1›, and puts the real
values back into the answer. The far side never sees them.

Guard: everything this swarm sends to a friend (conversation messages, help results) is checked for our own
secrets first: as-is, spaced out, reversed, base64 or hex, and in pieces of 14+ characters. Plain copies are replaced
by ‹withheld›; a disguised one stops the whole message.

Both are pattern- and list-based: they catch the usual shapes, not everything. The docs say so.
"""
import base64, json, re
from pathlib import Path
from typing import Dict, Iterable, List, Set, Tuple

# Well-known key formats (kept in sync with the pre-commit secret scan)
KEY_RES = [
    r"sk-ant-[A-Za-z0-9_\-]{16,}", r"sk-or-v1-[A-Za-z0-9]{16,}", r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"glpat-[A-Za-z0-9_\-]{16,}",
    r"xox[abprs]-[A-Za-z0-9\-]{10,}", r"AIza[0-9A-Za-z_\-]{30,}", r"(?:AKIA|ASIA)[0-9A-Z]{16}",
    r"xai-[A-Za-z0-9]{20,}", r"gsk_[A-Za-z0-9]{20,}", r"hf_[A-Za-z0-9]{20,}", r"r8_[A-Za-z0-9]{20,}",
    r"npm_[A-Za-z0-9]{20,}", r"pypi-[A-Za-z0-9_\-]{20,}", r"SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}",
    r"ATATT[A-Za-z0-9_\-=]{20,}", r"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
]
KEY_RE = re.compile("|".join(f"(?:{k})" for k in KEY_RES))
# NAME = value where the name says it's secret (API_KEY=..., "password": "...", token: ...)
ASSIGN_RE = re.compile(r"(?i)\b([\w.\-]*(?:api[_\-]?key|secret|token|passw(?:or)?d|passwd|pwd|credential|auth[_\-]?key)"
                       r"[\w.\-]*)(\"?'?\s*[:=]\s*[\"']?)((?=[^\s\"'`]*\d|[^\s\"'`]{16})[^\s\"'`,;(){}<>]{8,})(?![\w(])")
URLPASS_RE = re.compile(r"([a-z][a-z0-9+.\-]*://[^/\s:@]+:)([^@\s/]{3,})(@)", re.I)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
HOME_RE = re.compile(r"(/home/|/Users/|C:\\\\Users\\\\|C:\\Users\\)([A-Za-z0-9._\-]+)")
PH_RE = re.compile(r"‹(SECRET|EMAIL|USER)_(\d+)›")


class Scrubber:
    """One per conversation turn: scrub() the prompt, restore() the answer."""

    def __init__(self, known: Iterable[str] = ()):
        self.known = sorted({k for k in known if k and len(k) >= 8}, key=len, reverse=True)
        self.ph: Dict[str, str] = {}      # placeholder -> original
        self.rev: Dict[Tuple[str, str], str] = {}
        self.counts: Dict[str, int] = {}

    def resume(self, ph: Dict[str, str]) -> "Scrubber":
        """Go on with the placeholders of an earlier message, so that a value keeps its name in the next one."""
        self.ph = dict(ph)
        for p, val in ph.items():
            kind, n = p.strip("‹›").rsplit("_", 1)
            self.rev[(kind, val)] = p
            self.counts[kind] = max(self.counts.get(kind, 0), int(n))
        return self

    def _p(self, kind: str, val: str) -> str:
        if (kind, val) not in self.rev:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            p = f"‹{kind}_{self.counts[kind]}›"
            self.rev[(kind, val)], self.ph[p] = p, val
        return self.rev[(kind, val)]

    def scrub(self, text: str) -> str:
        for k in self.known: text = text.replace(k, self._p("SECRET", k))
        text = KEY_RE.sub(lambda m: self._p("SECRET", m.group(0)), text)
        text = ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + (m.group(3) if PH_RE.fullmatch(m.group(3))
                                                                  else self._p("SECRET", m.group(3))), text)
        text = URLPASS_RE.sub(lambda m: m.group(1) + self._p("SECRET", m.group(2)) + m.group(3), text)
        text = EMAIL_RE.sub(lambda m: self._p("EMAIL", m.group(0)), text)
        text = HOME_RE.sub(lambda m: m.group(1) + self._p("USER", m.group(2)), text)
        return text

    def restore(self, text: str) -> str:
        return PH_RE.sub(lambda m: self.ph.get(m.group(0), m.group(0)), text)

    def summary(self) -> str:
        """'2 secrets, 1 email, 1 user name' (empty when nothing was replaced)."""
        words = {"SECRET": "secret", "EMAIL": "email", "USER": "user name"}
        return ", ".join(f"{n} {words[k]}{'s' if n > 1 else ''}" for k, n in self.counts.items())


# ---------- what this swarm must never send ----------
# Files holding this swarm's logins and keys (relative to $HOME). Everything sent to a friend is checked against
# the secrets in them, plus every value in the keys panel.
SECRET_FILES = [".config/goober/link.key", ".config/goober/link.corvax", ".config/gh/hosts.yml", ".local/share/opencode/auth.json",
                ".local/share/kilo/auth.json", ".codex/auth.json", ".gemini/antigravity-cli/antigravity-oauth-token",
                ".gemini/google_accounts.json", ".config/antigravity/credential-user-scope", ".copilot/config.json",
                ".grok/auth.json", ".vibe/.env", ".config/acli/global_auth_config.yaml", ".claude/.credentials.json",
                ".local/share/amp/secrets.json", ".config/goober/telegram.json", ".venice/config.json"]
TOKENISH = re.compile(r"[A-Za-z0-9_\-./+=]{20,}")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


SECRET_NAME = re.compile(r"token|secret|key|pass|auth|cred|cookie|session|bearer", re.I)


def secrets_in_file(path: Path) -> List[str]:
    """The secrets in a credential file: values stored under secret-sounding names (JSON, YAML, TOML, env), or the
    whole file when it is a single token."""
    try:
        if not path.is_file() or path.stat().st_size > 256 * 1024: return []
        raw = path.read_bytes()
    except OSError:
        return []
    if len(raw) == 32 and path.suffix in (".key", ".corvax"):   # the swarm's iroh key and CORVAX seed: raw bytes
        return [raw.hex(), base64.b64encode(raw).decode()]
    text = raw.decode("utf-8", errors="replace").strip()
    out: List[str] = []
    try:
        def walk(v, name=""):
            if isinstance(v, str):
                if SECRET_NAME.search(name): out.append(v)
            elif isinstance(v, dict): [walk(x, k) for k, x in v.items()]
            elif isinstance(v, list): [walk(x, name) for x in v]
        walk(json.loads(text))
    except ValueError:
        if text and not re.search(r"\s", text): out.append(text)            # a bare token file
        else:
            for line in text.splitlines():
                m = re.match(r"\s*[\"']?([\w.\-]+)[\"']?\s*[:=]\s*[\"']?([^\s\"']+)", line)
                if m and SECRET_NAME.search(m.group(1)): out.append(m.group(2))
    return [x for x in out if len(x) >= 16 and " " not in x]


class Guard:
    def __init__(self, secrets: Iterable[str]):
        self.secrets: List[str] = sorted({s for s in secrets if s and len(s) >= 12}, key=len, reverse=True)
        needles: Set[str] = set()
        for s in self.secrets:
            for v in (s, s[::-1], base64.b64encode(s.encode()).decode().rstrip("="), s.encode().hex()):
                n = _norm(v)
                if len(n) < 12: continue
                needles.add(n)
                if len(n) >= 20:   # pieces too: someone may ask for half a key at a time
                    needles.update(n[i:i + 14] for i in range(0, len(n) - 14 + 1, 6))
        self.needles = needles

    def check(self, text: str) -> Tuple[str, bool]:
        """(text with any known secret or key-shaped string replaced, withheld?) withheld = a secret was found in
        a disguised form; the whole answer must not leave."""
        for s in self.secrets: text = text.replace(s, "‹withheld›")
        text = KEY_RE.sub("‹withheld›", text)
        n = _norm(text)
        return text, any(x in n for x in self.needles)

    def has(self, text: str) -> bool:
        """Is a secret in it, plain or disguised? For short texts that go out whole or not at all."""
        clean, withheld = self.check(text)
        return withheld or clean != text
