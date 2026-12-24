#!/usr/bin/env python3
"""Copy QEMU out of Homebrew into a folder that works on a Mac without Homebrew (#274).

Usage: bundle_qemu.py <output folder>     (on an Apple silicon Mac, after `brew install qemu`)

Writes bin/ (qemu-system-aarch64, qemu-img), lib/ (every Homebrew library they load, found by following otool),
share/qemu/ (the files QEMU reads at run time) and licenses/. Library paths are rewritten to be relative to the
program, which breaks the code signatures, so everything is signed again: ad hoc, with the entitlement QEMU needs to
use Hypervisor.framework.
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

PROGRAMS = ("qemu-system-aarch64", "qemu-img")
# UEFI for the VM, the network card's boot ROM, and the keymaps Packer's VNC console loads.
SHARE = ("edk2-aarch64-code.fd", "efi-virtio.rom", "keymaps")
ENTITLEMENTS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>com.apple.security.hypervisor</key><true/></dict></plist>
"""


def run(*cmd):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, text=True).stdout


def libraries(path):
    """The libraries a program or library loads, as written in it (without its own name)."""
    names = [m.group(1) for m in re.finditer(r"^\s+(\S.*?) \(compatibility", run("otool", "-L", path), re.M)]
    own = run("otool", "-D", path).splitlines()[1:]
    return [n for n in names if n not in own]


def resolve(name, loader, brew):
    """The Homebrew file a load command means, or None for one of macOS's own libraries."""
    if name.startswith(("/usr/lib/", "/System/")):
        return None
    base = pathlib.Path(name).name
    places = [pathlib.Path(name)] if name.startswith("/") else []
    places += [loader.parent / base, brew / "lib" / base, *brew.glob(f"opt/*/lib/{base}")]
    for place in places:
        if place.exists():
            return place.resolve()
    sys.exit(f"{loader} needs {name}, which was not found")


def main():
    out = pathlib.Path(sys.argv[1])
    brew = pathlib.Path(run("brew", "--prefix").strip())
    shutil.rmtree(out, ignore_errors=True)
    for folder in ("bin", "lib", "share/qemu", "licenses"):
        (out / folder).mkdir(parents=True)

    copied, todo, cellars = {}, [], set()     # real file -> copy
    for program in PROGRAMS:
        source = (brew / "bin" / program).resolve()
        copied[source] = out / "bin" / program
        todo.append(source)
    while todo:
        source = todo.pop()
        target = copied[source]
        shutil.copy2(source, target)
        target.chmod(0o755)
        cellars.add(source.relative_to((brew / "Cellar").resolve()).parts[:2])
        changes = []
        for name in libraries(source):
            lib = resolve(name, source, brew)
            if lib is None:
                continue
            if lib not in copied:
                copied[lib] = out / "lib" / lib.name
                todo.append(lib)
            changes += ["-change", name, f"@executable_path/../lib/{lib.name}"]
        if target.parent.name == "lib":
            changes += ["-id", f"@executable_path/../lib/{target.name}"]
        if changes:
            run("install_name_tool", *changes, target)

    share = brew / "opt/qemu/share/qemu"
    for name in SHARE:
        source = share / name
        (shutil.copytree if source.is_dir() else shutil.copy2)(source, out / "share/qemu" / name)

    with tempfile.NamedTemporaryFile("w", suffix=".plist") as plist:
        plist.write(ENTITLEMENTS)
        plist.flush()
        for target in copied.values():
            extra = ["--entitlements", plist.name] if target.name == "qemu-system-aarch64" else []
            run("codesign", "--force", "--sign", "-", *extra, target)

    # What is in here, under which licence, and where its source is.
    notice = ["Programs and libraries in this folder, built by Homebrew (https://brew.sh) from these sources.",
              "They are separate programs that Goober Swarm runs; each keeps its own licence.", ""]
    for name, version in sorted(cellars):
        info = json.loads(run("brew", "info", "--json=v2", "--formula", name))["formulae"][0]
        notice.append(f"{name} {version}\n  licence: {info['license']}\n  source:  {info['urls']['stable']['url']}")
        for text in (brew / "Cellar" / name / version).iterdir():
            if text.is_file() and re.match(r"(COPYING|LICEN[SC]E)", text.name):
                shutil.copy2(text, out / "licenses" / f"{name}-{text.name}")
    (out / "licenses/NOTICE.txt").write_text("\n".join(notice) + "\n")

    for target in copied.values():             # nothing may still point into Homebrew
        for name in libraries(target):
            if not name.startswith(("/usr/lib/", "/System/", "@executable_path/")):
                sys.exit(f"{target} still loads {name}")
    print(f"[+] {len(copied)} files from {len(cellars)} packages in {out}")


if __name__ == "__main__":
    main()
