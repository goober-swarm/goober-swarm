"""#174: a free tier's per-minute limits hold inside one MCP turn (many model requests), instead of the turn ending RATE."""
import asyncio
import unittest

from harness import Harness, P   # (puts orchestrator/ on the path)
import goober_tools as G          # noqa: E402
import pacing as PC               # noqa: E402


class PacerTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.p = PC.Pacer(clock=lambda: self.now)

    def test_unknown_models_are_not_paced(self):
        for _ in range(100): self.p.note("opencode/some-free", 50_000)
        self.assertEqual(self.p.wait("opencode/some-free", 50_000), 0.0)
        self.assertEqual(PC.result_cap("opencode/some-free"), PC.DEFAULT_CAP)

    def test_groq_requests_per_minute(self):
        m = "groq/openai/gpt-oss-120b"
        for _ in range(9): self.p.note(m, 10); self.now += 1   # 9 = 90% of 10 RPM
        w = self.p.wait(m, 10)
        self.assertAlmostEqual(w, 60 - 9, delta=0.01)            # until the first one leaves the window
        self.now += w
        self.assertEqual(self.p.wait(m, 10), 0.0)
        self.assertEqual(self.p.wait("groq/qwen/qwen3.8-27b", 10), 0.0)   # Groq limits are per model

    def test_groq_tokens_per_minute(self):
        m = "groq/openai/gpt-oss-120b"
        self.p.note(m, 5000); self.now += 10
        self.assertAlmostEqual(self.p.wait(m, 3000), 50, delta=0.01)   # 5000 + 3000 > 7200 (90% of 8K)
        self.assertEqual(self.p.wait(m, 2000), 0.0)
        self.assertAlmostEqual(self.p.wait(m, 9000), 50, delta=0.01)   # alone over the budget: a minute after the last

    def test_openrouter_is_one_account_wide_limit(self):
        for i in range(18): self.p.note(f"openrouter/model-{i}:free", 10)
        self.assertGreater(self.p.wait("openrouter/other:free", 10), 0)


class TurnPacingTests(unittest.IsolatedAsyncioTestCase):
    async def test_tool_results_are_held_back_and_capped_for_groq(self):
        async with Harness() as h:
            tt = h.swarm.turn_tools = G.TurnTools(h.swarm)
            slept = []

            async def fake_sleep(s): slept.append(s)
            tt.sleep = fake_sleep
            (h.repo / "big.txt").write_text("x" * 20000 + "\n")
            tid = h.task()
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", "g", "b"), h.swarm.tasks[tid], True, False, "")
            token = tt.open(ctx, model="groq/openai/gpt-oss-120b", prompt_chars=24000)   # ~6000 tokens
            out = await tt.call(f"Bearer {token}", "read", {"path": "big.txt"})
            self.assertIn("more characters", out)
            self.assertLessEqual(len(out), PC.result_cap("groq/openai/gpt-oss-120b") + 200)
            self.assertGreater(sum(slept), 30)          # 6000 + ~1000 tokens can't follow within the same minute

    async def test_unpaced_models_return_straight_away(self):
        async with Harness() as h:
            tt = h.swarm.turn_tools = G.TurnTools(h.swarm)
            slept = []

            async def fake_sleep(s): slept.append(s)
            tt.sleep = fake_sleep
            tid = h.task()
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", "g", "b"), h.swarm.tasks[tid], True, False, "")
            token = tt.open(ctx, model="opencode/x-free", prompt_chars=24000)
            for _ in range(5): await tt.call(f"Bearer {token}", "read", {"path": "a.py"})
            self.assertEqual(slept, [])


class EarlierAttemptTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_cut_off_tool_turn_hands_its_steps_on(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tt = h.swarm.turn_tools = G.TurnTools(h.swarm)
            for n in ("BLOOP", "SPLAT"): h.agents.agents[n].config.oc_session = True
            tid = h.task(lead="BLOOP")

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                await tt.call(f"Bearer {extra_env['GOOBER_TURN_TOKEN']}", "edit",
                              {"path": "a.py", "search": "print('hi')", "replace": "print('bye')"})
                return "RATE", "rate limited"
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "change the greeting")
            (m,) = h.queued("SPLAT")
            self.assertIn("[EARLIER ATTEMPT] BLOOP was cut off (RATE)", m.body)
            self.assertIn("EDIT:a.py", m.body)
            self.assertEqual((h.ws.active_repo / "a.py").read_text(), "print('bye')\n")


if __name__ == "__main__":
    unittest.main()
