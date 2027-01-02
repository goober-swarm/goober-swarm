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

    def test_inline_handlers_are_whole_calls(self):
        # PR 79 put aria-label="..." inside five onchange="setSetting('x' ..., this.value)" attributes: the attribute
        # ended at the label's quote, so every Settings select (run mode included) silently did nothing.
        broken = [h for h in re.findall(r'\son[a-z]+="([^"]*)"', self.html) if h.count("(") != h.count(")")]
        self.assertEqual(broken, [], f"inline handlers cut short: {broken}")
        self.assertIsNone(re.search(r'\son[a-z]+="[^"]*\saria-label=$', self.html, re.M))
        for key in ("bidding", "review", "paid", "sandbox"):
            self.assertRegex(self.html, rf"onchange=\"setSetting\('{key}', this\.value")
        self.assertIn('onchange="setRunMode(this.value)"', self.html)   # asks first when it is "all", then the same setting
        self.assertIn("setSetting('run_mode', value)", self.script)

    def test_a_question_to_a_teammate_is_shown_with_its_answer(self):
        # #184: one bubble for both, also when other Goobers' messages came in between.
        body = self.script.split("function bubbles(msgs)", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("answerTo(msgs, i)", body)
        self.assertIn("consultBubble(", body)
        bubble = self.script.split("function consultBubble(", 1)[1].split("\n}\n", 1)[0]
        for text in ("q.body", "r.body"):   # a Goober's text goes through the escaping Markdown renderer
            self.assertEqual(bubble.count(text), bubble.count(f"linkifiedMd({text})"))
        self.assertIn("t.consults ?", self.script)

    def test_swarm_switch_asks_before_switching_off(self):
        body = self.script.split("async function togglePower()", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("ask(", body)
        self.assertIn("/api/swarm", body)

    def test_approval_badge_is_a_button_shown_with_hidden(self):
        # #66: the stylesheet's display:none used to win over style.display = ''.
        self.assertRegex(self.html, r'<button class="badge" id="approvec" hidden')
        self.assertNotRegex(self.html, r"#approvec \{[^}]*display:none")
        self.assertIn("$('approvec').hidden = !n", self.script)

    def test_the_chat_takes_any_text_file_and_says_no_out_loud(self):
        # A .py file was dropped without a word: the picker and attachFiles() took images only.
        self.assertRegex(self.html, r'<input type="file" id="filein" multiple hidden onchange="attachFiles\(\[\.\.\.this\.files\]\)')
        self.assertIn("can't be attached: only images and text or code files work here", self.script)
        self.assertIn("files:list.filter(a => !a.image)", self.script)

    def test_the_server_takes_every_answer_the_approval_card_offers(self):
        # "Allow everything in this task" sent "task", which the endpoint refused: decision: allow | always | deny.
        offered = set(re.findall(r"decideRun\('\$\{rid\}','(\w+)'", self.script))
        self.assertEqual(offered, {"allow", "task", "always", "deny"})
        api = (ROOT / "main.py").read_text().split("async def api_run_decision", 1)[1]
        taken = re.search(r"req\.decision not in \(([^)]*)\)", api)[1]
        self.assertEqual(set(re.findall(r'"(\w+)"', taken)), offered)

    def test_allow_all_is_about_the_task_not_a_command_named_all(self):
        body = self.script.split("async function runCommand(t)", 1)[1]
        self.assertLess(body.index("(all|everything)$/i.test(t)) return need() && allowTask(task.id)"), body.index("setSetting('run_allow'"))

    def test_paired_devices(self):
        # #289: the notice is a button shown with `hidden`, and Settings has everything the owner needs.
        self.assertRegex(self.html, r'<button class="badge" id="devnote" hidden')
        self.assertIn("$('devnote').hidden = !waits.length", self.script)
        self.assertIn('id="devbox"', self.html)
        self.assertRegex(self.script, r"function openSettings\(\) \{[^}]*devPoll\(\)")
        body = self.script.split("function renderDevices(", 1)[1].split("async function devLink", 1)[0]
        for word in ("Pair a device", "Allow", "Refuse", "Rename", "Remove", "Cancel this link", "vm.sh rebuild"): self.assertIn(word, body)
        for field in re.findall(r"\$\{((?:x|w)\.(?:name|code|id))\}", body): self.fail(f"{field} is put in the page without esc()")
        self.assertIn("ask(", self.script.split("async function devRemove(", 1)[1].split("\n}\n", 1)[0])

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

    def test_every_field_and_icon_button_has_a_name(self):
        # #76: placeholders are not names. A field needs aria-label, or must sit inside a <label>.
        bad = []
        for m in re.finditer(r"<(input|select|textarea)\b[^>]*", self.html):
            tag = m.group(0)
            if "aria-label=" in tag or re.search(r'\b(hidden|type="hidden"|name="username")', tag):
                continue
            before = self.html[:m.start()]
            if before.rfind("<label") > before.rfind("</label>"):
                continue
            bad.append(tag[:60])
        self.assertEqual(bad, [], f"fields without an accessible name: {bad}")
        for icon in ("📎", "🤝", "💬", "✕", "🔇", "↻", "🗑", "←"):
            for b in re.findall(rf"<button\b[^>]*>{re.escape(icon)}</button>", self.html):
                self.assertTrue("aria-label=" in b or icon in ("↻",) and "title=" in b, b)

    def test_colours_are_tokens_and_buttons_have_contrast(self):
        # #75: colours defined once; light text on the old green/amber failed WCAG AA.
        css = self.html.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertIn(":root {", css)
        for old in ("#238636", "#9e6a03", "color:#6e7681"):
            self.assertNotIn(old, css)
        self.assertNotRegex(css, r"font-size:10(\.5)?px")
        self.assertIn("STATUS_LABEL[t.status]", self.script)

    def test_open_task_is_a_page_of_tasks_and_has_no_global_setting(self):
        # #73: the Activity tab keeps its name; an open task highlights Tasks; no run-mode picker in a task.
        self.assertIn('<span class="tl">Activity</span>', self.html)
        self.assertNotIn("$('tab-chat').querySelector('.tl').textContent", self.script)
        self.assertIn("t === 'chat' && selTask ? 'tasks' : t", self.script)
        self.assertNotIn('class="runmode"', self.html)

    def test_one_primary_way_to_start(self):
        # #74: Start is the only start button outside "More ways to start".
        composer = self.html.split('<div class="newtask">', 1)[1].split('<details class="more"', 1)[0]
        self.assertEqual(re.findall(r"onclick=\"(new\w+)\(", composer), ["newTask"])
        more = self.html.split('<details class="more"', 1)[1].split("</details>", 1)[0]
        for fn in ("newDemo()", "newChat()", "newTemplate('fix-tests')", 'id="lead"'):
            self.assertIn(fn, more)

    def test_bridge_and_updates_live_in_settings_not_scout(self):
        # #72: the bridge kill switch belongs with settings, not under a compass labelled Scout.
        scout = self.html.split('id="pane-scout"', 1)[1].split('<div id="gitdlg"', 1)[0]
        settings = self.html.split('<div id="setdlg"', 1)[1].split('<div id="askdlg"', 1)[0]
        for el in ('id="bridgeEnabled"', 'id="updateEnabled"'):
            self.assertNotIn(el, scout)
            self.assertIn(el, settings)
        self.assertIn("refreshBridge(); refreshUpdate();", self.script.split("function openSettings()", 1)[1].split("\n", 1)[0])

    def test_pause_resume_wording(self):
        # #77: one word per concept.
        self.assertIn("'⏸ Pause'", self.script)
        self.assertNotIn("'⏸ Off'", self.script)


if __name__ == "__main__":
    unittest.main()
