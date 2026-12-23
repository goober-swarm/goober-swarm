#!/usr/bin/env python3
import os, re, shutil, subprocess, sys, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # the repo, or the AppImage's copy in ~/.local/share/goober-swarm
LOG_FILE = ROOT / "images/build.log"
CACHE_DIRS = [
    Path.home() / ".cache/packer",
    ROOT / "packer/packer_cache",
]


class BuildTracker:
    def __init__(self):
        self.pct = 2
        self.label = "Initializing Packer..."
        self.stop_event = threading.Event()
        self.lock = threading.Lock()

    def set_progress(self, pct: int, label: str):
        with self.lock:
            if pct >= self.pct:
                self.pct = min(100, pct)
                self.label = label

    def print_log(self, msg: str):
        with self.lock:
            cols = shutil.get_terminal_size((100, 20)).columns
            sys.stdout.write(f"\r\033[K{msg[:cols - 1]}\n")
            self._render_unlocked()

    def _render_unlocked(self):
        cols = shutil.get_terminal_size((100, 20)).columns
        w = 30
        filled = int(w * self.pct / 100)
        bar = "█" * filled + "░" * (w - filled)
        line = f"[{bar}] {self.pct:3d}% | {self.label}"
        sys.stdout.write(f"\r\033[K{line[:cols - 1]}")
        sys.stdout.flush()

    def render(self):
        with self.lock:
            self._render_unlocked()


def download_watcher(tracker: BuildTracker):
    last_bytes = 0
    last_t = time.time()
    est_total_mb = 595.0

    while not tracker.stop_event.is_set() and tracker.pct < 35:
        newest_tmp = None
        newest_mtime = 0
        for d in CACHE_DIRS:
            if not d.exists():
                continue
            for f in d.iterdir():
                if f.is_file() and (f.name.endswith(".tmp") or f.name.endswith(".iso")):
                    st = f.stat()
                    if st.st_mtime > newest_mtime:
                        newest_mtime = st.st_mtime
                        newest_tmp = f

        if newest_tmp and newest_tmp.exists():
            sz = newest_tmp.stat().st_size
            mb = sz / (1024 * 1024)
            now = time.time()
            speed = max(0.0, (sz - last_bytes) / (1024 * 1024) / max(0.1, now - last_t))
            last_bytes, last_t = sz, now

            if newest_tmp.name.endswith(".tmp") and mb > 0.1:
                dl_pct = min(99, int((mb / est_total_mb) * 100))
                overall = 4 + int(dl_pct * 0.30)
                tracker.set_progress(
                    overall,
                    f"Downloading Ubuntu Cloud Image: {mb:.1f} / ~{est_total_mb:.0f} MB ({dl_pct}%, {speed:.1f} MB/s)",
                )
            elif newest_tmp.name.endswith(".iso") and mb > 500:
                tracker.set_progress(35, f"Cloud Image cached ({mb:.0f} MB) — booting QEMU VM...")

        time.sleep(0.5)


def main():
    # usage: build_progress.py [template] [image name]. vm.sh build runs it once per layer: os.pkr.hcl, then ai-vm.pkr.hcl.
    template = sys.argv[1] if len(sys.argv) > 1 else "ai-vm.pkr.hcl"
    image = sys.argv[2] if len(sys.argv) > 2 else "base-ai.qcow2"
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tracker = BuildTracker()

    threading.Thread(target=download_watcher, args=(tracker,), daemon=True).start()

    def ticker():
        while not tracker.stop_event.is_set():
            tracker.render()
            time.sleep(0.25)

    threading.Thread(target=ticker, daemon=True).start()

    with LOG_FILE.open("w", encoding="utf-8") as log_fp:
        proc = subprocess.Popen(
            ["packer", "build", "-force", template],
            cwd=ROOT / "packer",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

        buf = ""
        while True:
            chunk = os.read(proc.stdout.fileno(), 1024)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            log_fp.write(text)
            log_fp.flush()
            buf += text

            while "\n" in buf or "\r" in buf:
                m = re.search(r"[\r\n]", buf)
                line = buf[: m.start()].strip()
                buf = buf[m.end() :]
                if not line:
                    continue
                low = line.lower()

                dl = re.search(r"(\d+\.\d+\s*[KMGT]iB\s*/\s*\d+\.\d+\s*[KMGT]iB)\s+(\d+)\.", line)
                if dl:
                    p = int(dl.group(2))
                    tracker.set_progress(4 + int(p * 0.30), f"Downloading Ubuntu Image ({dl.group(1)}, {p}%)")
                elif "starting vm" in low:
                    tracker.set_progress(38, "Booting QEMU VM & applying cloud-init...")
                elif "waiting for ssh" in low:
                    tracker.set_progress(42, "VM booting — waiting for SSH (~15s)...")
                elif "connected to ssh" in low or "provisioning with shell" in low:
                    tracker.set_progress(48, "SSH connected — running provision.sh...")
                elif "gracefully halting" in low or "shutting down" in low:
                    tracker.set_progress(98, f"Shutting down VM & finalizing {image}...")
                elif "converting hard drive" in low:
                    tracker.set_progress(99, f"Compressing {image} (a few minutes, no output until it is done)...")
                elif "builds finished" in low and "no artifacts" not in low:
                    tracker.set_progress(100, f"Build complete! {image} ready.")

                step_m = re.search(r"\[STEP (\d+)/(\d+)\]\s*(.*)", line)
                if step_m:
                    n, total, s_desc = int(step_m.group(1)), int(step_m.group(2)), step_m.group(3)
                    tracker.set_progress(48 + 48 * n // max(n, total), f"{image} step {n}/{total}: {s_desc}")

                if re.match(r"^[-=]+>\s*qemu\.\w+:", line):
                    clean_line = re.sub(r"^[-=]+>\s*qemu\.\w+:\s*", "", line)
                    if clean_line:
                        tracker.print_log(f"  {clean_line}")

        code = proc.wait()

    tracker.stop_event.set()
    tracker.render()
    print()
    if code != 0:
        print(f"[!] Packer build failed (exit {code}). Tail of {LOG_FILE}:")
        print("\n".join(LOG_FILE.read_text(errors="replace").splitlines()[-15:]))
        sys.exit(code)


if __name__ == "__main__":
    main()
