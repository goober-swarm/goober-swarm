#!/usr/bin/env python3
"""Build the installable phone app (orchestrator/static/phone/, with the logo from brand/) into a folder that a website can serve.

The website repository runs this and serves the result at https://goober-swarm.github.io/app/. The version is a hash of
the files, so the same source always gives the same result, and an installed app notices when anything changed.

Usage: python3 scripts/build_phone_app.py OUT     (OUT is replaced; it must be new, empty or an earlier build)
Standard library only.
"""
import base64, hashlib, json, shutil, sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "orchestrator" / "static" / "phone"
BRAND = SRC.parents[2] / "brand"
LOGOS = [f"logo-{mode}{kind}" for mode in ("light", "dark") for kind in (".png", "-animated-256.avif", "-animated-256.webp")]
SKIP = {"package.json", "http.js", "sw.js"}         # http.js is only for /m, which the swarm itself serves


def build(out: Path) -> str:
    files = {str(f.relative_to(SRC)): f.read_bytes() for f in sorted(SRC.rglob("*")) if f.is_file() and f.name not in SKIP}
    files |= {f"icons/{f.name}": f.read_bytes() for f in sorted((BRAND / "icons").glob("*")) if f.is_file()}
    files |= {name: (BRAND / name).read_bytes() for name in LOGOS}
    worker = (SRC / "sw.js").read_text(encoding="utf-8")
    h = hashlib.sha256(worker.encode())
    for name, data in files.items(): h.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
    version = h.hexdigest()[:12]
    page = files["index.html"].decode()
    for text, marker in ((page, '<meta name="version" content="dev">'), (worker, "const VERSION = 'dev';"), (worker, "const FILES = {};")):
        if text.count(marker) != 1: raise SystemExit(f"Expected exactly one {marker!r}")
    files["index.html"] = page.replace('name="version" content="dev"', f'name="version" content="{version}"').encode()
    sums = {n: "sha256-" + base64.b64encode(hashlib.sha256(d).digest()).decode() for n, d in files.items()}
    files["sw.js"] = (worker.replace("const VERSION = 'dev';", f"const VERSION = '{version}';")
                      .replace("const FILES = {};", f"const FILES = {json.dumps(sums, indent=1)};")).encode()
    if out.exists():
        if any(out.iterdir()) and not (out / "sw.js").is_file(): raise SystemExit(f"{out} holds something else")
        shutil.rmtree(out)
    for name, data in files.items():
        (out / name).parent.mkdir(parents=True, exist_ok=True); (out / name).write_bytes(data)
    return version


if __name__ == "__main__":
    if len(sys.argv) != 2: raise SystemExit(__doc__)
    print(build(Path(sys.argv[1]).resolve()))
