"""Static contract checks for the full web app (static/index.html): the UX audit fixes (#65-#70) stay fixed."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYWORDS = {"if", "for", "while", "return", "switch", "function", "typeof", "await", "new"}


class WebAppUIContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "static" / "index.html").read_text()
        cls.script = cls.html.split("<script>", 1)[1]

    def defined(self, name):
        return re.search(rf"(function\s+{re.escape(name)}\s*\(|(const|let|var)\s+{re.escape(name)}\s*=)", self.script)

    def test_every_inline_handler_calls_a_defined_function(self):
        # #65: the SWARM switch called togglePower() for a week after its declaration was lost.
        called = set(re.findall(r'\son[a-z]+="\s*([A-Za-z_$][\w$]*)\(', self.html))
        called |= set(re.findall(r'\son[a-z]+="[^"]*?;\s*([A-Za-z_$][\w$]*)\(', self.html))
        missing = sorted(n for n in called - KEYWORDS if n != "$" and not self.defined(n))
        self.assertEqual(missing, [], f"inline handlers call undefined functions: {missing}")

    def test_swarm_switch_asks_before_switching_off(self):
        body = self.script.split("async function togglePower()", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("ask(", body)
        self.assertIn("/api/swarm", body)

    def test_approval_badge_is_a_button_shown_with_hidden(self):
        # #66: the stylesheet's display:none used to win over style.display = ''.
        self.assertRegex(self.html, r'<button class="badge" id="approvec" hidden')
        self.assertNotRegex(self.html, r"#approvec \{[^}]*display:none")
        self.assertIn("$('approvec').hidden = !n", self.script)

    def test_phone_viewport(self):
        # #67: without it phones lay the page out at ~980px and no small-screen rule applies.
        self.assertIn('<meta name="viewport" content="width=device-width, initial-scale=1"', self.html)

    def test_auth_wait_message_uses_current_page_address(self):
        wait_message = self.script.split("wait: ", 1)[1].split("\\n", 1)[0]
        self.assertIn("location.origin", wait_message)
        self.assertNotIn("http://127.0.0.1:5700", wait_message)

    def test_every_tab_has_a_restorable_hash_and_back_works(self):
        # #68: #scout fell back to Tasks on reload; tab changes replaced history so Back left the app.
        for h in ("'#tasks'", "'#chat'", "'#terms'", "'#goobers'", "'#scout'", "'#verse'"):
            self.assertIn(h, self.script.split("const TAB_HASH", 1)[1].split("\n", 1)[0])
        self.assertIn("addEventListener('popstate'", self.script)
        self.assertIn("'pushState'", self.script)

    def test_modal_dialogs_are_accessible(self):
        # #69: Escape, focus handling and roles for every modal; announced toasts.
        for dlg in ("gitdlg", "setdlg", "keydlg"):
            block = self.html.split(f'<div id="{dlg}"', 1)[1].split(">", 2)[1]
            self.assertIn('role="dialog"', block)
            self.assertIn('aria-modal="true"', block)
            self.assertNotIn(f"$('{dlg}').classList.add('open')", self.script)
        self.assertIn("e.key === 'Escape'", self.script.split("const DIALOGS", 1)[1])
        self.assertRegex(self.html, r'<div id="toast" role="status" aria-live="polite">')
        self.assertIn(".inert = on", self.script)

    def test_kill_and_reset_ask_first_and_appear_once(self):
        # #70: one click killed a Goober's turn; the buttons were repeated in the terminal header.
        self.assertNotIn("api('/api/agents/${n}/kill'", self.html.replace("async function killGoober", ""))
        for fn in ("killGoober", "resetGoober"):
            body = self.script.split(f"async function {fn}(n)", 1)[1].split("\n}\n", 1)[0]
            self.assertIn("ask(", body)
        self.assertEqual(self.html.count(">Kill</button>"), 1)
        self.assertEqual(self.html.count(">Reset</button>"), 1)


if __name__ == "__main__":
    unittest.main()
