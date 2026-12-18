"""Goober Scout checks: config validation, scheduled runs, candidate generation/approval, dynamic roster
loading and the registry's candidate store. Standard library only:  python3 -m unittest discover -s orchestrator/tests -v"""
import json
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A            # noqa: E402
import registry as REG        # noqa: E402
import scout as SC            # noqa: E402

CATALOGUE = json.dumps({"data": [
    {"id": "acme/toolfree:free", "name": "Toolfree", "context_length": 300_000,
     "pricing": {"prompt": "0", "completion": "0"},
     "architecture": {"input_modalities": ["text"]}, "supported_parameters": ["tools"]},
    {"id": "acme/bigthought:free", "name": "Bigthought", "context_length": 1_000_000,
     "pricing": {"prompt": "0", "completion": "0"},
     "architecture": {"input_modalities": ["text", "image"]}, "supported_parameters": ["reasoning"]},
    {"id": "acme/webdesigner:free", "name": "Webdesigner", "context_length": 131_072,
     "pricing": {"prompt": "0", "completion": "0"},
     "architecture": {"input_modalities": ["text", "image"]}, "supported_parameters": ["tools"]},
    {"id": "acme/codewright:free", "name": "Codewright", "context_length": 262_144,
     "pricing": {"prompt": "0", "completion": "0"},
     "architecture": {"input_modalities": ["text"]}, "supported_parameters": ["tools"]},
    {"id": "acme/paidmodel", "name": "Paidmodel", "context_length": 200_000,
     "pricing": {"prompt": "0.000001", "completion": "0.000002"},
     "architecture": {"input_modalities": ["text"]}, "supported_parameters": ["tools"]},
]}).encode()


def make_scout(tmp: Path, mode: str = "suggest", **cfg):
    reg = REG.Registry(tmp / "registry.json")
    scout = SC.GooberScout(reg, path=tmp / "discovery.json", clock=lambda: 1_000_000.0,
                           fetcher=lambda url: CATALOGUE)
    scout.config = SC.DiscoveryConfig(enabled=True, mode=mode, **cfg)
    return scout, reg


class Config(unittest.TestCase):
    def test_defaults_are_safe(self):
        """Disabled by default, weekly, suggest mode - the issue 7.6 defaults."""
        with tempfile.TemporaryDirectory() as td:
            cfg = SC.load_config(Path(td) / "missing.json")
            self.assertFalse(cfg.enabled)
            self.assertEqual(cfg.schedule, "weekly")
            self.assertEqual(cfg.mode, "suggest")

    def test_invalid_values_fall_back_to_safe_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "discovery.json"
            p.write_text(json.dumps({"enabled": "yes", "schedule": "sometimes", "mode": "yolo",
                                     "limits": {"max_models_per_scan": 9999, "max_candidates_per_run": -5}}))
            cfg = SC.load_config(p)
            self.assertFalse(cfg.enabled)          # a non-bool can never switch discovery on
            self.assertEqual(cfg.schedule, "weekly")
            self.assertEqual(cfg.mode, "suggest")
            self.assertEqual(cfg.max_models_per_scan, 30)
            self.assertEqual(cfg.max_candidates_per_run, 1)

    def test_state_write_is_atomic_and_owner_only(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "discovery.json"
            scout, _ = make_scout(Path(td))
            scout.path = path
            scout.state["last_run_at"] = 123.0
            scout._save_state()
            payload = json.loads(path.read_text())
            self.assertEqual(payload["state"]["last_run_at"], 123.0)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(Path(td).glob(".discovery-*.tmp")), [])

    def test_failed_atomic_replace_preserves_previous_state(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "discovery.json"
            path.write_text('{"previous": true}\n')
            scout, _ = make_scout(Path(td))
            scout.path = path
            with mock.patch("scout.os.replace", side_effect=OSError("simulated replace failure")):
                with self.assertRaises(OSError):
                    scout._save_state()
            self.assertEqual(json.loads(path.read_text()), {"previous": True})
            self.assertEqual(list(Path(td).glob(".discovery-*.tmp")), [])

    def test_update_config_validates(self):
        scout, _ = make_scout(Path(tempfile.mkdtemp()))
        with self.assertRaises(ValueError):
            scout.update_config({"mode": "yolo"})
        with self.assertRaises(ValueError):
            scout.update_config({"schedule": "solstices"})
        with self.assertRaises(ValueError):
            scout.update_config({"enabled": "sure"})
        with self.assertRaises(ValueError):
            scout.update_config({"mood": "cheerful"})
        self.assertEqual(scout.update_config({"enabled": True, "schedule": "daily"})["config"]["schedule"], "daily")


class Pipeline(unittest.TestCase):
    def test_disabled_scheduler_skips_runs(self):
        with tempfile.TemporaryDirectory() as td:
            scout, _ = make_scout(Path(td))
            scout.config.enabled = False
            report = scout.run()
            self.assertEqual(report.get("skipped"), "discovery is disabled")
            self.assertEqual(list(scout.registry.goobers), [])

    def test_manual_run_works_while_disabled(self):
        with tempfile.TemporaryDirectory() as td:
            scout, _ = make_scout(Path(td))
            scout.config.enabled = False
            report = scout.run(manual=True)
            self.assertIn("scanned", report)

    def test_discovery_mode_proposes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td), mode="discovery")
            report = scout.run()
            self.assertEqual(report["proposed"], 0)
            self.assertEqual(list(reg.goobers), [])
            self.assertGreater(report["fresh_free"], 0)   # the catalogue's free entries were seen

    def test_suggest_mode_proposes_free_candidates_only(self):
        """Free-suffixed entries become proposals; paid ids and curated models never do (7.6)."""
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td), mode="suggest")
            report = scout.run()
            self.assertEqual(report["proposed"], report["fresh_free"])
            models = {g["model_id"] for g in reg.goobers.values()}
            self.assertNotIn("openrouter/acme/paidmodel", models)
            self.assertNotIn("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", models)  # curated: skipped
            for g in reg.goobers.values():
                self.assertEqual(g["status"], "proposed")
                self.assertIn(g["role"], REG.ROLES)
                self.assertTrue(g["name"].isupper())
                self.assertIn("opencode", g["runtime_id"])
                self.assertTrue(g["avatar"].startswith("Original mascot:"))

    def test_second_run_does_not_duplicate_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td))
            first = scout.run()
            second = scout.run()
            self.assertEqual(second["proposed"], 0)           # every free id is already proposed
            self.assertEqual(len(reg.goobers), first["proposed"])
            self.assertEqual(second["fresh_free"], 0)         # all free ids are now known

    def test_max_candidates_per_run_is_respected(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td), mode="suggest", max_candidates_per_run=2)
            report = scout.run()
            self.assertEqual(report["proposed"], 2)
            self.assertEqual(len(reg.goobers), 2)

    def test_auto_mode_fails_closed_without_verified_evidence_and_benchmark(self):
        """Untrusted catalogue hints alone must never auto-register a model (7.5)."""
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td), mode="auto")
            report = scout.run()
            self.assertEqual(report["auto_approved"], 0)
            self.assertEqual(report["auto_blocked"], report["proposed"])
            self.assertGreater(report["auto_blocked"], 0)
            for g in reg.goobers.values():
                self.assertEqual(g["status"], "proposed")
                self.assertFalse(g["experimental"])
                self.assertEqual(g["auto_approval_blocked"],
                                 "verified_pricing_terms_and_benchmark_required")

    def test_concurrent_scan_is_rejected_without_duplicate_registry_writes(self):
        import threading
        with tempfile.TemporaryDirectory() as td:
            entered = threading.Event()
            release = threading.Event()
            def slow_fetch(url):
                entered.set()
                if not release.wait(3):
                    raise OSError("test fetch timed out")
                return CATALOGUE
            scout, reg = make_scout(Path(td))
            scout.fetcher = slow_fetch
            result = {}
            worker = threading.Thread(target=lambda: result.setdefault("first", scout.run(manual=True)))
            worker.start()
            self.assertTrue(entered.wait(2))
            second = scout.run(manual=True)
            self.assertEqual(second.get("skipped"), "a discovery scan is already running")
            release.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertGreater(result["first"]["proposed"], 0)
            self.assertEqual(len(reg.goobers), result["first"]["proposed"])

    def test_candidate_decision_and_config_update_reject_during_scan(self):
        import threading
        with tempfile.TemporaryDirectory() as td:
            entered = threading.Event()
            release = threading.Event()
            def slow_fetch(url):
                entered.set()
                if not release.wait(3):
                    raise OSError("test fetch timed out")
                return CATALOGUE
            scout, reg = make_scout(Path(td))
            scout.fetcher = slow_fetch
            # A pre-existing candidate makes the approval path independently testable.
            reg.add_goober_candidate({"id": "scout-existing", "model_id": "openrouter/acme/x:free",
                                      "name": "WUGGLE", "role": "spark", "talents": "t", "avatar": "a",
                                      "status": "proposed", "experimental": False, "registered": False,
                                      "blocked": "", "runtime_id": "opencode", "context": 0, "source": "test",
                                      "evidence": {}, "created_at": 0.0, "decided_at": None})
            worker = threading.Thread(target=lambda: scout.run(manual=True))
            worker.start()
            self.assertTrue(entered.wait(2))
            with self.assertRaisesRegex(RuntimeError, "scan is running"):
                scout.approve("scout-existing")
            with self.assertRaisesRegex(RuntimeError, "scan is running"):
                scout.update_config({"schedule": "daily"})
            release.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(reg.goobers["scout-existing"]["status"], "proposed")

    def test_scan_error_lands_in_report_and_reschedules(self):
        with tempfile.TemporaryDirectory() as td:
            scout, _ = make_scout(Path(td))
            scout.fetcher = lambda url: (_ for _ in ()).throw(OSError())
            report = scout.run(manual=True)
            self.assertIn("error", report)
            self.assertGreater(scout.state["next_run_at"], 0)

    def test_deterministic_identity(self):
        """The same model id always yields the same candidate name/avatar (issue 4: stable identity)."""
        with tempfile.TemporaryDirectory() as td:
            a, _ = make_scout(Path(td) / "a")
            b, _ = make_scout(Path(td) / "b")
            ra, rb = a.run(), b.run()
            na = sorted(g["name"] for g in a.registry.goobers.values())
            nb = sorted(g["name"] for g in b.registry.goobers.values())
            self.assertEqual(na, nb)
            self.assertEqual(ra["candidates"], rb["candidates"])

    def test_role_matching(self):
        self.assertEqual(SC.GooberScout._role_for("acme/webdesigner:free", 131_072, {}), "pixel")
        self.assertEqual(SC.GooberScout._role_for("acme/codewright:free", 262_144, {}), "forge")
        self.assertEqual(SC.GooberScout._role_for("acme/bigthought:free", 1_000_000, {}), "atlas")
        self.assertEqual(SC.GooberScout._role_for("openrouter/auto:free", 65_536, {}), "relay")
        self.assertEqual(SC.GooberScout._role_for("acme/plain:free", 20_000, {}), "spark")


class Approval(unittest.TestCase):
    def test_approve_reject_and_audit(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td))
            scout.run()
            cid = next(iter(reg.goobers))
            approved = scout.approve(cid)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(approved["decided_at"], 1_000_000.0)
            scout.reject(next(k for k in reg.goobers if k != cid))
            counts = {s: scout.list_candidates(s) and len(scout.list_candidates(s)) for s in ("approved", "rejected")}
            self.assertEqual(counts["approved"], 1)
            self.assertEqual(counts["rejected"], 1)
            self.assertIn("approved", [e["event"] for e in scout.status()["audit"]])
            with self.assertRaises(KeyError):
                scout.approve("scout-nope")

    def test_candidates_and_flags_survive_a_restart(self):
        """registry.json roundtrip: the approval flow is durable (7.6 resumable)."""
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td))
            scout.run()
            cid = next(iter(reg.goobers))
            scout.approve(cid)
            reg2 = REG.Registry(Path(td) / "registry.json")
            self.assertIn(cid, reg2.goobers)
            self.assertEqual(reg2.goobers[cid]["status"], "approved")


class DynamicRoster(unittest.TestCase):
    def test_approved_candidate_becomes_a_goober(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td))
            scout.run()
            cid = next(k for k, g in reg.goobers.items() if g["model_id"].startswith("openrouter/"))
            scout.approve(cid)
            extra = A.load_dynamic_roster(reg)
            self.assertEqual(len(extra), 1)
            cfg = extra[0]
            self.assertEqual(cfg.runtime_id, "opencode")
            self.assertEqual(cfg.provider_id, "openrouter")
            self.assertEqual(cfg.requires_env, "OPENROUTER_API_KEY")
            self.assertEqual(cfg.model, reg.goobers[cid]["model_id"])
            self.assertEqual(reg.goobers[cid]["registered"], True)
            self.assertFalse(cfg.name in {c.name for c in A.ROSTER})

    def test_rejected_and_proposed_candidates_are_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td))
            scout.run()
            self.assertEqual(A.load_dynamic_roster(reg), [])   # nothing approved yet

    def test_unsupported_runtime_is_blocked_not_crashed(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td))
            reg.add_goober_candidate({"id": "scout-x", "model_id": "zai/glm-4.7-flash", "name": "WUGGLE",
                                      "role": "forge", "talents": "t", "avatar": "a", "status": "approved",
                                      "experimental": False, "registered": False, "blocked": "",
                                      "runtime_id": "opencode", "context": 0, "source": "test",
                                      "evidence": {}, "created_at": 0.0, "decided_at": 0.0})
            self.assertEqual(A.load_dynamic_roster(reg), [])
            self.assertEqual(reg.goobers["scout-x"]["blocked"], "runtime_not_supported")

    def test_name_collision_is_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td))
            reg.add_goober_candidate({"id": "scout-y", "model_id": "openrouter/acme/toolfree:free",
                                      "name": A.ROSTER[0].name, "role": "forge", "talents": "t",
                                      "avatar": "a", "status": "approved", "experimental": False,
                                      "registered": False, "blocked": "", "runtime_id": "opencode",
                                      "context": 0, "source": "test", "evidence": {},
                                      "created_at": 0.0, "decided_at": 0.0})
            self.assertEqual(A.load_dynamic_roster(reg), [])
            self.assertEqual(reg.goobers["scout-y"]["blocked"], "name_collision")

    def test_experimental_candidates_are_labelled(self):
        with tempfile.TemporaryDirectory() as td:
            scout, reg = make_scout(Path(td))
            reg.add_goober_candidate({"id": "scout-z", "model_id": "openrouter/acme/toolfree:free",
                                      "name": "WUGGLE", "role": "forge", "talents": "fast edits",
                                      "avatar": "a", "status": "approved", "experimental": True,
                                      "registered": False, "blocked": "", "runtime_id": "opencode",
                                      "context": 0, "source": "test", "evidence": {},
                                      "created_at": 0.0, "decided_at": 0.0})
            extra = A.load_dynamic_roster(reg)
            self.assertTrue(extra[0].talents.startswith("[EXPERIMENTAL] "))


class SchedulerMath(unittest.TestCase):
    def test_intervals(self):
        scout, _ = make_scout(Path(tempfile.mkdtemp()))
        for name, seconds in SC.SCHEDULES.items():
            scout.config.schedule = name
            self.assertEqual(scout.interval(), seconds)

    def test_due_respects_enabled_and_next_run(self):
        with tempfile.TemporaryDirectory() as td:
            scout, _ = make_scout(Path(td))
            scout.config.enabled = False
            self.assertFalse(scout.due())                     # disabled: never due
            scout.config.enabled = True
            self.assertTrue(scout.due())                      # never ran: due now
            scout.state["next_run_at"] = 2_000_000.0
            self.assertFalse(scout.due())

    def test_leftover_running_flag_cannot_wedge_the_scheduler(self):
        """A crash mid-run must not block future scans (7.6 resumable)."""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "discovery.json"
            p.write_text(json.dumps({"enabled": True, "schedule": "weekly", "mode": "suggest",
                                     "state": {"running": True, "last_run_at": 1.0, "next_run_at": 2.0}}))
            scout = SC.GooberScout(REG.Registry(Path(td) / "registry.json"), path=p,
                                   fetcher=lambda url: CATALOGUE)
            self.assertNotIn("running", scout.state)
            self.assertTrue(scout.due() or scout.state["next_run_at"] >= 2.0)


class CuratedExpansion(unittest.TestCase):
    def test_new_frontier_free_models_are_curated_and_routable(self):
        reg = REG.Registry(Path(tempfile.mkdtemp()) / "registry.json")
        for mid in ("openrouter/meta/muse-ember-1.1:free", "openrouter/google/gemma-4-26b-a4b-it:free",
                    "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
                    "openrouter/recursive/flint-v1.1:free", "openrouter/nvidia/nemotron-3.5-super-vl:free",
                    "openrouter/nvidia/nemotron-3.5-lightning:free", "openrouter/openrouter/free"):
            m = reg.models.get(mid)
            self.assertIsNotNone(m, mid)
            self.assertTrue(m.verified, mid)
            self.assertEqual(m.classification, REG.FREE_LIMITED, mid)
        self.assertIsNotNone(reg.provider_of_model("openrouter/meta/muse-ember-1.1:free"))
        gone = reg.models["openrouter/particle-ai/particle-1:free"]       # #39: priced now, never routed as free
        self.assertEqual(gone.classification, REG.PAID)
        self.assertNotIn(gone.classification, reg.routable_classifications())
        self.assertFalse(reg.models["opencode/flint-40b-free"].verified)

    def test_issue_link_candidates_stay_unverified(self):
        """2.3: community-list leads ship as UNKNOWN candidates, never as routable free models."""
        # #43: bare "openai/gpt-oss-120b" (and its siblings "openai/gpt-oss-20b",
        # "qwen/qwen3.8-27b") are no longer candidates: the groq/-prefixed models
        # "groq/openai/gpt-oss-120b", "groq/openai/gpt-oss-20b", "groq/qwen/qwen3.8-27b"
        # are now verified FREE_LIMITED — covered by test_registry.test_groq_goobers_free_plan.
        # #45: "@cf/openai/gpt-oss-120b" is no longer a candidate either: Cloudflare's own model page and
        # pricing table verified it (context, tools, zero retention, Neuron cost); see test_registry.
        reg = REG.Registry(Path(tempfile.mkdtemp()) / "registry.json")
        for mid in ("glm-4.7-flash", "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
                    "moonshotai/kimi-k2-thinking", "gemini-flash-latest", "command-a"):
            m = reg.models.get(mid)
            self.assertIsNotNone(m, mid)
            self.assertFalse(m.verified, mid)
            self.assertEqual(m.classification, REG.UNKNOWN, mid)
            self.assertIn("CANDIDATE", m.note, mid)


class RosterIntegrity(unittest.TestCase):
    def test_new_goobers_are_wired_correctly(self):
        names = {c.name: c for c in A.ROSTER}
        for name, model, role in (
                ("PRISM", "openrouter/meta/muse-ember-1.1:free", "atlas"),
                ("GLITCH", "openrouter/google/gemma-4-26b-a4b-it:free", "pixel"),
                ("OMNI", "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "scout"),
                ("CHISEL", "openrouter/recursive/flint-v1.1:free", "patch"),
                ("JAM", "openrouter/openrouter/free", "relay")):
            c = names[name]
            self.assertEqual(c.model, model, name)
            self.assertEqual(c.role, role, name)
            self.assertEqual(c.provider_id, "openrouter", name)
            self.assertEqual(c.requires_env, "OPENROUTER_API_KEY", name)
            self.assertTrue(c.tier.startswith("free"), name)
            self.assertTrue(c.avatar.startswith("Original mascot:"), name)

    def test_december_10_refresh(self):
        """#39: PRISM and SQUONK keep their identity on live free models; SLURP, ZORP and BLIP are hatched."""
        names = {c.name: c for c in A.ROSTER}
        reg = REG.Registry(Path(tempfile.mkdtemp()) / "registry.json")
        self.assertEqual((names["SQUONK"].model, names["SQUONK"].role, names["SQUONK"].talents),
                         ("opencode/flint-v1.1-free", "forge", "SWE-style multi-file fixes"))
        self.assertEqual((names["PRISM"].role, names["PRISM"].talents),
                         ("atlas", "1M-token multimodal reasoning & cross-file synthesis"))
        for name, model, role, provider, logs in (
                ("SLURP", "opencode/subq-savant-1.4-free", "atlas", "opencode-pool", False),
                ("ZORP", "opencode/muse-ember-1.1-free", "forge", "opencode-pool", True),
                ("BLIP", "openrouter/liquid/lfm-3-1.7b:free", "spark", "openrouter", True),
                ("SQUONK", "opencode/flint-v1.1-free", "forge", "opencode-pool", True)):
            c = names[name]
            self.assertEqual((c.model, c.role, c.provider_id, c.logs_prompts), (model, role, provider, logs), name)
            self.assertEqual("🔍" in c.provider, logs, name)
            self.assertTrue(c.tier.startswith("free"), name)
            if name != "SQUONK": self.assertTrue(c.avatar.startswith("Original mascot:"), name)
            m = reg.models[model]
            self.assertTrue(m.verified, model)
            self.assertIn(m.classification, reg.routable_classifications(), model)
            self.assertEqual(m.logs_prompts, logs, model)
        self.assertEqual(len(names), len(A.ROSTER))                     # names stay unique

    def test_plonk_keeps_identity_on_a_live_free_model(self):
        """ERNIE 5.5 Flash left the catalogue's free list; PLONK keeps name/role/talents, model moves."""
        plonk = {c.name: c for c in A.ROSTER}["PLONK"]
        self.assertEqual(plonk.model, "openrouter/nvidia/nemotron-3.5-lightning:free")
        self.assertEqual(plonk.role, "scribe")
        self.assertEqual(plonk.talents, "Fast drafts & translations")

    def test_every_roster_entry_points_at_curated_models(self):
        reg = REG.Registry(Path(tempfile.mkdtemp()) / "registry.json")
        for c in A.ROSTER:
            if c.model:
                self.assertIn(c.model, reg.models, f"{c.name}: {c.model}")

    def test_all_twelve_roles_are_covered(self):
        used = {c.role for c in A.ROSTER if c.role}
        self.assertEqual(used, set(REG.ROLES))


if __name__ == "__main__":
    unittest.main()
