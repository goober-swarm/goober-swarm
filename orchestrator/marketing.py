"""draft-only helpers for marketing templates; nothing here posts/sends/publishes."""
import re
from pathlib import Path

PLATFORM_LIMITS = {"x": 280, "threads": 500, "bluesky": 300, "mastodon": 500, "linkedin": 3000, "instagram": 2200}
PLATFORM_ALIASES = {"twitter": "x"}
MARKETING_TEMPLATES = ("marketing-competitors", "marketing-seo", "marketing-newsletter", "marketing-copy", "marketing-social")

__all__ = [
    "PLATFORM_LIMITS",
    "PLATFORM_ALIASES",
    "MARKETING_TEMPLATES",
    "normalize_platform",
    "platform_limit",
    "validate_social_draft",
    "uncited_claims",
    "match_marketing_template",
    "slugify",
    "update_marketing_index",
    "write_marketing_draft",
]

_CLAIM_RE = re.compile(
    r"\d+(?:\.\d+)?\s*%"
    r"|\$\s*\d"
    r"|\d[\d,]*(?:\.\d+)?[\s-]*(?:million|billion|trillion)\b"
    r"|\bcompetitors?\b"
    r"|\brivals?\b"
    r"|\bmarket\s+share\b",
    re.I,
)
_CITATION_RE = re.compile(r"https?://|\]\(https?://", re.I)
_TABLE_SEP_RE = re.compile(r"[|:\-\s]+")

_TEMPLATE_PATTERNS = {
    "marketing-competitors": (
        r"\bcompetitors?\b",
        r"\brivals?\b",
        r"\bcompetitor\s+research\b",
        r"\bcompare\s+against\b",
        r"\bbenchmarking\b",
    ),
    "marketing-seo": (
        r"\bseo\b",
        r"\bmeta\s+description\b",
        r"\bmeta\s+title\b",
        r"\bsearch\s+ranking\b",
        r"\baudit\s+my\s+site\b",
        r"\baudit\s+my\s+website\b",
        r"\bheadings?\b",
        r"\bsite\s+audit\b",
    ),
    "marketing-newsletter": (
        r"\bnewsletters?\b",
        r"\bemail\s+draft\b",
        r"\bdigest\b",
        r"\bmailing\s+list\b",
    ),
    "marketing-copy": (
        r"\blanding[\s-]pages?\b",
        r"\bheadlines?\b",
        r"\bhero\s+copy\b",
        r"\bhomepage\s+copy\b",
        r"\bcopywriting\b",
        r"\bcopy\b",
    ),
    "marketing-social": (
        r"\bsocial\s+posts?\b",
        r"\btweets?\b",
        r"\bpost\s+for\s+x\b",
        r"\bpost\s+for\s+linkedin\b",
        r"\bpost\s+for\s+instagram\b",
        r"\bpost\s+for\s+threads\b",
        r"\bpost\s+for\s+bluesky\b",
        r"\bpost\s+for\s+mastodon\b",
        r"\bhashtags?\b",
    ),
}
_TEMPLATE_RES = {key: tuple(re.compile(p, re.I) for p in pats) for key, pats in _TEMPLATE_PATTERNS.items()}


def normalize_platform(name: str) -> str:
    if not isinstance(name, str):
        raise ValueError(f"unknown platform: {name!r}")
    key = name.strip().lower()
    if not key:
        raise ValueError("platform must not be empty")
    key = PLATFORM_ALIASES.get(key, key)
    if key not in PLATFORM_LIMITS:
        raise ValueError(f"unknown platform: {name!r}")
    return key


def platform_limit(platform: str) -> int:
    return PLATFORM_LIMITS[normalize_platform(platform)]


def validate_social_draft(platform: str, text: str) -> list[str]:
    canonical = normalize_platform(platform)
    if not isinstance(text, str) or not text.strip():
        return [f"{canonical} draft text is empty."]
    length = len(text.strip())
    limit = PLATFORM_LIMITS[canonical]
    if length > limit:
        return [f"{canonical} draft is {length} characters, over the {limit}-character limit."]
    return []


def uncited_claims(text: str) -> list[str]:
    if not isinstance(text, str):
        return []
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        if _TABLE_SEP_RE.fullmatch(line):
            continue
        if not _CLAIM_RE.search(line):
            continue
        if _CITATION_RE.search(line):
            continue
        out.append(line)
    return out


def match_marketing_template(text: str) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    best: str | None = None
    best_score = 0
    for key in MARKETING_TEMPLATES:
        score = sum(1 for rx in _TEMPLATE_RES[key] if rx.search(text))
        if score > best_score:
            best, best_score = key, score
    return best


def slugify(text: str) -> str:
    if not isinstance(text, str):
        return "draft"
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = slug[:60].rstrip("-")
    return slug or "draft"


def _validate_relpath(relpath: str) -> Path:
    if not isinstance(relpath, str) or not relpath.strip():
        raise ValueError("relpath must not be empty")
    path = Path(relpath)
    if path.is_absolute():
        raise ValueError(f"relpath must be relative: {relpath!r}")
    parts = path.parts
    if not parts or ".." in parts:
        raise ValueError(f"relpath must not contain '..': {relpath!r}")
    if path.as_posix() == ".":
        raise ValueError("relpath must not be empty")
    if len(parts) == 1 and parts[0].lower() == "readme.md":
        raise ValueError("relpath must not be README.md")
    return path


def _marketing_target(root, relpath: str) -> tuple[Path, Path]:
    rel = _validate_relpath(relpath)
    marketing_dir = Path(root) / "marketing"
    target = marketing_dir / rel
    marketing_resolved = marketing_dir.resolve()
    target_resolved = target.resolve()
    if target_resolved == marketing_resolved or not target_resolved.is_relative_to(marketing_resolved):
        raise ValueError(f"relpath must stay inside the marketing directory: {relpath!r}")
    return marketing_dir, target


def update_marketing_index(root, *, title: str, relpath: str) -> Path:
    marketing_dir, _target = _marketing_target(root, relpath)
    if not isinstance(title, str) or not " ".join(title.split()):
        raise ValueError("title must not be empty")
    clean_title = " ".join(title.split()).replace("|", "\\|")
    index = marketing_dir / "README.md"
    line = f"- [{clean_title}]({relpath})"
    marketing_dir.mkdir(parents=True, exist_ok=True)
    if not index.exists():
        header = (
            "# Marketing drafts\n"
            "\n"
            "Draft only — nothing here is posted or sent. A person reviews and publishes.\n"
            "\n"
            "## Index\n"
            "\n"
        )
        index.write_text(header + line + "\n", encoding="utf-8")
        return index
    content = index.read_text(encoding="utf-8")
    needle = f"]({relpath})"
    lines = content.splitlines()
    for i, existing in enumerate(lines):
        if needle in existing:
            lines[i] = line
            index.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return index
    if content and not content.endswith("\n"):
        content += "\n"
    index.write_text(content + line + "\n", encoding="utf-8")
    return index


def write_marketing_draft(root, relpath: str, content: str) -> Path:
    _marketing_dir, target = _marketing_target(root, relpath)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target
