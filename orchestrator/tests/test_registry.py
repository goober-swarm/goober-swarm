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
        gs = self.reg.providers["google-ai-studio"]          # #42: verified free tier, honest limits/data-use
        self.assertEqual((gs.classification, gs.verified, gs.auth),
                         (R.FREE_LIMITED, True, "env:GEMINI_API_KEY"))
        self.assertIn("https://ai.google.dev/gemini-api/docs/pricing", gs.notes)
        self.assertIn("https://ai.google.dev/gemini-api/docs/rate-limits", gs.notes)
        self.assertIn("improve", gs.notes.lower())           # free-tier data may be used to improve products
        self.assertNotRegex(gs.notes, r"\b\d+\s+RPM\b")      # per-project limits not fixed in docs; no invented quotas
        self.assertIn("CANDIDATE", self.reg.providers["sambanova"].notes)
        cf = self.reg.providers["cloudflare-workers-ai"]     # #40: verified from Cloudflare's own pricing page
        self.assertEqual((cf.classification, cf.verified), (R.FREE_LIMITED, True))
        self.assertIn("10,000 Neurons/day", cf.notes)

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

    def test_no_local_models(self):
        """#17: hosted APIs only. Nothing is LOCAL, nothing probes for local runtimes, LOCAL is never routable."""
        self.assertFalse(hasattr(self.reg, "probe_local"))
        self.assertEqual(self.reg.by_classification(R.LOCAL), [])
        self.assertNotIn(R.LOCAL, self.reg.routable_classifications())
        self.assertFalse({"ollama", "llamacpp"} & set(self.reg.providers))
        self.assertFalse([p for p in self.reg.providers.values() if p.protocol == "local-http"])

    def test_discontinued_runtimes_and_trials_are_marked(self):
        """#18: Gemini CLI and Qwen Code say why they aren't usable; Cerebras is not called free."""
        self.assertIn("NOT USABLE", self.reg.runtimes["gemini"].note)
        self.assertIn("2026-06-18", self.reg.runtimes["gemini"].note)
        self.assertIn("NOT USABLE", self.reg.runtimes["qwen"].note)
        self.assertIn("2026-04-15", self.reg.runtimes["qwen"].note)
        c = self.reg.providers["cerebras"]
        self.assertIn("TRIAL_CREDITS", c.notes)
        self.assertNotIn("free tier.", c.notes.replace("not a free tier", ""))
        self.assertFalse(c.verified)
        self.assertNotIn(c.classification, self.reg.routable_classifications())

    def test_ovh_endpoint_matches_ovh_docs(self):
        """#16: the host OVH's own code samples use; still an unverified candidate."""
        p = self.reg.providers["ovh-ai-endpoints"]
        self.assertEqual(p.endpoint, "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1")
        self.assertTrue(p.docs_url.startswith("https://docs.ovhcloud.com/"))
        self.assertEqual((p.verified, p.classification), (False, R.UNKNOWN))

    def test_mistral_is_paid_not_free(self):
        """#46: Mistral's docs settle the dispute — no free API tier; Free mode covers Vibe usage only."""
        p = self.reg.providers["mistral"]
        self.assertEqual((p.classification, p.verified), (R.PAID, True))
        self.assertNotIn(p.classification, self.reg.routable_classifications())
        self.assertNotIn("DISPUTED", p.notes)
        self.assertNotIn("Experiment", p.notes)
        for text in ("https://docs.mistral.ai/admin/billing-usage/subscriptions", "includes only Vibe usage",
                     "pay-as-you-go", "https://mistral.ai/pricing", "https://docs.mistral.ai/inference/pricing"):
            self.assertIn(text, p.notes, p.notes)
        m = self.reg.models["codestral-latest"]
        self.assertEqual((m.classification, m.verified), (R.UNKNOWN, False))
        self.assertIn("NOT A FREE MODEL", m.note)
        self.assertNotIn(m.classification, self.reg.routable_classifications())

    def test_blorp_is_paid_not_free_experiment(self):
        """#46: BLORP no longer claims Mistral's free 'Experiment' plan — there is none for the API."""
        names = {c.name: c for c in A.ROSTER}
        c = names["BLORP"]
        self.assertEqual(c.provider_id, "mistral")
        self.assertEqual(c.tier, "paid")
        self.assertTrue(c.logs_prompts)
        for text in ("paid", "pay-as-you-go", "Vibe", "https://docs.mistral.ai/admin/billing-usage/subscriptions"):
            self.assertIn(text, c.tier_note, c.tier_note)
        self.assertNotIn("Experiment", c.tier_note)
        self.assertNotIn("Experiment", c.auth_hint)
        self.assertFalse([c for c in A.ROSTER if c.provider_id == "mistral"
                          and c.tier in ("free", "free tier")])

    def test_nvidia_nim_is_not_a_free_tier(self):
        """#44: NIM hosted endpoints are a trial (not production/free tier); prompts may improve NVIDIA models."""
        p = self.reg.providers["nvidia-nim"]
        self.assertEqual((p.verified, p.classification), (False, R.UNKNOWN))
        self.assertIn("NOT a free tier", p.notes)
        self.assertIn("no Goober", p.notes)
        self.assertIn("NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf", p.notes)
        for section in ("§1.2", "§1.4", "§2.6(a)", "§3.3(iv)"):
            self.assertIn(section, p.notes)
        self.assertIn("not production", p.notes)
        self.assertIn("confidential", p.notes)
        self.assertIn("improve NVIDIA products and services, including AI models", p.notes)
        self.assertIn("improve NVIDIA products and services, including AI models", p.retention)
        self.assertIn("help-center-faq.yaml", p.notes)
        self.assertIn("40 RPM", p.notes)
        self.assertIn("no daily cap stated", p.notes)
        self.assertIn("Deprecated", p.notes)
        self.assertIn("deprecated 06/11/2026", p.notes)
        self.assertIn("404", p.notes)
        self.assertIn("nemotron-3-ultra-550b-a55b", p.notes)
        self.assertIn("minimax-m3.1-flash", p.notes)
        self.assertIn("kimi-k3_1-pro", p.notes)

    def test_no_nvidia_nim_model_routes_as_free(self):
        """#44: the trial's models stay UNKNOWN/unverified, so the scheduler never sends a Goober to them."""
        nim = [m for m in self.reg.models.values() if m.provider_id == "nvidia-nim"]
        self.assertTrue(nim)
        for m in nim:
            self.assertEqual((m.classification, m.verified), (R.UNKNOWN, False), m.id)
        self.assertNotIn(R.UNKNOWN, self.reg.routable_classifications())

    def test_no_roster_goober_uses_nvidia_nim_as_free(self):
        """#44: no roster Goober may claim the nvidia-nim trial as its free tier."""
        self.assertFalse([c for c in A.ROSTER if c.provider_id == "nvidia-nim"
                          and c.tier in ("free", "free tier")])

    def test_evaluated_runtimes_have_verdicts_and_stay_candidates(self):
        """#28-#30: each evaluated runtime carries its verdict; none is verified or in the roster."""
        for rid, issue in (("goose", "#28"), ("crush", "#29"), ("aider", "#30")):
            r = self.reg.runtimes[rid]
            self.assertIn(f"EVALUATED ({issue}): MAYBE", r.note)
            self.assertFalse(r.verified)
            self.assertFalse([c for c in A.ROSTER if (c.runtime_id or c.cmd[0]) == rid], rid)

    def test_free_glm_flash_goobers(self):
        """#40: GLUG (Z.AI) and FLURB (Cloudflare) run only the free GLM-4.7-Flash, with their own keys."""
        names = {c.name: c for c in A.ROSTER}
        for name, model, provider, env, account in (
                ("GLUG", "zai/glm-4.7-flash", "zai", "ZHIPU_API_KEY", ""),
                ("FLURB", "cloudflare-workers-ai/@cf/zai-org/glm-4.7-flash", "cloudflare-workers-ai",
                 "CLOUDFLARE_API_KEY", "CLOUDFLARE_ACCOUNT_ID")):
            c = names[name]
            self.assertEqual((c.model, c.provider_id, c.requires_env, c.account_env, c.key_only, c.tier),
                             (model, provider, env, account, True, "free tier"), name)
            self.assertEqual((c.runtime_id, c.fallbacks), ("opencode", []), name)      # never the pool's fallbacks
            m = self.reg.models[model]
            self.assertEqual((m.classification, m.verified), (R.FREE_LIMITED, True), name)
            self.assertIn(m.classification, self.reg.routable_classifications())
        z = self.reg.providers["zai"]
        self.assertEqual((z.classification, z.verified, z.auth), (R.FREE_LIMITED, True, "env:ZHIPU_API_KEY"))
        self.assertIn("docs.z.ai", z.docs_url)
        # the refactored oc() keeps the old defaults for the pool and OpenRouter
        self.assertEqual((names["SPLAT"].provider_id, names["SPLAT"].tier, names["SPLAT"].requires_env,
                          names["SPLAT"].fallbacks), ("opencode-pool", "free", "", A.OC_FALLBACK))
        self.assertEqual((names["GLORP"].provider_id, names["GLORP"].requires_env, names["GLORP"].key_only),
                         ("openrouter", "OPENROUTER_API_KEY", True))

    def test_cloudflare_free_allowance_models(self):
        """#45: one shared 10,000-Neuron allowance; Neuron costs come from Cloudflare's pricing page."""
        cf = self.reg.providers["cloudflare-workers-ai"]
        self.assertIn("shared by every model", cf.notes)
        self.assertIn("10,000 Neurons/day", cf.notes)
        self.assertIn("data-usage", cf.retention)
        costs = {
            "cloudflare-workers-ai/@cf/zai-org/glm-4.7-flash": ("5,500", "36,400"),
            "cloudflare-workers-ai/@cf/deepseek-ai/deepseek-v4.1-flash-1017": ("27,273", "109,091"),
            "@cf/openai/gpt-oss-120b": ("31,818", "68,182"),
            "@cf/qwen/qwen3.8-27b": ("40,909", "290,909"),
            "@cf/deepseek-ai/deepseek-v4-flash-0731": ("40,000", "120,000"),
            "@cf/moonshotai/kimi-k2.7-code": ("86,364", "363,636"),
        }
        for mid, (inp, out) in costs.items():
            m = self.reg.models[mid]
            self.assertEqual((m.classification, m.verified), (R.FREE_LIMITED, True), mid)
            self.assertFalse(m.logs_prompts, mid)    # zero data retention, no training
            for text in (inp, out, "Neurons"):
                self.assertIn(text, m.note, mid)
        for mid in ("@cf/deepseek-ai/deepseek-v4-flash-0731", "@cf/moonshotai/kimi-k2.7-code"):
            self.assertIn("DEPRECATED", self.reg.models[mid].note)
        glm = self.reg.models["cloudflare-workers-ai/@cf/zai-org/glm-4.7-flash"]
        big = self.reg.models["cloudflare-workers-ai/@cf/deepseek-ai/deepseek-v4.1-flash-1017"]
        self.assertEqual((glm.context, big.context), (131_072, 1_048_576))
        self.assertIn("SHARED", glm.note)
        self.assertIn("SHARES", big.note)

    def test_monsoon_shares_flurbs_allowance(self):
        """#45: MONSOON runs DeepSeek V4.1 Flash on FLURB's key and the same 10,000 Neurons."""
        names = {c.name: c for c in A.ROSTER}
        c = names["MONSOON"]
        self.assertEqual((c.model, c.provider_id, c.requires_env, c.account_env, c.key_only, c.tier, c.role,
                          c.runtime_id, c.fallbacks, c.logs_prompts),
                         ("cloudflare-workers-ai/@cf/deepseek-ai/deepseek-v4.1-flash-1017",
                          "cloudflare-workers-ai", "CLOUDFLARE_API_KEY", "CLOUDFLARE_ACCOUNT_ID", True,
                          "free tier", "atlas", "opencode", [], False))
        for text in ("Shares", "10,000 Neurons", "27,273", "109,091"):
            self.assertIn(text, c.tier_note)
        self.assertEqual(names["FLURB"].requires_env, c.requires_env)
        self.assertIn("SHARED", names["FLURB"].tier_note)
        self.assertEqual(len([x for x in A.ROSTER if x.provider_id == "cloudflare-workers-ai"]), 2)

    def test_groq_goobers_free_plan(self):
        """#43: FROB/GROMP/QUORB run only Groq's free-plan models, slim, with their own key."""
        names = {c.name: c for c in A.ROSTER}
        for name, model, role in (
                ("FROB", "groq/openai/gpt-oss-20b", "spark"),
                ("GROMP", "groq/openai/gpt-oss-120b", "atlas"),
                ("QUORB", "groq/qwen/qwen3.8-27b", "forge")):
            c = names[name]
            self.assertEqual((c.model, c.provider_id, c.requires_env, c.key_only, c.tier, c.logs_prompts,
                              c.role, c.runtime_id, c.fallbacks),
                             (model, "groq", "GROQ_API_KEY", True, "free tier", True, role, "opencode", []), name)
            self.assertTrue(any(c.model.startswith(p) for p in A.SLIM_PREFIXES), name)  # never slim_args (writes config)
            for limit in ("10 RPM", "100 RPD", "8K TPM", "200K TPD", "8K tokens/minute", "slim"):
                self.assertIn(limit, c.tier_note, name)
            m = self.reg.models[model]
            self.assertEqual((m.classification, m.verified, m.context, m.tools, m.logs_prompts),
                             (R.FREE_LIMITED, True, 131072, True, True), name)
            self.assertIn(m.classification, self.reg.routable_classifications())
        g = self.reg.providers["groq"]
        self.assertEqual((g.classification, g.verified, g.auth), (R.FREE_LIMITED, True, "env:GROQ_API_KEY"))
        self.assertIn("console.groq.com/docs/rate-limits", g.docs_url)
        self.assertIn("your-data", g.retention)
        self.assertEqual(len([c for c in A.ROSTER if c.provider_id == "groq"]), 3)
        self.assertFalse([c for c in A.ROSTER if c.tier in ("free", "free tier")
                          and (c.model == "groq/llama-3.1-8b-instant" or "minimax" in (c.model or "").lower())])
        llama = self.reg.models["groq/llama-3.1-8b-instant"]
        self.assertEqual(llama.classification, R.PAID)
        self.assertIn("NOT FREE", llama.note)

    def test_google_ai_studio_free_goobers(self):
        """#42: LUMI/GLINT run only Google models the pricing page lists as free, with a Gemini key.

        Google publishes no fixed RPM/RPD for them (AI Studio shows per-project limits), so neither
        the roster notes nor the registry may invent quotas. Free-tier prompts may improve Google products."""
        names = {c.name: c for c in A.ROSTER}
        for name, model, role in (("LUMI", "google/gemma-4-31b-it", "forge"),
                                  ("GLINT", "google/gemini-2.5-flash-lite", "spark")):
            c = names[name]
            self.assertEqual((c.model, c.provider_id, c.requires_env, c.key_only, c.tier, c.logs_prompts,
                              c.role, c.runtime_id, c.fallbacks),
                             (model, "google-ai-studio", "GEMINI_API_KEY", True, "free tier", True, role,
                              "opencode", []), name)
            for url in ("https://ai.google.dev/gemini-api/docs/pricing",
                        "https://ai.google.dev/gemini-api/docs/rate-limits"):
                self.assertIn(url, c.tier_note, name)
            self.assertIn("improve Google products", c.tier_note, name)
            self.assertNotRegex(c.tier_note, r"\b\d[\d,]*\s*(RPM|RPD)\b", name)   # no invented quotas
            m = self.reg.models[model]
            self.assertEqual((m.provider_id, m.classification, m.verified, m.logs_prompts, m.tools, m.vision),
                             ("google-ai-studio", R.FREE_LIMITED, True, True, True, True), name)
            self.assertIn(m.classification, self.reg.routable_classifications())
        self.assertEqual(self.reg.models["google/gemma-4-31b-it"].context, 0)  # unpublished: not guessed
        self.assertEqual(len([c for c in A.ROSTER if c.provider_id == "google-ai-studio"]), 2)

    def test_gemini_key_is_aliased_for_opencode(self):
        mgr = A.AgentManager.__new__(A.AgentManager)
        lumi = A.AgentState(next(c for c in A.ROSTER if c.name == "LUMI"))
        mgr.read_env_file = lambda: {"GEMINI_API_KEY": "gemini-test"}
        env = mgr._opencode_env(lumi)
        self.assertEqual(env["GOOGLE_GENERATIVE_AI_API_KEY"], "gemini-test")

        mgr.read_env_file = lambda: {
            "GEMINI_API_KEY": "gemini-test",
            "GOOGLE_GENERATIVE_AI_API_KEY": "google-test",
        }
        env = mgr._opencode_env(lumi)
        self.assertEqual(env["GOOGLE_GENERATIVE_AI_API_KEY"], "google-test")

    def test_account_and_key_are_both_required_and_saved(self):
        """#40: FLURB's key panel takes ACCOUNT_ID:TOKEN; it is routable only with both values."""
        mgr = A.AgentManager.__new__(A.AgentManager)
        flurb = A.AgentState(next(c for c in A.ROSTER if c.name == "FLURB"))
        mgr.agents, saved, env = {"FLURB": flurb}, [], {}
        mgr.save_env_key = lambda k, v: saved.append((k, v)) or env.__setitem__(k, v)
        mgr.read_env_file = lambda: dict(env)
        self.assertFalse(mgr.has_required_env(flurb))
        acct, tok = "0123456789abcdef0123456789abcdef", "cf-token-abcdefghijklmnop"
        for bad in ("just-a-token-without-account", "nothex:" + tok, acct + ":short", acct + ":has space token"):
            with self.assertRaises(ValueError, msg=bad):
                mgr.save_agent_key("FLURB", bad)
        self.assertEqual(saved, [])
        self.assertEqual(mgr.save_agent_key("FLURB", acct.upper() + ":" + tok), "CLOUDFLARE_API_KEY")
        self.assertEqual(saved, [("CLOUDFLARE_ACCOUNT_ID", acct), ("CLOUDFLARE_API_KEY", tok)])
        self.assertEqual(flurb.to_dict()["account_env"], "CLOUDFLARE_ACCOUNT_ID")
        self.assertTrue(mgr.has_required_env(flurb))
        del env["CLOUDFLARE_ACCOUNT_ID"]
        self.assertFalse(mgr.has_required_env(flurb))
        self.assertEqual(mgr.save_agent_key("FLURB", ""), "CLOUDFLARE_API_KEY")       # empty = remove the key

    def test_wave1_candidates_are_unverified_leads(self):
        """#27: new C1 providers are unverified UNKNOWN candidates that name env vars, never credential values."""
        for pid in ("runcrate", "llm7", "kado", "synap", "anyapi", "agnes-ai", "pollinations", "routeway"):
            p = self.reg.providers[pid]
            self.assertEqual((p.verified, p.classification), (False, R.UNKNOWN), pid)
            self.assertIn("CANDIDATE: verify against the provider's own docs", p.notes)
            self.assertRegex(p.auth, r"^(none|env:[A-Z][A-Z0-9_]+)$", pid)
            self.assertTrue(p.endpoint == "" or p.endpoint.startswith("https://"), pid)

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
                {"id": "vendor/model-new", "name": "<b>New Model</b>\x00", "context_length": 65536,
                 "pricing": {"prompt": "0", "completion": "0.000001", "request": float("nan"),
                             "image": "0.01\n<bad>"},
                 "architecture": {"input_modalities": ["text", "image", "video\x00<bad>"]},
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
            self.assertEqual(model.extra["input_modalities_hint"], ["text", "image", "video"])
            self.assertNotIn("request", model.extra["pricing_hint"])
            self.assertEqual(model.extra["pricing_hint"]["image"], "0.01")
            self.assertEqual(model.extra["display_name"], "New Model")
            # Persisted registry remains strict JSON even when catalogue numbers are non-finite.
            json.loads((Path(td) / "registry.json").read_text())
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

    def test_manual_probe_is_bounded_and_never_promotes_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            reg = R.Registry(Path(td) / "registry.json")
            payload = json.dumps({"data": [{"id": "vendor/free-model:free", "name": "Free Model"}]}).encode()
            reg.discover_openrouter(fetcher=lambda url: payload)
            calls = []
            def fake_fetch(url, headers, body, timeout):
                calls.append((url, headers, json.loads(body), timeout))
                return json.dumps({"choices": [{"message": {"content": "GOOBER_PROBE_OK"}}]}).encode()
            result = reg.probe_openrouter_free_model("openrouter/vendor/free-model:free", "test-secret", fake_fetch)
            self.assertEqual(result["status"], "reachable")
            self.assertFalse(result["verified"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][3], 12)
            self.assertEqual(calls[0][2]["max_tokens"], 8)
            self.assertFalse(calls[0][2]["stream"])
            self.assertEqual(calls[0][1]["Authorization"], "Bearer test-secret")
            candidate = reg.models["openrouter/vendor/free-model:free"]
            self.assertFalse(candidate.verified)
            self.assertEqual(candidate.classification, R.UNKNOWN)
            self.assertNotIn("test-secret", (Path(td) / "registry.json").read_text())

    def test_probe_rejects_paid_or_non_discovery_models(self):
        with tempfile.TemporaryDirectory() as td:
            reg = R.Registry(Path(td) / "registry.json")
            payload = json.dumps({"data": [
                {"id": "vendor/paid-model", "name": "Paid"},
                {"id": "vendor/free-model:free", "name": "Free"},
            ]}).encode()
            reg.discover_openrouter(fetcher=lambda url: payload)
            with self.assertRaises(ValueError):
                reg.probe_openrouter_free_model("openrouter/vendor/paid-model", "key", lambda *args: b"{}")
            with self.assertRaises(ValueError):
                reg.probe_openrouter_free_model("opencode/curated-model", "key", lambda *args: b"{}")
            with self.assertRaises(ValueError):
                reg.probe_openrouter_free_model("openrouter/vendor/free-model:free", "", lambda *args: b"{}")

    def test_invalid_catalogue_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            reg = R.Registry(Path(td) / "registry.json")
            with self.assertRaises(ValueError):
                reg.discover_openrouter(fetcher=lambda url: b'{"unexpected": []}')


if __name__ == "__main__":
    unittest.main()
