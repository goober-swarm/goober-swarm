"""The clickable sign-in link under a Goober's terminal matches the URL the CLI printed (agy wraps it)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agents import last_url, url_text

URL = ("https://accounts.google.com/o/oauth2/v2/auth?client_id=123-abc.apps.googleusercontent.com&redirect_uri="
       "http%3A%2F%2Flocalhost%3A8085%2Foauth2callback&scope=openid%20email%20profile&state=abcdef0123&code_challenge="
       "xyzXYZ_-789&code_challenge_method=S256&access_type=offline")


def wrapped(url, width, box=True):
    parts = [url[i:i + width] for i in range(0, len(url), width)]
    edge = "│" if box else ""
    return (f"{edge} Please open this URL to sign in: {edge}\r\n"
            + "".join(f"{edge} {p:<{width}} {edge}\r\n" for p in parts)
            + f"{edge} Waiting for authentication... {edge}\r\n")


class TestSignInUrl(unittest.TestCase):
    def test_hard_wrapped_url_in_a_box_is_joined(self):
        self.assertEqual(last_url(url_text(wrapped(URL, 50)), 54), URL)

    def test_hard_wrapped_url_without_a_box_is_joined(self):
        self.assertEqual(last_url(url_text(wrapped(URL, 70, box=False)), 72), URL)

    def test_text_after_a_cursor_jump_is_not_glued_on(self):
        self.assertEqual(last_url(url_text(f"\x1b[3;1H{URL}\x1b[4;1HWaiting")), URL)

    def test_hyperlink_target_beats_its_shortened_text(self):
        raw = f"open \x1b]8;;{URL}\x07{URL[:40]}…\x1b]8;;\x07 to sign in"
        self.assertEqual(last_url(url_text(raw)), URL)

    def test_next_word_is_not_taken_as_part_of_the_url(self):
        self.assertEqual(last_url("visit https://example.com/device\nAuthenticating\n", 80), "https://example.com/device")
        self.assertEqual(last_url("see https://example.com/a. Then press Enter\n"), "https://example.com/a")

    def test_the_last_url_wins(self):
        self.assertEqual(last_url(f"old https://a.example/x\n{wrapped(URL, 60)}"), URL)


if __name__ == "__main__":
    unittest.main()
