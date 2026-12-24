"""What goober_show puts in the web app's chat: a video is a player, not the first frame of an animation."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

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

    def test_pictures(self):
        for name in ("a.png", "a.gif", "a.svg"):
            self.assertIn(f'src="/shots/t/{name}"', self.draw((f"/shots/t/{name}", name)))

    def test_a_recorded_animation_still_plays_its_frames(self):
        html = self.draw(("/shots/t/1.webp", "start"), ("/shots/t/2.webp", "frame 1"), media=False)
        self.assertIn("play 2 frames", html)
        self.assertIn("no layout issues found", html)


if __name__ == "__main__":
    unittest.main()
