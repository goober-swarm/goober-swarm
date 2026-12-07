"""Registry + roster identity tests (issue #7 milestone 1): the five-concept data layer.

Every Goober in ROSTER must point at real provider/runtime records, roles must come from the
catalog, classifications must be honest (no trial-as-free, no invented quotas), and no credential
value may ever reach a registry record or its JSON. Standard library only."""
import sys, tempfile, json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A             # noqa: E402
import registry as R           # noqa: E402
import db as DB                # noqa: E402
import unittest


class TestCuratedCatalog(unittest.TestCase):
    def setUp(self):
        self.reg = R.Registry()   # fresh in-memory merge; load() reads the real file if present (additive only)

    def test_curated_providers_exist(self):
        for pid in ("opencode-pool", "openrouter", "groq", "anthropic", "venice", "mistral"):
            self.assertIn(pid, self.reg.providers, pid)
        # every classification value is one of the six honest buckets
        for p in self.reg.providers.values():
            self.assertIn(p.classification, R.CLASSIFICATIONS, p.id)

    def test_roster_providers_verified(self):
        """Providers the live roster runs on daily must be verified + classified (never UNKNOWN)."""
        for c in A.ROSTER:
            if not c.provider_id:
                self.fail(f"{c.name} has no provider_id")
            p = self.reg.providers.get(c.provider_id)
            self.assertIsNotNone(p, f"{c.name}: unknown provider {c.provider_id}")
            self.assertTrue(p.verified, f"{c.name}: provider {c.provider_id} not verified")
            self.assertNotEqual(p.classification, R.UNKNOWN, f"{c.name}: unclassified provider")

    def test_honest_classification(self):
        """2.3: no trial described as a free tier; paid stays paid; no invented quotas."""
        self.assertEqual(self.reg.providers["venice"].classification, R.PAID)
        self.assertEqual(self.reg.providers["anthropic"].classification, R.PAID)
        self.assertEqual(self.reg.providers["sourcegraph-amp"].classification, R.PAID)
        self.assertEqual(self.reg.providers["opencode-pool"].classification, R.FREE_RECURRING)
        self.assertEqual(self.reg.providers["openrouter"].classification, R.FREE_LIMITED)
        self.assertFalse(self.reg.providers["google-ai-studio"].verified)   # candidate, not a promise
        self.assertEqual(self.reg.providers["google-ai-studio"].classification, R.UNKNOWN)
        self.assertIn("CANDIDATE", self.reg.providers["cloudflare-workers-ai"].notes)

    def test_all_roster_models_registered(self):
        for c in A.ROSTER:
            if c.model:
                self.assertIn(c.model, self.reg.models, f"{c.name}: model {c.model} not in registry")
                self.assertEqual(self.reg.models[c.model].provider_id, c.provider_id)

    def test_runtimes_cover_roster(self):
        for c in A.ROSTER:
            rid = c.runtime_id or c.cmd[0]
            self.assertIn(rid, self.reg.runtimes, f"{c.name}: runtime {rid} missing")
        self.assertTrue(self.reg.runtimes["opencode"].session)     # oc_session plumbing
        self.assertTrue(self.reg.runtimes["opencode"].model_selectable)

    def test_local_probes_are_detect_only(self):
        """probe_local must never invent models: LOCAL classification only when the binary exists."""
        found = self.reg.probe_local()
        for pid in found:
            self.assertEqual(self.reg.providers[pid].classification, R.LOCAL)
        for m in self.reg.models.values():   # no local model is advertised from thin air
            if m.provider_id in ("ollama", "llamacpp"):
                self.fail(f"model {m.id} claims a local provider without a real probe/pull")

    def test_role_catalog_and_assignments(self):
        self.assertEqual(len(R.ROLE_CATALOG), 12)
        for role in R.ROLES:
            r = R.role_of(role)
            self.assertTrue(r["name"] and r["speciality"] and r["avatar"], role)
        for c in A.ROSTER:
            self.assertIn(c.role, R.ROLES, f"{c.name}: role {c.role!r} not in catalog")
        # every goober with a vision-capable job label is not forced into pixel; but pixel must exist
        self.assertIn("pixel", R.ROLES)


class TestRegistryPersistence(unittest.TestCase):
    def test_discovered_entries_persist_and_merge(self):
        """A discovered provider/model survives save/load; a curated id cannot be overridden by accident."""
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "registry.json"
            reg = R.Registry(path)
            reg.add_provider(R.ProviderRecord(id="new-provider", name="Discovered", classification=R.UNKNOWN))
            reg.add_model(R.ModelRecord(id="new-provider/model-x", provider_id="new-provider"))
            reg.add_model(R.ModelRecord(id="opencode/big-pickle", provider_id="someone-else"))  # curated clash
            reg2 = R.Registry(path)
            self.assertIn("new-provider", reg2.providers)
            self.assertIn("new-provider/model-x", reg2.models)
            self.assertEqual(reg2.models["opencode/big-pickle"].provider_id, "opencode-pool")  # curated wins
            data = json.loads(path.read_text())
            self.assertEqual(set(data.keys()), {"providers", "models"})
            self.assertNotIn("opencode-pool", {r["id"] for r in data["providers"]})  # delta only, no curated dump

    def test_verified_curated_not_shadowed_by_load(self):
        """A stale registry.json row must not downgrade a curated verified provider."""
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "registry.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"providers": [{"id": "venice", "name": "Venice", "verified": False,
                                                       "classification": R.FREE_RECURRING}]}))
            reg = R.Registry(path)
            self.assertTrue(reg.providers["venice"].verified)
            self.assertEqual(reg.providers["venice"].classification, R.PAID)

    def test_no_credential_values_in_records(self):
        """2.4: registry stores auth NAMES (env var refs), never values. public() must not leak."""
        reg = R.Registry()
        blob = json.dumps(reg.summary())
        self.assertNotIn("sk-or-", blob)
        for p in reg.providers.values():
            self.assertFalse(p.auth.startswith("env:=") or "=" in p.auth.split("env:")[-1].split(",")[0])
            d = p.public()
            self.assertIn(d["auth"].split(":")[0], ("none", "env", "key", "login"))


class TestUsageLedger(unittest.TestCase):
    def test_record_and_summary(self):
        with tempfile.TemporaryDirectory() as td:
            db = DB.SwarmDB(str(Path(td) / "swarm.db"))
            db.record_usage("opencode-pool", "opencode/big-pickle", "OK", 1200)
            db.record_usage("opencode-pool", "opencode/big-pickle", "RATE", 300)
            db.record_usage("openrouter", "openrouter/google/gemma-4-31b-it:free", "OK", 900)
            s = db.usage_summary(hours=1)
            self.assertEqual(s["opencode-pool"]["turns"], 2)
            self.assertEqual(s["opencode-pool"]["tokens"], 1500)
            self.assertEqual(s["opencode-pool"]["errors"], 1)   # RATE counts against health
            self.assertEqual(s["openrouter"]["models"]["openrouter/google/gemma-4-31b-it:free"]["turns"], 1)
            self.assertEqual(db.usage_summary(hours=0), {})     # empty window -> empty rollup


class TestModelFallbacks(unittest.TestCase):
    def test_opencode_fallback_uses_profile_list(self):
        """When a pool model rotates out, model_for walks the Goober's own fallback list."""
        with tempfile.TemporaryDirectory() as td:
            reg = R.Registry(Path(td) / "registry.json")   # temp path: tests never touch the real one
            mgr = A.AgentManager.__new__(A.AgentManager)   # no __init__: just the pieces under test
            mgr.registry = reg
            mgr.live_models = {"opencode/hy4-flash-free", "opencode/nemotron-3.5-lightning-free"}
            a = A.AgentState(config=next(c for c in A.ROSTER if c.name == "SPLAT"))
            m = mgr.model_for(a)   # deepseek-v4.1 not live -> first live fallback
            self.assertIn(m, mgr.live_models)
            self.assertNotEqual(m, "opencode/deepseek-v4.1-flash-free")

    def test_unknown_model_ids_registered_permissively(self):
        """A hand-edited ROSTER entry with an unknown provider/model must validate, not crash."""
        with tempfile.TemporaryDirectory() as td:
            reg = R.Registry(Path(td) / "registry.json")
            self.assertTrue(reg.add_model(R.ModelRecord(id="opencode/future-model-free", provider_id="opencode-pool")))
            self.assertFalse(reg.add_model(R.ModelRecord(id="opencode/future-model-free", provider_id="opencode-pool")))  # dedupe
            self.assertEqual(reg.provider_of_model("opencode/future-model-free").id, "opencode-pool")
            self.assertEqual(reg.provider_of_model("openrouter/x/y:free").id, "openrouter")   # prefix rule


class TestOpenRouterDiscovery(unittest.TestCase):
    def test_public_catalogue_adds_only_unverified_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            reg = R.Registry(Path(td) / "registry.json")
            payload = json.dumps({"data": [
                {"id": "vendor/model-new", "name": "New Model", "context_length": 65536,
                 "pricing": {"prompt": "0", "completion": "0.000001"},
                 "architecture": {"input_modalities": ["text", "image"]},
                 "supported_parameters": ["tools"]},
                {"id": "vendor/model-new-2", "name": "Another", "context_length": "unknown"},
            ]}).encode()
            result = reg.discover_openrouter(fetcher=lambda url: payload)
            self.assertEqual(len(result), 2)
            model = reg.models["openrouter/vendor/model-new"]
            self.assertEqual(model.classification, R.UNKNOWN)
            self.assertFalse(model.verified)
            self.assertEqual(model.context, 65536)
            self.assertFalse(model.tools)  # catalogue claims are hints, not capability verification
            self.assertEqual(model.extra["input_modalities_hint"], ["text", "image"])
            self.assertEqual(reg.models["openrouter/vendor/model-new-2"].context, 0)
            loaded = R.Registry(Path(td) / "registry.json")
            self.assertIn("openrouter/vendor/model-new", loaded.models)
            self.assertFalse(loaded.models["openrouter/vendor/model-new"].verified)

    def test_discovery_deduplicates_and_caps_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            reg = R.Registry(Path(td) / "registry.json")
            rows = [{"id": f"vendor/model-{i}"} for i in range(40)]
            payload = json.dumps({"data": rows}).encode()
            first = reg.discover_openrouter(fetcher=lambda url: payload, limit=500)
            second = reg.discover_openrouter(fetcher=lambda url: payload, limit=30)
            self.assertEqual(len(first), 30)
            # A capped scan imports the first 30; the next scan can discover the remaining 10.
            self.assertEqual(len(second), 10)
            third = reg.discover_openrouter(fetcher=lambda url: payload, limit=30)
            self.assertEqual(third, [])

    def test_invalid_catalogue_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            reg = R.Registry(Path(td) / "registry.json")
            with self.assertRaises(ValueError):
                reg.discover_openrouter(fetcher=lambda url: b'{"unexpected": []}')


if __name__ == "__main__":
    unittest.main()
