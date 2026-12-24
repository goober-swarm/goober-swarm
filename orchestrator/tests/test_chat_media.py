"""What goober_show puts in the web app's chat: players for video and sound, and pictures."""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from harness import Harness  # noqa: E402

INDEX = Path(__file__).resolve().parents[1] / "static" / "index.html"
NODE = shutil.which("node")
STUBS = """const who = n => n, q = () => '', esc = String, escA = String, linkified = String, linkifiedMd = String, colorOf = () => '#fff', last = null;"""


@unittest.skipUnless(NODE, "needs node")
class ChatMedia(unittest.TestCase):
    def draw(self, *frames, media=True):
        code = re.search(r"^function bubble0\(m\) \{.*?^\}", INDEX.read_text(encoding="utf-8"), re.M | re.S)[0]
        m = {"ts": 1, "kind": "SHOT", "sender": "ZORP", "target": "USER",
             "body": json.dumps({"target": "x", "media": media, "frames": [{"src": s, "label": n} for s, n in frames]})}
        return subprocess.run([NODE, "-e", f"{STUBS}\n{code}\nconsole.log(bubble0({json.dumps(m)}))"],
                              capture_output=True, text=True, check=True).stdout

    def test_a_video_plays_and_its_sheet_of_frames_stays_out(self):
        html = self.draw(("/shots/t/m1.mp4", "clip.mp4"), ("/shots/t/m1-sheet.webp", "4 frames"))
        self.assertIn('<video src="/shots/t/m1.mp4" controls', html)
        self.assertNotIn("<img", html)
        self.assertNotIn("layout issues", html)

    def test_sound(self):
        self.assertIn('<audio src="/shots/t/m1.mp3" controls', self.draw(("/shots/t/m1.mp3", "tone.mp3")))

    def test_pictures(self):
        for name in ("a.png", "a.gif", "a.svg"):
            self.assertIn(f'src="/shots/t/{name}"', self.draw((f"/shots/t/{name}", name)))

    def test_a_recorded_animation_still_plays_its_frames(self):
        html = self.draw(("/shots/t/1.webp", "start"), ("/shots/t/2.webp", "frame 1"), media=False)
        self.assertIn("play 2 frames", html)
        self.assertIn("no layout issues found", html)


class Show(unittest.IsolatedAsyncioTestCase):
    async def test_a_sound_is_shown_and_other_files_are_not(self):
        async with Harness() as h:
            tid = h.task()
            (h.repo / "tone.mp3").write_bytes(b"tune"); (h.repo / "a.txt").write_text("no")
            text, seen = await h.swarm._show(tid, "BLOOP", "tone.mp3|A tone")
            self.assertEqual((text, seen), ("SHOWN tone.mp3 to the user (0 KB)", []))
            m = json.loads([m for m in h.db.load_task_messages(tid) if m["kind"] == "SHOT"][-1]["body"])
            self.assertEqual((m["caption"], [f["label"] for f in m["frames"]]), ("A tone", ["tone.mp3"]))
            self.assertTrue(m["frames"][0]["src"].endswith(".mp3"))
            self.assertIn("[SHOW ERROR]", (await h.swarm._show(tid, "BLOOP", "a.txt"))[0])


if __name__ == "__main__":
    unittest.main()
