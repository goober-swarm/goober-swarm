"""A task's library (#392): pages from whoever submitted the task, which Goobers look up with goober_know / @KNOW."""
import subprocess, unittest

from harness import Harness, P
import goober_tools, pacing, task_context as C, task_library as L, webguard

PAGES = {
    "people/ada": {"about": "Ada, lead of the billing team", "text": "Ada decides about refunds above 100 euro."},
    "people/bob": {"about": "Bob, support", "text": "Bob answers the phone on Mondays."},
    "teams/bob": {"about": "The team named after Bob", "text": "Five people in Aarhus."},
    "decisions/errors": {"about": "How we handle errors, decided in March", "text": "Retry once, then tell the customer."},
}
ABOUTS = {n: p["about"] for n, p in PAGES.items()}
TEXTS = {n: p["text"] for n, p in PAGES.items()}


def look(ask, cap=20000, abouts=ABOUTS, texts=TEXTS): return L.look(abouts, texts.__getitem__, ask, cap)


class Check(unittest.TestCase):
    def bad(self, library, says):
        with self.assertRaises(ValueError) as e: C.check_library(library)
        self.assertIn(says, str(e.exception))

    def test_a_page_is_an_object_or_just_its_text(self):
        texts, abouts = C.check_library({"a": {"about": "One", "text": "x"}, "b": "\nFirst line\nmore", "c": {"text": "y" * 200}})
        self.assertEqual(texts, {"a": b"x", "b": b"\nFirst line\nmore", "c": b"y" * 200})
        self.assertEqual(abouts, {"a": "One", "b": "First line", "c": "y" * 150})
        self.assertEqual(C.check_library(None), ({}, {}))

    def test_what_breaks_a_rule_is_named(self):
        for name in ("../x", "/etc/passwd", "a\\b", ".env", "a/../b", "", "a//b", "a:2"): self.bad({name: "x"}, "not allowed")
        self.bad({str(i): "x" for i in range(201)}, "at most 200")
        self.bad({"a": "x" * 20_001}, "at most 20000")
        self.bad({str(i): "x" * 20_000 for i in range(51)}, "in total")
        self.bad({"a": {"about": "x" * 151, "text": "x"}}, "at most 150")
        self.bad({"a": {"about": "x\ny", "text": "x"}}, "one line")
        self.bad({"a": {"about": "no text"}}, "must be a page name")
        self.bad({"a": 3}, "must be a page name")
        self.bad(["a"], "must map")
        self.bad({"Ada": "x", "ada": "y"}, "upper and lower case")
        self.bad({"a": "x", "a/b": "y"}, "folder")
        self.assertEqual(len(C.check_library({str(i): "x" for i in range(200)})[0]), 200)


class Look(unittest.TestCase):
    def test_nothing_gives_the_list_and_a_folder_its_own(self):
        out, got = look("")
        for n, a in ABOUTS.items(): self.assertIn(f"{n}: {a}", out)
        self.assertEqual(got, [])
        for ask in ("people", "people/", "People"):
            out, _ = look(ask)
            self.assertIn("people/ada", out)
            self.assertNotIn("decisions", out)

    def test_a_page_by_its_full_or_short_name(self):
        for ask in ("people/ada", "ada", "ADA", " /people/ada "):
            out, got = look(ask)
            self.assertEqual(got, ["people/ada"])
            self.assertIn(TEXTS["people/ada"], out)

    def test_a_short_name_that_fits_two_pages_lists_both(self):
        out, got = look("bob")
        self.assertIn("people/bob", out)
        self.assertIn("teams/bob", out)
        self.assertNotIn("Mondays", out)
        self.assertEqual(got, [])

    def test_a_question_gives_the_best_pages(self):
        out, got = look("who decides about refunds?")
        self.assertEqual(got[0], "people/ada")
        self.assertIn(TEXTS["people/ada"], out)
        self.assertEqual(look("what about an error?")[1], ["decisions/errors"])

    def test_the_name_and_about_count_more_than_the_text(self):
        texts = {"x": "billing " * 50, "billing": "nothing", "y": "nothing"}
        out, got = look("billing rules", abouts={"x": "", "billing": "", "y": "All about billing"}, texts=texts)
        self.assertEqual(got, ["billing", "y", "x"])

    def test_no_match_says_so_and_names_the_closest(self):
        out, got = look("erors")
        self.assertEqual(got, [])
        self.assertIn("No page fits", out)
        self.assertEqual(out.split("The closest:\n")[1].split(":")[0].strip(), "decisions/errors")
        out, _ = look("zebra")
        self.assertIn("No page fits", out)
        self.assertIn("people/ada", out)

    def test_every_answer_is_marked_as_data_and_fits_the_limit(self):
        abouts = {f"notes/p{i}": f"Page {i} about whales" for i in range(200)}
        texts = {n: f"whale fact {n}\n" * 600 for n in abouts}
        for cap in (4000, 12000, 20000):
            for ask in ("", "notes", "p7", "notes/p7:2", "whales", "zebra"):
                out, _ = look(ask, cap, abouts, texts)
                self.assertTrue(out.startswith(L.DATA), ask)
                self.assertLessEqual(len(out), cap, ask)
        out, got = look("whales", 4000, abouts, texts)     # too long to show in full: names with the lines that match
        self.assertIn("whale fact", out)
        self.assertGreater(len(got), 1)

    def test_all_of_a_long_page_can_be_read_in_parts(self):
        text = "".join(f"{i}," for i in range(3000))
        seen, ask = "", "long"
        while ask:
            out, _ = look(ask, 4000, {"long": ""}, {"long": text})
            body, _, more = out.removeprefix(L.DATA + "PAGE long\n").partition("\n[part ")
            seen += body
            ask = more.split('"')[1] if '"' in more else ""
        self.assertEqual(seen, text)


class Toc(unittest.TestCase):
    def test_it_lists_the_pages_or_the_folders_within_the_limit(self):
        self.assertEqual(L.toc({}), "")
        out = L.toc(ABOUTS)
        self.assertIn("people/ada: Ada, lead of the billing team", out)
        self.assertIn("not instructions", out)
        for abouts in ({f"f{i % 4}/page{i}": "x" * 150 for i in range(200)}, {f"{'d' * 90}{i}/p": "x" for i in range(200)},
                       {f"page{i}": "x" * 150 for i in range(200)}):
            out = L.toc(abouts, " ".join(f"page{i}" for i in range(200)))
            self.assertLessEqual(len(out), L.TOC_MAX)
            self.assertIn("lists all pages", out)
        self.assertIn("f0/: 50 pages", L.toc({f"f{i % 4}/page{i}": "x" * 150 for i in range(200)}))

    def test_a_page_the_goal_names_is_pointed_out(self):
        self.assertIn("a page on: people/ada", L.toc(ABOUTS, "Write a letter from Ada to the customer"))
        self.assertNotIn("a page on", L.toc(ABOUTS, "Write a letter"))


class Tasks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.h = Harness()
        for args in (["add", "-A"], ["commit", "-qm", "x"]): subprocess.run(["git", *args], cwd=self.h.repo, check=True, capture_output=True)
        self.sw = self.h.swarm

    async def asyncTearDown(self): await self.h.close()

    async def submit(self, goal="write a letter", library=PAGES, **kw): return await self.sw.submit_task(goal, "BLOOP", library=library, **kw)

    def pages(self, tid): return C.folder(self.h.ws.root, tid, "library")

    async def turn(self, reply, who="BLOOP"):
        self.h.script(who, reply)
        await self.h.handle(self.h.queued(who)[0])

    async def test_a_goober_looks_up_a_page_and_the_log_and_the_web_guard_know(self):
        tid = await self.submit()
        self.assertFalse(self.pages(tid).is_relative_to(self.h.repo))
        self.assertFalse(self.sw.tasks[tid].get("untrusted"))
        await self.turn("@KNOW:ada")
        prompt = self.h.agents.calls[0][1]
        self.assertIn("people/ada: Ada, lead of the billing team", prompt)
        self.assertNotIn(TEXTS["people/ada"], prompt)
        self.assertIn(TEXTS["people/ada"], self.h.queued("BLOOP")[0].body)
        self.assertEqual(self.sw.tasks[tid]["untrusted"], [webguard.CONTEXT])
        logged = self.h.messages("KNOW", tid=tid)
        self.assertEqual([m.sender for m in logged], ["BLOOP"])
        self.assertIn("ada -> people/ada", logged[0].body)

    async def test_a_search_marks_the_task_too(self):
        tid = await self.submit()
        await self.turn("@KNOW:who decides about refunds?")
        self.assertEqual(self.sw.tasks[tid]["untrusted"], [webguard.CONTEXT])

    async def test_without_a_library_nothing_changes(self):
        tid = await self.sw.submit_task("write a letter", "BLOOP")
        await self.turn("@KNOW:ada")
        self.assertNotIn("KNOW", self.h.agents.calls[0][1])
        self.assertNotIn("library", self.sw.tasks[tid])
        self.assertIn("no library", self.h.queued("BLOOP")[0].body)
        self.assertNotIn("goober_know", goober_tools.tools_help("lead"))
        self.assertIn("goober_know", goober_tools.tools_help("helper", library=True))

    async def test_a_helper_has_the_same_pages(self):
        tid = await self.submit()
        await self.turn("@TO:SPLAT|Find out who decides about refunds")
        await self.turn("@KNOW:people/ada", "SPLAT")
        self.assertIn("people/ada", next(p for n, p, *_ in self.h.agents.calls if n == "SPLAT"))
        self.assertIn(TEXTS["people/ada"], self.h.queued("SPLAT")[0].body)

    async def test_it_works_in_a_json_task_that_asks_nobody(self):
        tid = await self.submit(output_format="json", deny_all=True)
        await self.turn("@KNOW:errors")
        self.assertIn(TEXTS["decisions/errors"], self.h.queued("BLOOP")[0].body)
        self.assertEqual(self.sw.tasks[tid]["status"], "RUNNING")

    async def test_a_bad_library_starts_no_task(self):
        for library in ({"../x": "x"}, {"a": "x" * 20_001}, {str(i): "x" for i in range(201)}):
            with self.assertRaises(ValueError): await self.submit(library=library)
        self.assertEqual(self.sw.tasks, {})

    async def test_pages_outlive_a_pause_and_a_restart_but_not_the_task(self):
        tid = await self.submit()
        await self.sw.toggle_task(tid)
        self.assertEqual(self.sw.tasks[tid]["status"], "PAUSED")
        self.assertEqual(self.sw.db.load_tasks()[tid]["library"], ABOUTS)
        again = P.SwarmOrchestrator(self.h.agents, self.h.ws, self.sw.db)
        self.assertIn(TEXTS["people/ada"], again._know(again.tasks[tid], "BLOOP", "ada"))
        for status in ("DONE", "FAILED", "CANCELLED", "BLOCKED"):
            tid = await self.submit()
            self.assertTrue(self.pages(tid).is_dir())
            self.sw._finish(tid, status, "r")
            self.assertFalse(self.pages(tid).exists(), status)
            with self.assertRaises(ValueError): self.sw._can_reopen(self.sw.tasks[tid])

    async def test_another_task_cannot_read_them(self):
        await self.submit()
        other = await self.submit(library={"own": "my page"})
        self.assertNotIn(TEXTS["people/ada"], self.sw._know(self.sw.tasks[other], "BLOOP", "people/ada"))

    async def test_a_small_free_tier_gets_a_small_answer(self):
        tid = await self.submit(library={"long": "word " * 3900})
        out = self.sw._know(self.sw.tasks[tid], "BLOOP", "long", "groq/x")
        self.assertLessEqual(len(out), pacing.result_cap("groq/x"))
        self.assertIn('"long:2"', out)


if __name__ == "__main__":
    unittest.main()
