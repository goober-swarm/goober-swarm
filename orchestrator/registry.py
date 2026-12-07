"""Provider / Model / Runtime registries: the data layer behind the swarm (issue #7, sections 1-2, 4).

The five concepts stay separate:
  Runtime  - the executable that carries a turn (opencode, codex, agy, ...). Owns command plumbing.
  Provider - the service serving a model (OpenCode pool, OpenRouter, Groq, local Ollama, ...).
             Owns auth, quotas, pricing and terms. Referenced by ENV-VAR NAME only: no credential
             value ever lives here (secrets stay in ~/.config/goober/.env, as before).
  Model    - the model itself, with a canonical id, one or more providers, capabilities, and a
             honest cost classification (FREE_RECURRING / FREE_LIMITED / TRIAL_CREDITS / LOCAL /
             PAID / UNKNOWN).
  Goober   - a stable worker identity (name, role, talents, avatar) that POINTS at a preferred
             backend (runtime + provider + model) with fallbacks; changing its model never
             changes its identity.
  Run      - one execution of a Goober (still AgentState/turns in agents.py).

Curated entries (this file) are the version-controlled baseline (issue 7.1). Entries learned at
runtime (Goober Scout, later) persist to ~/.config/goober/registry.json and merge over the
curated ones without ever overriding a curated id. First-wave provider candidates from the issue
ship with verified=False and UNKNOWN classification on purpose: candidates, not promises (2.1/2.3).

Standard library only, like the rest of the orchestrator.
"""
import json, re, shutil, time, urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional

REGISTRY_FILE = Path.home() / ".config" / "goober" / "registry.json"

FREE_RECURRING = "FREE_RECURRING"   # free to use again and again (no account or a free account; pool rotates)
FREE_LIMITED = "FREE_LIMITED"       # free account/key with a quota (daily/monthly caps, credits that reset)
TRIAL_CREDITS = "TRIAL_CREDITS"     # one-off credits: NOT a free tier (2.3: never call a trial a free tier)
LOCAL = "LOCAL"                     # runs on this machine, no per-token charge
PAID = "PAID"                       # subscription or paid credits
UNKNOWN = "UNKNOWN"                 # not yet verified: never route a task to it as "free"
CLASSIFICATIONS = (FREE_RECURRING, FREE_LIMITED, TRIAL_CREDITS, LOCAL, PAID, UNKNOWN)


def _now() -> float:
    return round(time.time(), 1)


@dataclass
class ProviderRecord:
    """A service that serves models. `auth` is HOW to authenticate, never the credential itself:
    "none" | "env:OPENROUTER_API_KEY" | "login:<cli command>" | "key:<ENV var name>"."""
    id: str
    name: str
    protocol: str = "openai"          # openai | opencode-pool | openrouter | local-http | cli
    endpoint: str = ""                # base URL, when it is a hosted API
    auth: str = "none"
    classification: str = UNKNOWN
    verified: bool = False            # True only for providers the roster already exercises daily
    docs_url: str = ""
    notes: str = ""                   # quotas/terms notes with a source; never invented
    region_limits: str = ""
    card_required: bool = False
    retention: str = ""               # data retention / prompt-logging policy ("" = not checked)
    health: str = "unknown"           # unknown | up | degraded | down
    last_verified: float = 0.0
    extra: Dict = field(default_factory=dict)   # 2.4 fields not modelled above (rate limits, ...)

    def public(self) -> dict:
        """UI/DEX view. Only auth NAMES leave the registry, never values."""
        d = asdict(self)
        d["auth"] = self.auth.split(":")[0] + (":" + self.auth.split(":", 1)[1] if ":" in self.auth else "")
        d.pop("extra", None)
        return d


@dataclass
class ModelRecord:
    """One model. `id` is canonical (as the runtime names it, e.g. 'opencode/deepseek-v4.1-flash-free')."""
    id: str
    provider_id: str
    classification: str = UNKNOWN
    verified: bool = False
    context: int = 0                  # 0 = unknown: do not guess (2.3)
    tools: bool = False               # tool/function calling verified?
    streaming: bool = False
    vision: bool = False
    structured: bool = False
    logs_prompts: bool = False        # provider keeps prompts (the roster's 🔍)
    note: str = ""
    last_verified: float = 0.0
    extra: Dict = field(default_factory=dict)


@dataclass
class RuntimeRecord:
    """An executable that can carry turns. Capability flags are what the scheduler may rely on."""
    id: str                            # matches AgentConfig.cmd[0] for CLIs (opencode, codex, agy, ...)
    name: str
    headless: bool = True              # non-interactive prompt support
    session: bool = False              # resumable conversation (session_cmd or oc_session)
    model_selectable: bool = False     # -m {model} style model choice
    image_attach: bool = False
    parallel: bool = True              # several Goober profiles on one executable are fine
    install: str = ""                  # how it lands in the VM (provision.sh / npm i ...)
    auth: str = "login"                # login | env:<VAR> | none
    verified: bool = False
    note: str = ""


def _p(id, name, **kw) -> ProviderRecord: return ProviderRecord(id=id, name=name, **kw)
def _m(id, provider, **kw) -> ModelRecord: return ModelRecord(id=id, provider_id=provider, **kw)
def _r(id, name, **kw) -> RuntimeRecord: return RuntimeRecord(id=id, name=name, **kw)

# ---------------------------------------------------------------- curated providers (issue 2.1)
# verified=True: the current roster runs on it every day. verified=False: a first-wave CANDIDATE from
# the issue - classification stays UNKNOWN until someone checks the provider's own docs (2.1/2.3).
CURATED_PROVIDERS: List[ProviderRecord] = [
    # --- what the current ROSTER runs on (honest classifications from the roster's own tier notes) ---
    _p("opencode-pool", "OpenCode Console free pool", protocol="opencode-pool", auth="none",
       classification=FREE_RECURRING, verified=True,
       notes="No account or key. The pool rotates: models come and go (agents.OC_FALLBACK covers rotation)."),
    _p("openrouter", "OpenRouter", protocol="openrouter", auth="env:OPENROUTER_API_KEY",
       classification=FREE_LIMITED, verified=True,
       notes=":free models are free with a free key (daily request cap). Other models bill the key."),
    _p("google-antigravity", "Google Antigravity CLI", protocol="cli", auth="login:agy",
       classification=FREE_LIMITED, verified=True, notes="Google account, Antigravity's free quota."),
    _p("openai-codex", "OpenAI Codex CLI", protocol="cli", auth="login:codex",
       classification=FREE_LIMITED, verified=True, notes="ChatGPT Free includes Codex (low limits); Plus/Pro for more."),
    _p("github-copilot", "GitHub Copilot CLI", protocol="cli", auth="login:copilot",
       classification=FREE_LIMITED, verified=True, notes="Copilot Free (monthly limits); paid plans for more."),
    _p("kilo", "Kilo CLI", protocol="cli", auth="login:kilo", classification=FREE_RECURRING, verified=True,
       notes="Kilo's free models need no login; a Kilo account adds its paid models."),
    _p("mistral", "Mistral", protocol="openai", auth="env:MISTRAL_API_KEY",
       classification=FREE_LIMITED, verified=True, notes="Free 'Experiment' plan key (console.mistral.ai)."),
    _p("xai", "xAI Grok", protocol="cli", auth="env:XAI_API_KEY", classification=FREE_LIMITED, verified=True,
       notes="Grok Free (small, unpublished cap); SuperGrok or XAI_API_KEY for more."),
    _p("atlassian-rovo", "Atlassian Rovo Dev", protocol="cli", auth="key:ROVO_DEV_TOKEN",
       classification=FREE_LIMITED, verified=True, notes="Rovo Dev credits on your Atlassian site."),
    _p("kiro", "Kiro CLI (ex Amazon Q)", protocol="cli", auth="login:kiro-cli", classification=FREE_LIMITED,
       verified=True, notes="Kiro Free: 50 credits a month (AWS Builder ID)."),
    _p("anthropic", "Anthropic (Claude Code)", protocol="cli", auth="env:ANTHROPIC_API_KEY",
       classification=PAID, verified=True, notes="Claude Pro/Max subscription or API credits; not on Claude Free."),
    _p("sourcegraph-amp", "Amp (Sourcegraph)", protocol="cli", auth="env:AMP_API_KEY", classification=PAID,
       verified=True, notes="Amp credits or your own plan/API key; no free tier."),
    _p("venice", "Venice AI", protocol="cli", auth="env:VENICE_API_KEY", classification=PAID, verified=True,
       notes="Pay per token (DIEM or USDC); private models, no data retention on Venice's GPUs.",
       retention="no retention on private models"),
    _p("groq", "Groq", protocol="openai", auth="env:GROQ_API_KEY", classification=FREE_LIMITED, verified=True,
       notes="Free developer tier; strict per-minute token cap (why the slim agent exists)."),
    # --- first-wave candidates from the issue (2.1): candidates only, verify against provider docs ---
    _p("google-ai-studio", "Google AI Studio (Gemini API)", endpoint="https://generativelanguage.googleapis.com",
       docs_url="https://ai.google.dev/docs", notes="CANDIDATE: free quota details must be verified. Never route as free."),
    _p("cloudflare-workers-ai", "Cloudflare Workers AI", endpoint="https://api.cloudflare.com",
       docs_url="https://developers.cloudflare.com/workers-ai/", notes="CANDIDATE: verify free allocation/day."),
    _p("nvidia-nim", "NVIDIA NIM", endpoint="https://integrate.api.nvidia.com", docs_url="https://docs.nvidia.com/nim/",
       notes="CANDIDATE: verify free credits (build.nvidia.com)."),
    _p("sambanova", "SambaNova Cloud", endpoint="https://api.sambanova.ai", docs_url="https://docs.sambanova.ai/cloud/",
       notes="CANDIDATE: verify free tier."),
    _p("cohere", "Cohere", endpoint="https://api.cohere.com", docs_url="https://docs.cohere.com/",
       notes="CANDIDATE: verify trial-key limits (trials are NOT a free tier)."),
    _p("zai", "Z.AI (GLM)", endpoint="https://api.z.ai", docs_url="https://docs.z.ai/",
       notes="CANDIDATE: GLM coding models; verify free tier."),
    _p("cerebras", "Cerebras Inference", endpoint="https://api.cerebras.ai", docs_url="https://inference-docs.cerebras.ai/",
       notes="CANDIDATE: verify free tier."),
    _p("fireworks", "Fireworks AI", endpoint="https://api.fireworks.ai", docs_url="https://docs.fireworks.ai/",
       notes="CANDIDATE: verify trial credits."),
    _p("together", "Together AI", endpoint="https://api.together.xyz", docs_url="https://docs.together.ai/",
       notes="CANDIDATE: verify trial credits."),
    _p("deepinfra", "DeepInfra", endpoint="https://api.deepinfra.com", docs_url="https://deepinfra.com/docs",
       notes="CANDIDATE: pay per token; verify any free allowance."),
    _p("deepseek", "DeepSeek API", endpoint="https://api.deepseek.com", docs_url="https://api-docs.deepseek.com/",
       notes="CANDIDATE: pay per token; verify any free allowance."),
    _p("siliconflow", "SiliconFlow", endpoint="https://api.siliconflow.cn", docs_url="https://docs.siliconflow.cn/",
       notes="CANDIDATE: verify free models/tier."),
    _p("hyperbolic", "Hyperbolic", endpoint="https://api.hyperbolic.xyz", docs_url="https://docs.hyperbolic.xyz/",
       notes="CANDIDATE: verify free credits."),
    _p("ovh-ai-endpoints", "OVHcloud AI Endpoints", endpoint="https://oai.endpoints.kepler.ovh.net",
       docs_url="https://help.ovhcloud.com/csm/en-ai-endpoints-overview", notes="CANDIDATE: verify free quota."),
    _p("hf-inference", "Hugging Face Inference Providers", endpoint="https://router.huggingface.co",
       docs_url="https://huggingface.co/docs/inference-providers", notes="CANDIDATE: free monthly credits; verify."),
    _p("ollama", "Ollama (local)", protocol="local-http", endpoint="http://127.0.0.1:11434",
       docs_url="https://github.com/ollama/ollama", classification=LOCAL, verified=False,
       notes="LOCAL: only advertised when the binary exists and models are pulled (see probe_local())."),
    _p("llamacpp", "llama.cpp server (local)", protocol="local-http", endpoint="http://127.0.0.1:8080",
       docs_url="https://github.com/ggml-org/llama.cpp", classification=LOCAL, verified=False,
       notes="LOCAL: OpenAI-compatible server; verify hardware before advertising models."),
]

# ---------------------------------------------------------------- curated models (the roster's real ones)
# Classification follows the PROVIDER (2.3); caps are filled only where the roster's own use proved them.
CURATED_MODELS: List[ModelRecord] = [
    _m("opencode/deepseek-v4.1-flash-free", "opencode-pool", classification=FREE_RECURRING, verified=True, note="Deep reasoning & security audit"),
    _m("opencode/nemotron-3.5-lightning-free", "opencode-pool", classification=FREE_RECURRING, verified=True, note="Fast boilerplate & API endpoints"),
    _m("opencode/mimo-v2.6-flash-free", "opencode-pool", classification=FREE_RECURRING, verified=True, note="Adversarial edge-case testing"),
    _m("opencode/hy4-flash-free", "opencode-pool", classification=FREE_RECURRING, verified=True, note="Repo exploration & file mapping"),
    _m("opencode/nemotron-3.5-super-vl-free", "opencode-pool", classification=FREE_RECURRING, verified=True, vision=True, note="Docs, specs & screenshots"),
    _m("opencode/big-pickle", "opencode-pool", classification=FREE_RECURRING, verified=True, logs_prompts=True, note="Refactoring & bug investigation"),
    _m("opencode/flint-40b-free", "opencode-pool", classification=FREE_RECURRING, verified=True, logs_prompts=True, note="SWE-style multi-file fixes"),
    _m("opencode/iceman-free", "opencode-pool", classification=FREE_RECURRING, verified=True, logs_prompts=True, note="Second opinions & reviews"),
    _m("opencode/seaglass-alpha-free", "opencode-pool", classification=FREE_RECURRING, verified=True, logs_prompts=True, note="Experimental ideas"),
    _m("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", "openrouter", classification=FREE_LIMITED, verified=True, note="Heavy reasoning & architecture"),
    _m("openrouter/google/gemma-4-31b-it:free", "openrouter", classification=FREE_LIMITED, verified=True, note="Clear explanations & docs"),
    _m("openrouter/baidu/ernie-5.5-flash-preview:free", "openrouter", classification=FREE_LIMITED, verified=True, note="Fast drafts & translations"),
    _m("kilo/kilo-auto/free", "kilo", classification=FREE_RECURRING, verified=True, note="Kilo's free auto model"),
    _m("deepseek-v4-1-flash-1017", "venice", classification=PAID, verified=True, logs_prompts=False, note="Venice private model (no retention)"),
    _m("groq/*", "groq", classification=FREE_LIMITED, verified=False, note="Model ids come from discovery; slim agent required (token cap)"),
]

# ---------------------------------------------------------------- curated runtimes (issue 3)
# id == AgentConfig.cmd[0]; capability flags describe what the scheduler may rely on today.
CURATED_RUNTIMES: List[RuntimeRecord] = [
    _r("opencode", "OpenCode", headless=True, session=True, model_selectable=True, image_attach=True,
       auth="login", verified=True, note="One executable, many Goober profiles and models; dynamic free pool."),
    _r("agy", "Antigravity CLI", headless=True, session=True, model_selectable=False, verified=True,
       note="stream-json sessions; Google login."),
    _r("codex", "Codex CLI", headless=True, model_selectable=False, image_attach=True, verified=True),
    _r("copilot", "GitHub Copilot CLI", headless=True, image_attach=True, verified=True),
    _r("kilo", "Kilo CLI", headless=True, model_selectable=True, image_attach=True, verified=True),
    _r("vibe", "Mistral Vibe", headless=True, verified=True, note="--disabled-tools * : the swarm's @ tags are the tools."),
    _r("grok", "Grok Build (xAI)", headless=True, verified=True),
    _r("acli", "Atlassian Rovo Dev (acli)", headless=True, verified=True),
    _r("kiro-cli", "Kiro CLI", headless=True, verified=True),
    _r("claude", "Claude Code (paid)", headless=True, session=True, auth="env:ANTHROPIC_API_KEY", verified=True),
    _r("amp", "Amp (paid)", headless=True, auth="env:AMP_API_KEY", verified=True),
    _r("venice", "Venice CLI (paid)", headless=True, model_selectable=True, auth="env:VENICE_API_KEY", verified=True,
       note="Chat CLI without file tools: works through the swarm's @ tags."),
    # --- candidates from the issue (3): to evaluate, not promises ---
    _r("gemini", "Gemini CLI", verified=False, note="CANDIDATE: evaluate headless use, auth, model selection."),
    _r("goose", "Goose (block)", verified=False, note="CANDIDATE."),
    _r("openhands", "OpenHands", verified=False, note="CANDIDATE: heavy; evaluate isolation needs."),
    _r("aider", "Aider", verified=False, note="CANDIDATE: git-native; check parallel instances."),
    _r("cline", "Cline", verified=False, note="CANDIDATE: IDE-shaped; headless story unclear."),
    _r("qwen", "Qwen Code", verified=False, note="CANDIDATE."),
    _r("continue", "Continue", verified=False, note="CANDIDATE: IDE-shaped."),
    _r("pi", "Pi (badlogic)", verified=False, note="CANDIDATE."),
    _r("crush", "Crush (charmbracelet)", verified=False, note="CANDIDATE."),
    _r("swe-agent", "SWE-agent", verified=False, note="CANDIDATE: research harness; heavy."),
    _r("janus", "Janus", verified=False, note="CANDIDATE."),
    _r("tgpt", "tgpt", verified=False, note="CANDIDATE: keyless provider access; reliability unknown."),
]

# ---------------------------------------------------------------- specialist roles (issue 4)
# Stable ROLES the roster grows around. `concept` is the issue's avatar idea (original artwork only).
ROLE_CATALOG: List[dict] = [
    {"role": "pixel",   "name": "Pixel",   "speciality": "UI, CSS, frontend and visual polish",      "avatar": "Mint pixel frog with square glasses"},
    {"role": "patch",   "name": "Patch",   "speciality": "Bug fixing, regressions and minimal diffs", "avatar": "Orange mechanic gecko with a wrench"},
    {"role": "sage",    "name": "Sage",    "speciality": "Architecture, decomposition and design decisions", "avatar": "Violet owl holding a blueprint"},
    {"role": "scout",   "name": "Scout",   "speciality": "Repository exploration, documentation and API research", "avatar": "Teal raccoon with binoculars"},
    {"role": "quill",   "name": "Quill",   "speciality": "Testing, edge cases and reproduction steps", "avatar": "Blue hedgehog with a pencil"},
    {"role": "sentinel", "name": "Sentinel", "speciality": "Security, dependencies and configuration reviews", "avatar": "Red panda with a shield helmet"},
    {"role": "forge",   "name": "Forge",   "speciality": "Refactoring, migrations, builds and performance", "avatar": "Copper badger with a hammer"},
    {"role": "atlas",   "name": "Atlas",   "speciality": "Large-context reasoning and cross-file synthesis", "avatar": "Navy elephant carrying books"},
    {"role": "spark",   "name": "Spark",   "speciality": "Rapid prototypes and small tasks",         "avatar": "Yellow firefly with a glowing tail"},
    {"role": "oracle",  "name": "Oracle",  "speciality": "Independent critique and second opinions", "avatar": "White moth with a star-map cloak"},
    {"role": "scribe",  "name": "Scribe",  "speciality": "Documentation, changelogs and release notes", "avatar": "Lavender axolotl with a notebook"},
    {"role": "relay",   "name": "Relay",   "speciality": "Integrations, APIs and provider adapters",  "avatar": "Cyan otter with linked rings"},
]
ROLES = [r["role"] for r in ROLE_CATALOG]


class Registry:
    """Curated + discovered provider/model/runtime records, with JSON persistence for discovered ones.

    Merge rule: a curated id always wins (the code is the reviewed baseline); discovered entries only
    add NEW ids. Nothing here ever stores a credential value - providers reference env-var NAMES."""

    def __init__(self, path: Path = REGISTRY_FILE):
        self.path = path
        self.providers: Dict[str, ProviderRecord] = {p.id: p for p in CURATED_PROVIDERS}
        self.models: Dict[str, ModelRecord] = {m.id: m for m in CURATED_MODELS}
        self.runtimes: Dict[str, RuntimeRecord] = {r.id: r for r in CURATED_RUNTIMES}
        self.load()

    # ---------- persistence ----------
    def load(self):
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        for kind, cls, store in (("providers", ProviderRecord, self.providers),
                                 ("models", ModelRecord, self.models),
                                 ("runtimes", RuntimeRecord, self.runtimes)):
            for row in data.get(kind, []):
                try:
                    rec = cls(**{k: v for k, v in row.items() if k in cls.__dataclass_fields__})
                except TypeError:
                    continue
                if rec.id not in store or not getattr(store[rec.id], "verified", False):
                    store.setdefault(rec.id, rec)

    def save(self):
        """Persist ONLY non-curated (discovered/edited) records, so the file stays a small delta."""
        data = {}
        for kind, store in (("providers", self.providers), ("models", self.models), ("runtimes", self.runtimes)):
            curated_ids = {p.id for p in CURATED_PROVIDERS} if kind == "providers" else (
                {m.id for m in CURATED_MODELS} if kind == "models" else {r.id for r in CURATED_RUNTIMES})
            rows = [asdict(rec) for rid, rec in store.items() if rid not in curated_ids]
            if rows:
                data[kind] = rows
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=1) + "\n")
        except OSError:
            pass

    # ---------- mutations ----------
    def add_provider(self, rec: ProviderRecord, overwrite: bool = False) -> bool:
        if rec.id in self.providers and not overwrite: return False
        if rec.id in self.providers and self.providers[rec.id].verified and not overwrite: return False
        self.providers[rec.id] = rec
        self.save()
        return True

    def add_model(self, rec: ModelRecord, overwrite: bool = False) -> bool:
        if rec.id in self.models and not overwrite: return False
        self.models[rec.id] = rec
        self.save()
        return True

    def add_runtime(self, rec: RuntimeRecord, overwrite: bool = False) -> bool:
        if rec.id in self.runtimes and not overwrite: return False
        self.runtimes[rec.id] = rec
        self.save()
        return True

    def mark_health(self, provider_id: str, health: str):
        if p := self.providers.get(provider_id):
            p.health, p.last_verified = health, _now()

    # ---------- lookups ----------
    def provider_of_model(self, model_id: str) -> Optional[ProviderRecord]:
        m = self.models.get(model_id)
        if m: return self.providers.get(m.provider_id)
        if model_id.startswith("openrouter/"): return self.providers.get("openrouter")
        if model_id.startswith("opencode/"): return self.providers.get("opencode-pool")
        return None

    def models_by_provider(self, provider_id: str) -> List[ModelRecord]:
        return [m for m in self.models.values() if m.provider_id == provider_id]

    def by_classification(self, *classes) -> List[ProviderRecord]:
        return [p for p in self.providers.values() if p.classification in classes]

    def routable_classifications(self) -> List[str]:
        """Classifications the swarm may treat as usable now (never UNKNOWN as free)."""
        return [FREE_RECURRING, FREE_LIMITED, LOCAL]

    # ---------- safe, manual discovery (issue 7.4) ----------
    def discover_openrouter(self, fetcher=None, limit: int = 30) -> List[dict]:
        """Import unknown candidates from OpenRouter's public catalogue; never verify or activate them.

        This deliberately does not send credentials or prompts. Public catalogue metadata is only
        a lead: every imported model remains UNKNOWN/unverified until official terms, pricing and
        capabilities are independently checked.
        """
        limit = max(1, min(int(limit), 30))
        url = "https://openrouter.ai/api/v1/models"
        if fetcher is None:
            req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                       "User-Agent": "GooberSwarm-discovery/1.0"})
            with urllib.request.urlopen(req, timeout=8) as response:
                payload = response.read(4 * 1024 * 1024 + 1)
        else:
            payload = fetcher(url)
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        if not isinstance(payload, bytes) or len(payload) > 4 * 1024 * 1024:
            raise ValueError("OpenRouter catalogue response is invalid or exceeds 4 MiB")
        try:
            rows = json.loads(payload).get("data")
        except (ValueError, AttributeError, TypeError):
            raise ValueError("OpenRouter catalogue returned invalid JSON") from None
        if not isinstance(rows, list):
            raise ValueError("OpenRouter catalogue is missing its data list")

        discovered = []
        for row in rows:
            if len(discovered) >= limit:
                break
            if not isinstance(row, dict):
                continue
            upstream_id = row.get("id")
            if not isinstance(upstream_id, str) or not upstream_id or len(upstream_id) > 240:
                continue
            if any(ord(ch) < 32 for ch in upstream_id):
                continue
            model_id = "openrouter/" + upstream_id
            if model_id in self.models:
                continue
            context = row.get("context_length")
            if not isinstance(context, int) or isinstance(context, bool) or not 1 <= context <= 10_000_000:
                context = 0
            name = row.get("name")
            if not isinstance(name, str):
                name = ""
            name = name[:200]
            pricing = row.get("pricing")
            if not isinstance(pricing, dict):
                pricing = {}
            safe_pricing = {}
            for key in ("prompt", "completion", "request", "image"):
                value = pricing.get(key)
                if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                    safe_pricing[key] = str(value)[:80]
            architecture = row.get("architecture")
            modalities = architecture.get("input_modalities", []) if isinstance(architecture, dict) else []
            safe_modalities = [x[:40] for x in modalities[:12] if isinstance(x, str)] if isinstance(modalities, list) else []
            record = ModelRecord(
                id=model_id, provider_id="openrouter", classification=UNKNOWN, verified=False,
                context=context,
                note="Discovered from public catalogue; pricing, terms, access and capabilities are unverified.",
                extra={"discovery_source": "openrouter-public-models", "upstream_id": upstream_id,
                       "display_name": name, "pricing_hint": safe_pricing,
                       "input_modalities_hint": safe_modalities, "discovered_at": _now()})
            self.models[model_id] = record
            discovered.append({"id": model_id, "name": name, "context": context,
                               "classification": UNKNOWN, "verified": False,
                               "pricing_hint": safe_pricing, "input_modalities_hint": safe_modalities})
        if discovered:
            self.save()
        return discovered

    # ---------- local providers (issue 2.1: local inference is first-class) ----------
    def probe_local(self) -> List[str]:
        """Detect local runtimes that exist on this machine. Only DETECTS: never advertises models
        that are not actually pulled/loaded (that check belongs to a future capability probe)."""
        found = []
        if shutil.which("ollama"):
            found.append("ollama")
            if p := self.providers.get("ollama"):
                p.classification, p.verified = LOCAL, True
        if shutil.which("llama-server") or shutil.which("llama.cpp"):
            found.append("llamacpp")
            if p := self.providers.get("llamacpp"):
                p.classification, p.verified = LOCAL, True
        return found

    # ---------- audit / dex ----------
    def summary(self) -> dict:
        provs = {pid: {"name": p.name, "classification": p.classification, "verified": p.verified,
                       "health": p.health, "auth": p.auth.split(":")[0], "models": len(self.models_by_provider(pid))}
                 for pid, p in self.providers.items()}
        discovered = [{"id": m.id, "provider_id": m.provider_id, "name": m.extra.get("display_name", ""),
                       "classification": m.classification, "verified": m.verified,
                       "discovered_at": m.extra.get("discovered_at", 0)}
                      for m in self.models.values() if m.extra.get("discovery_source")]
        return {"providers": provs,
                "models": len(self.models), "runtimes": len(self.runtimes),
                "discovered_models": discovered[-30:], "roles": ROLE_CATALOG}


def role_of(name: str) -> dict:
    """Look up a specialist role by role id."""
    return next((r for r in ROLE_CATALOG if r["role"] == name), {})
