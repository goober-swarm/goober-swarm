#!/usr/bin/env python3
"""Moves the pinned versions in this folder to newer ones, with their checksums (#353). The `pins` workflow runs it every
week and opens a pull request; the VM is built from what is merged.

    scripts/pins/update.py            newer versions, except those published in the last three days
    scripts/pins/update.py --check    download every pinned file and compare its checksum; changes nothing

Three days, because a hijacked package is usually found and taken down within hours. Needs npm and uv."""
import argparse, datetime, hashlib, json, re, subprocess, sys, tempfile, tomllib, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PINS = HERE / "pins.json"
WAIT_DAYS = 3
PYTHON = {   # hashed requirements for the VM's Python 3.12: <name>.txt from these
    "orchestrator": ["fastapi", "uvicorn[standard]", "mcp>=2.3,<3", "pydantic"],
    "vibe": ["mistral-vibe"],
    "uv": ["uv"],
}
SEARXNG_BUILD = ["pip", "setuptools", "wheel", "pyyaml", "msgspec", "typing-extensions", "pybind11"]
ARCHES = {"amd64": "x86_64", "arm64": "aarch64"}


def get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "goober-pins"}), timeout=300) as r:
        return r.read()


def digest(url: str, kind: str = "sha256") -> str:
    h = hashlib.new(kind)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "goober-pins"}), timeout=300) as r:
        while part := r.read(1 << 20): h.update(part)
    return h.hexdigest()


def settled(name: str, before: str) -> str:
    """The newest version of an npm package that was out before then, among those like its latest (no alphas)."""
    info = json.loads(subprocess.run(["npm", "view", name, "dist-tags", "time", "--json"], check=True, capture_output=True).stdout)
    latest, shape = info["dist-tags"]["latest"], lambda v: re.sub(r"-g[0-9a-f]+$", "-g", re.sub(r"^\d+\.\d+\.\d+", "", v))
    number = lambda v: [int(n) for n in re.match(r"(\d+)\.(\d+)\.(\d+)", v).groups()]
    old = [v for v, t in info["time"].items() if v[0].isdigit() and t[:19] <= before[:19] and shape(v) == shape(latest)
           and number(v) <= number(latest)]
    return max(old, key=number, default=latest)


def npm(before: str):
    """package.json with exact versions, and a lock file with the checksum of everything they pull in."""
    pkg = json.loads((HERE / "package.json").read_text())
    pkg["dependencies"] = {name: settled(name, before) for name in pkg["dependencies"]}
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "package.json").write_text(json.dumps(pkg, indent=2) + "\n")
        subprocess.run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund",
                        f"--before={before}"], cwd=tmp, check=True)
        lock = json.loads((Path(tmp) / "package-lock.json").read_text())
    only_vm(lock["packages"])
    (HERE / "package.json").write_text(json.dumps(pkg, indent=2) + "\n")
    (HERE / "package-lock.json").write_text(json.dumps(lock, indent=2) + "\n")


def only_vm(packages: dict):
    """Leaves out builds for other systems. npm would install the ones for musl too (it doesn't note libc in the lock
    file), more than a gigabyte the VM can't use."""
    other = {k.rpartition("node_modules/")[2] for k, x in packages.items()
             if "linux" not in x.get("os", ["linux"]) or re.search(r"linux.*musl", k)}
    for k in [k for k in packages if k.rpartition("node_modules/")[2] in other]: del packages[k]
    for x in packages.values():
        if opt := x.get("optionalDependencies"):
            x["optionalDependencies"] = {n: v for n, v in opt.items() if n not in other}


def python(before: str):
    script = (HERE.parent / "install-searxng.sh").read_text()
    rev, granian = (re.search(rf'^{k}="([^"]+)"', script, re.M).group(1) for k in ("SEARXNG_REV", "GRANIAN_VERSION"))
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", tmp], check=True)
        subprocess.run(["git", "-C", tmp, "fetch", "-q", "--depth", "1", "https://github.com/searxng/searxng.git", rev], check=True)
        own = subprocess.run(["git", "-C", tmp, "show", "FETCH_HEAD:requirements.txt"], check=True, capture_output=True, text=True).stdout
    for name, want in {**PYTHON, "searxng": [*own.splitlines(), f"granian[pname]=={granian}", *SEARXNG_BUILD]}.items():
        # --only-binary: building a package from source would fetch build tools nobody pinned
        out = subprocess.run(["uv", "pip", "compile", "-", "--universal", "--python-version", "3.12", "--generate-hashes",
                              "--only-binary", ":all:", "--no-annotate", "--no-header", "--quiet",
                              f"--exclude-newer={before}"], input="\n".join(want), text=True, capture_output=True)
        if out.returncode: sys.exit(f"{name}: {out.stderr}")
        (HERE / f"{name}.txt").write_text(f"# Made by update.py from: {', '.join(want) if name != 'searxng' else 'SearXNG ' + rev[:7]}\n" + out.stdout)


def files(pins: dict):
    """Programs that come as one file. Their publishers name the checksum; ours is taken from there, not from the file."""
    f = pins["files"]
    m = {a: json.loads(get(f"https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_{a}.json")) for a in ARCHES}
    f["agy"] = {"version": m["amd64"]["version"], **{a: {"url": x["url"], "sha512": x["sha512"]} for a, x in m.items()}}

    base = "https://prod.download.cli.kiro.dev/stable"
    k = json.loads(get(f"{base}/latest/manifest.json"))
    sums = {p["download"]: p["sha256"] for p in k["packages"]}
    f["kiro-cli"] = {"version": k["version"], **{a: {"url": f"{base}/{(p := '%s/kirocli-%s-linux.zip' % (k['version'], u))}",
                                                     "sha256": sums[p]} for a, u in ARCHES.items()}}

    base, f["acli"] = "https://acli.atlassian.com/linux/deb", {}
    for a in ARCHES:
        entry = dict(line.split(": ", 1) for line in get(f"{base}/dists/stable/main/binary-{a}/Packages").decode().split("\n\n")[0].splitlines()
                     if ": " in line)
        f["acli"]["version"] = entry["Version"]
        f["acli"][a] = {"url": f"{base}/{entry['Filename']}", "sha256": entry["SHA256"]}

    base = "https://static.rust-lang.org"
    up = tomllib.loads(get(f"{base}/rustup/release-stable.toml").decode())["version"]
    f["rustup-init"] = {"version": up, **{a: {"url": (url := f"{base}/rustup/archive/{up}/{u}-unknown-linux-gnu/rustup-init"),
                                              "sha256": get(url + ".sha256").split()[0].decode()} for a, u in ARCHES.items()}}
    channel = tomllib.loads(get(f"{base}/dist/channel-rust-stable.toml").decode())
    pins["rust"] = channel["pkg"]["rust"]["version"].split()[0]


    # The two parts of the AppImage builder (scripts/build_appimage.sh), which the VM doesn't use
    for name, repo, asset in (("appimagetool", "AppImage/appimagetool", "appimagetool-x86_64.AppImage"),
                              ("appimage-runtime", "AppImage/type2-runtime", "runtime-x86_64")):
        rel = next(r for r in json.loads(get(f"https://api.github.com/repos/{repo}/releases")) if r["tag_name"] != "continuous")
        x = next(x for x in rel["assets"] if x["name"] == asset)
        f[name] = {"version": rel["tag_name"], "amd64": {"url": x["browser_download_url"], "sha256": x["digest"].removeprefix("sha256:")}}


def check(pins: dict) -> int:
    bad = 0
    for name, entry in pins["files"].items():
        for arch in ARCHES:
            if not (x := entry.get(arch)): continue
            kind = "sha512" if "sha512" in x else "sha256"
            try: ok = digest(x["url"], kind) == x[kind]
            except OSError as e: ok, x = False, {"url": f"{x['url']}: {e}"}
            print("ok   " if ok else "WRONG", name, arch, x["url"], flush=True)
            bad += not ok
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--days", type=float, default=WAIT_DAYS, help="how old a release has to be (default %(default)s)")
    a = ap.parse_args()
    pins = json.loads(PINS.read_text())
    if a.check: sys.exit(1 if check(pins) else 0)
    before = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=a.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    npm(before); python(before); files(pins)
    PINS.write_text(json.dumps(pins, indent=2) + "\n")


if __name__ == "__main__":
    main()
