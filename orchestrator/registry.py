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
import json, math, re, shutil, time, urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional

from discovery_sources import DiscoverySource, OpenRouterCatalogueSource

REGISTRY_FILE = Path.home() / ".config" / "goober" / "registry.json"

FREE_RECURRING = "FREE_RECURRING"   # free to use again and again (no account or a free account; pool rotates)
FREE_LIMITED = "FREE_LIMITED"       # free account/key with a quota (daily/monthly caps, credits that reset)
TRIAL_CREDITS = "TRIAL_CREDITS"     # one-off credits: NOT a free tier (2.3: never call a trial a free tier)
LOCAL = "LOCAL"                     # unused: kept only to parse old stored data. No local models (#14 C6, #17)
PAID = "PAID"                       # subscription or paid credits
UNKNOWN = "UNKNOWN"                 # not yet verified: never route a task to it as "free"
CLASSIFICATIONS = (FREE_RECURRING, FREE_LIMITED, TRIAL_CREDITS, LOCAL, PAID, UNKNOWN)


def _now() -> float:
    return round(time.time(), 1)


def _safe_catalogue_text(value, limit: int) -> str:
    """Keep untrusted catalogue strings short and free of markup/control characters."""
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^>]*>", "", value)
    return re.sub(r"[\x00-\x1f\x7f<>]", "", value).strip()[:limit]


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
       classification=PAID, verified=True, docs_url="https://docs.mistral.ai/inference/pricing",
       retention="Mistral may use input and output for training unless you opt out (Vibe free mode and Studio Free mode; "
                 "pay-as-you-go customers retain control): https://help.mistral.ai/en/articles/347617-do-you-use-my-user-data-to-train-your-artificial-intelligence-models. "
                 "Zero data retention is available on pay-as-you-go for supported stateless API calls, separate from training opt-out: "
                 "https://docs.mistral.ai/admin/monitor-comply/zero-data-retention",
       notes="PAID, not a free tier (#46, checked against Mistral's own docs 2026-12-18). Mistral's plans (https://docs.mistral.ai/admin/billing-usage/subscriptions): "
             "Free mode is the default for new accounts but \"includes only Vibe usage\" — API usage needs a Pro/Team plan with its included "
             "monthly API allowance, or pay-as-you-go prepaid credits; beyond it, requests fail unless pay-as-you-go is enabled "
             "(https://docs.mistral.ai/admin/billing-usage/billing). API models are priced per million tokens "
             "(https://docs.mistral.ai/inference/pricing). https://mistral.ai/pricing's Free plan is Vibe only (limited messages, web "
             "searches, coding sessions) — not free API access. The #41 claim of $10/month recurring developer credits (phone verification) "
             "for codestral-latest/devstral-small-latest is not in Mistral's docs: no recurring free API allowance exists. codestral-latest "
             "is not on Mistral's current pricing page and stays unverified — never route it as free."),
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
    _p("groq", "Groq", protocol="openai", endpoint="https://api.groq.com/openai/v1", auth="env:GROQ_API_KEY",
       classification=FREE_LIMITED, verified=True, docs_url="https://console.groq.com/docs/rate-limits",
       retention="Inference data not retained by default; may be temporarily logged up to 30 days for reliability/abuse monitoring; Zero Data Retention opt-out available (https://console.groq.com/docs/your-data)",
       notes="Free plan chat models gpt-oss-120b/20b + qwen3.8-27b = 10 RPM / 100 RPD / 8K TPM / 200K TPD each "
             "(https://console.groq.com/docs/rate-limits, checked 2026-12-17, #43 — superseding #41's 30 RPM/1,000 RPD claim); "
             "the 8K TPM cap is why Groq Goobers run the slim agent; llama-3.1-8b-instant and minimaxai/minimax-m2.7 are "
             "Enterprise/Contact Sales on https://console.groq.com/docs/models, NOT free; no payment card is mentioned for "
             "the free plan in Groq's docs."),
    # --- first-wave candidates from the issue (2.1): candidates only, verify against provider docs ---
    _p("google-ai-studio", "Google AI Studio (Gemini API)", endpoint="https://generativelanguage.googleapis.com",
       auth="env:GEMINI_API_KEY", classification=FREE_LIMITED, verified=True,
       docs_url="https://ai.google.dev/gemini-api/docs/pricing",
       retention="Free-tier content may be used to improve Google products (pricing/terms).",
       notes="Free tier on Gemini API (https://ai.google.dev/gemini-api/docs/pricing): free input/output for eligible models; "
             "per-model RPM/TPM/RPD are project-specific and shown in AI Studio, not published as fixed numbers in docs "
             "(https://ai.google.dev/gemini-api/docs/rate-limits). Free-tier content may be used to improve Google products "
             "(https://ai.google.dev/gemini-api/terms). Active project/free tier per https://ai.google.dev/gemini-api/docs/billing."),
    _p("cloudflare-workers-ai", "Cloudflare Workers AI", endpoint="https://api.cloudflare.com",
       auth="env:CLOUDFLARE_API_KEY", classification=FREE_LIMITED, verified=True,
       docs_url="https://developers.cloudflare.com/workers-ai/platform/pricing/",
       retention="Zero data retention for standard inference; no training on Customer Content "
                 "(https://developers.cloudflare.com/workers-ai/platform/data-usage/)",
       notes="Workers Free: 10,000 Neurons/day for the whole account, shared by every model, reset 00:00 UTC; over "
             "the cap requests fail, nothing billed (https://developers.cloudflare.com/workers-ai/platform/pricing/). "
             "Per-model Neuron prices are on that page. Standard inference has zero data retention and Cloudflare "
             "does not train on the content (https://developers.cloudflare.com/workers-ai/platform/data-usage/). "
             "Cloudflare's limits page says some models require Workers Paid, but the model pages checked on "
             "2026-12-18 (glm-4.7-flash, deepseek-v4.1-flash-1017, deepseek-v4-flash-0731, qwen3.8-27b, "
             "gpt-oss-120b, kimi-k2.6, kimi-k2.7-code, glm-5.2, glm-5.3-flash) carry no such notice; #40's note that "
             "glm-5.3-flash needs Workers Paid could not be re-confirmed (it is deprecated 11/20/2026). Also needs "
             "CLOUDFLARE_ACCOUNT_ID (checked 2026-12-18, #45)."),
    _p("nvidia-nim", "NVIDIA NIM", endpoint="https://integrate.api.nvidia.com", docs_url="https://docs.nvidia.com/nim/",
       retention="API Trial Terms §3.3(iv): User Content and Generated Content collected to improve NVIDIA products and services, including AI models",
       notes="CANDIDATE: NOT a free tier — no Goober (#44, checked 2026-12-17). NVIDIA's API Trial Terms "
             "(https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf) "
             "§1.2 allow access for 'limited trial purposes only and without use of the API Service or Generated Content in production'; "
             "§1.4: absent a paid Subscription, 'you may only use the API Service for internal testing and evaluation purposes, "
             "not production'. §2.6(a) forbids confidential, controlled, sensitive or personal data in prompts. "
             "§3.3(iv) says User Content and Generated Content are collected 'to improve NVIDIA products and services, including AI models' "
             "(§2.3's end-of-session no-store rule excepts §2.4 fine-tuning/§3.3 logging). Help Center FAQ "
             "(https://build.nvidia.com/api/runtime/content/help-center-faq.yaml): 'free to prototype with', up to 40 RPM for most models, "
             "personal limit in dashboard, no daily cap stated, no per-token billing. Model pages: qwen/qwen3-coder-480b-a35b-instruct "
             "is Deprecated (API deprecated 06/11/2026); deepseek-ai/deepseek-v4, deepseek-ai/deepseek-v4.1 and mistralai/devstral-24b "
             "are 404; nvidia/nemotron-3-ultra-550b-a55b (1M ctx), minimaxai/minimax-m3.1-flash and moonshotai/kimi-k3_1-pro "
             "(1M ctx, agentic coding) are live Free Endpoint prototypes. Verdict: the trial terms bar production use and use prompts "
             "to improve NVIDIA models, so no Goober."),
    _p("sambanova", "SambaNova Cloud", endpoint="https://api.sambanova.ai", docs_url="https://docs.sambanova.ai/cloud/",
       notes="CANDIDATE: verify free tier."),
    _p("cohere", "Cohere", endpoint="https://api.cohere.com", docs_url="https://docs.cohere.com/",
       notes="CANDIDATE: verify trial-key limits (trials are NOT a free tier)."),
    _p("zai", "Z.AI (GLM)", endpoint="https://api.z.ai/api/paas/v4", auth="env:ZHIPU_API_KEY",
       classification=FREE_LIMITED, verified=True, docs_url="https://docs.z.ai/guides/overview/pricing",
       notes="GLM-4.7-Flash, GLM-4.6V-Flash and GLM-4.5-Flash are 'Free' on Z.AI's pricing page; the rest (GLM-5.x, "
             "*-FlashX) bill the key. Rate limits aren't published: community lists say ~1 concurrent request "
             "(checked 2026-12-10, #40)."),
    _p("cerebras", "Cerebras Inference", endpoint="https://api.cerebras.ai", docs_url="https://inference-docs.cerebras.ai/",
       notes="CANDIDATE: TRIAL_CREDITS, not a free tier: reported $5 for 30 days, card required (#14 C4). Unverified."),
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
    _p("ovh-ai-endpoints", "OVHcloud AI Endpoints", endpoint="https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
       docs_url="https://docs.ovhcloud.com/en/guides/public-cloud/ai-machine-learning/ai-endpoints-responses-api.md",
       notes="CANDIDATE: verify free quota. Endpoint as in OVH's own code samples (#16)."),
    _p("hf-inference", "Hugging Face Inference Providers", endpoint="https://router.huggingface.co",
       docs_url="https://huggingface.co/docs/inference-providers", notes="CANDIDATE: free monthly credits; verify."),
    # --- wave-1 providers from #14 Part C1 (#27): leads only, endpoints as the community sources give them ---
    _p("runcrate", "Runcrate", endpoint="https://api.runcrate.ai/v1", auth="env:RUNCRATE_API_KEY",
       notes="CANDIDATE: verify against the provider's own docs. Reported: GitHub sign-in (account 30+ days), weekly allowance."),
    _p("llm7", "LLM7.io", endpoint="https://api.llm7.io/v1", auth="none",
       notes="CANDIDATE: verify against the provider's own docs. Reported keyless, but its docs no longer promise a free tier."),
    _p("kado", "Kado", endpoint="https://api.kado.so/v1", auth="env:KADO_API_KEY",
       notes="CANDIDATE: verify against the provider's own docs. Reported ad-supported, 60 RPM, 1K/day per end user."),
    _p("synap", "Synap", endpoint="https://synap402.com", auth="env:SYNAP_API_KEY",
       notes="CANDIDATE: verify against the provider's own docs (API path unknown). Reported 100K tokens/day, Google sign-in."),
    _p("anyapi", "AnyAPI", auth="env:ANYAPI_API_KEY",
       notes="CANDIDATE: verify against the provider's own docs (endpoint unknown). Reported 20 RPM, 200/day, key."),
    _p("agnes-ai", "Agnes AI", endpoint="https://apihub.agnes-ai.com/v1", auth="env:AGNES_API_KEY",
       notes="CANDIDATE: verify against the provider's own docs. Reported ~30 RPM, email sign-up."),
    _p("pollinations", "Pollinations", endpoint="https://gen.pollinations.ai/v1", auth="env:POLLINATIONS_API_KEY",
       notes="CANDIDATE: verify against the provider's own docs. Sources disagree: keyless vs key + pollen credits."),
    _p("routeway", "Routeway", auth="env:ROUTEWAY_API_KEY",
       notes="CANDIDATE: verify against the provider's own docs (endpoint unknown). Reported :free models, 5 RPM, 200/day."),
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
    _m("opencode/flint-40b-free", "opencode-pool", classification=FREE_RECURRING, verified=False, logs_prompts=True,
       note="GONE: no longer in the free pool (2026-12-10 check, #39); SQUONK moved to opencode/flint-v1.1-free"),
    _m("opencode/flint-v1.1-free", "opencode-pool", classification=FREE_RECURRING, verified=True, logs_prompts=True,
       context=262_144, tools=True, note="SWE-style multi-file fixes (SQUONK); in the free pool 2026-12-10, free for a limited time"),
    _m("opencode/subq-savant-1.4-free", "opencode-pool", classification=FREE_RECURRING, verified=True,
       context=4_194_304, tools=True, vision=True, note="Whole-repo reading, 4M-token context (SLURP); in the free pool 2026-12-10 (beta)"),
    _m("opencode/muse-ember-1.1-free", "opencode-pool", classification=FREE_RECURRING, verified=True, logs_prompts=True,
       context=1_048_576, tools=True, vision=True, note="Agent work (ZORP); in the free pool 2026-12-10, free for a limited time"),
    _m("opencode/iceman-free", "opencode-pool", classification=FREE_RECURRING, verified=True, logs_prompts=True, note="Second opinions & reviews"),
    _m("opencode/seaglass-alpha-free", "opencode-pool", classification=FREE_RECURRING, verified=True, logs_prompts=True, note="Experimental ideas"),
    _m("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", "openrouter", classification=FREE_LIMITED, verified=True, note="Heavy reasoning & architecture"),
    _m("openrouter/google/gemma-4-31b-it:free", "openrouter", classification=FREE_LIMITED, verified=True, note="Clear explanations & docs"),
    _m("openrouter/baidu/ernie-5.5-flash-preview:free", "openrouter", classification=FREE_LIMITED, verified=True, note="Kept for identity stability: no longer in the catalogue's free list (2026-12-08 scan); see PLONK"),
    # --- December 2026 free-frontier scan (issue #7 links + official catalogue, checked 2026-12-08):
    # each id was confirmed present with zero prompt/completion pricing in OpenRouter's public API.
    _m("openrouter/particle-ai/particle-1:free", "openrouter", classification=PAID, verified=True,
       context=1_000_000, tools=True, vision=True,
       note="NO LONGER FREE: gone from the catalogue's free list, particle-1 is priced (2026-12-10 check, #39); "
            "PRISM moved to openrouter/meta/muse-ember-1.1:free"),
    _m("openrouter/meta/muse-ember-1.1:free", "openrouter", classification=FREE_LIMITED, verified=True,
       context=1_048_576, tools=True, vision=True,
       note="1M-ctx multimodal agent model (PRISM); zero-priced in the official catalogue 2026-12-10"),
    _m("zai/glm-4.7-flash", "zai", classification=FREE_LIMITED, verified=True, context=200_000, tools=True,
       note="GLUG: free on Z.AI's pricing page and in models.dev (2026-12-10); 200K context, 128K output"),
    _m("cloudflare-workers-ai/@cf/zai-org/glm-4.7-flash", "cloudflare-workers-ai", classification=FREE_LIMITED,
       verified=True, context=131_072, tools=True, logs_prompts=False,
       note="FLURB: 5,500 Neurons/M input, 36,400/M output: the cheapest text model in the 2026-12-18 comparison, "
            "so about 1.8M input or 0.27M output tokens/day from the SHARED 10,000-Neuron allowance "
            "(https://developers.cloudflare.com/workers-ai/platform/pricing/). Zero data retention, no training "
            "(https://developers.cloudflare.com/workers-ai/platform/data-usage/)."),
    _m("cloudflare-workers-ai/@cf/deepseek-ai/deepseek-v4.1-flash-1017", "cloudflare-workers-ai",
       classification=FREE_LIMITED, verified=True, context=1_048_576, tools=True, vision=True, logs_prompts=False,
       note="MONSOON: 1M context, vision, tools; 27,273 Neurons/M input, 109,091/M output (545/M cached input): "
            "about 0.37M input or 92K output tokens/day. It SHARES FLURB's 10,000 Neurons/day, it does not get its "
            "own (https://developers.cloudflare.com/workers-ai/platform/pricing/). Zero data retention, no training "
            "(https://developers.cloudflare.com/workers-ai/platform/data-usage/)."),
    _m("openrouter/liquid/lfm-3-1.7b:free", "openrouter", classification=FREE_LIMITED, verified=True,
       context=262_144, tools=True, logs_prompts=True,
       note="Small fast model (BLIP); zero-priced 2026-12-10; its catalogue entry says prompts may be retained"),
    _m("openrouter/google/gemma-4-26b-a4b-it:free", "openrouter", classification=FREE_LIMITED, verified=True,
       context=262_144, tools=True, vision=True,
       note="Vision+tools Gemma; verified free in the official catalogue 2026-12-08"),
    _m("openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "openrouter", classification=FREE_LIMITED, verified=True,
       context=256_000, tools=True, vision=True,
       note="Omni-modal (screenshots/diagrams/logs) reasoning; verified free 2026-12-08"),
    _m("openrouter/recursive/flint-v1.1:free", "openrouter", classification=FREE_LIMITED, verified=True,
       context=262_144, tools=True,
       note="SWE-style precise editing model; verified free 2026-12-08"),
    _m("openrouter/nvidia/nemotron-3.5-super-vl:free", "openrouter", classification=FREE_LIMITED, verified=True,
       context=1_000_000, vision=True,
       note="Key-based lane for the pool's docs/VL model (openrouter/nvidia/...:free)"),
    _m("openrouter/nvidia/nemotron-3.5-lightning:free", "openrouter", classification=FREE_LIMITED, verified=True,
       context=1_000_000, tools=True,
       note="Key-based lane for the pool's fast model (openrouter/nvidia/...:free)"),
    _m("openrouter/openrouter/free", "openrouter", classification=FREE_LIMITED, verified=True,
       note="OpenRouter's auto-router across currently-free models: never picks a paid one"),
    # --- candidates hatched from the issue's discovery links (2.2: leads, not promises).
    # verified=False ON PURPOSE (2.3): every claim below was cross-read from the linked community
    # directories on 2026-12-08 and still needs the provider's own docs before it may route as free.
    _m("glm-4.7-flash", "zai", context=200_000,
       note="CANDIDATE (issue links: nejib1/Free-LLM, mnfst/awesome-free-llm-apis): permanently free GLM Flash at "
            "https://api.z.ai/api/paas/v4; ~1 concurrent request, ~1000 req/day. Verify at docs.z.ai before routing."),
    _m("glm-4.6v-flash", "zai", vision=True,
       note="CANDIDATE (issue links): free vision GLM Flash at api.z.ai/api/paas/v4; verify at docs.z.ai."),
    _m("groq/openai/gpt-oss-120b", "groq", classification=FREE_LIMITED, verified=True, context=131_072, tools=True,
       logs_prompts=True, note="GROMP: Groq free plan 10 RPM / 100 RPD / 8K TPM / 200K TPD (2026-12-17, https://console.groq.com/docs/rate-limits)"),
    _m("groq/openai/gpt-oss-20b", "groq", classification=FREE_LIMITED, verified=True, context=131_072, tools=True,
       logs_prompts=True, note="FROB: fast lane; same Groq free-plan limits (2026-12-17, https://console.groq.com/docs/rate-limits)"),
    _m("groq/qwen/qwen3.8-27b", "groq", classification=FREE_LIMITED, verified=True, context=131_072, tools=True,
       logs_prompts=True, note="QUORB: same Groq free-plan limits (2026-12-17, https://console.groq.com/docs/rate-limits)"),
    _m("groq/llama-3.1-8b-instant", "groq", classification=PAID, verified=True, context=131_072, tools=True,
       note="NOT FREE (#43): absent from Groq's Free Plan limits table; https://console.groq.com/docs/models lists it Enterprise/Contact Sales (checked 2026-12-17). #41's 14,400 RPD claim is not in Groq's docs."),
    _m("@cf/openai/gpt-oss-120b", "cloudflare-workers-ai", classification=FREE_LIMITED, verified=True,
       context=128_000, tools=True, logs_prompts=False,
       note="Checked 2026-12-18 (#45): 31,818 Neurons/M input, 68,182/M output (about 0.31M input or 0.15M output "
            "tokens/day from the shared 10,000 Neurons); 128K context, tools, zero data retention. No Goober: it "
            "costs 5.8x GLM-4.7-Flash on input. https://developers.cloudflare.com/workers-ai/models/gpt-oss-120b/"),
    _m("@cf/qwen/qwen3.8-27b", "cloudflare-workers-ai", classification=FREE_LIMITED, verified=True,
       context=262_144, tools=True, vision=True, logs_prompts=False,
       note="Checked 2026-12-18 (#45): 40,909 Neurons/M input, 290,909/M output (about 0.24M input or 34K output "
            "tokens/day from the shared 10,000 Neurons); 262K context, vision, tools, zero data retention. No "
            "Goober: 7.4x GLM-4.7-Flash on input. https://developers.cloudflare.com/workers-ai/models/qwen3.8-27b/"),
    _m("@cf/deepseek-ai/deepseek-v4-flash-0731", "cloudflare-workers-ai", classification=FREE_LIMITED, verified=True,
       context=1_048_576, tools=True, logs_prompts=False,
       note="Checked 2026-12-18 (#45): 40,000 Neurons/M input, 120,000/M output (about 0.25M input or 83K output "
            "tokens/day from the shared 10,000 Neurons). DEPRECATED 11/20/2026: do not add. "
            "https://developers.cloudflare.com/workers-ai/models/deepseek-v4-flash-0731/"),
    _m("@cf/moonshotai/kimi-k2.7-code", "cloudflare-workers-ai", classification=FREE_LIMITED, verified=True,
       context=262_144, tools=True, vision=True, logs_prompts=False,
       note="Checked 2026-12-18 (#45): 86,364 Neurons/M input, 363,636/M output (about 0.12M input or 27K output "
            "tokens/day from the shared 10,000 Neurons). DEPRECATED 11/20/2026: do not add. "
            "https://developers.cloudflare.com/workers-ai/models/kimi-k2.7-code/"),
    _m("@cf/meta/llama-3.3-70b-instruct-fp8-fast", "cloudflare-workers-ai",
       note="CANDIDATE (issue links): Cloudflare Workers AI free allocation (10k neurons/day); verify at developers.cloudflare.com/workers-ai/."),
    _m("@cf/zai-org/glm-4.7-flash", "cloudflare-workers-ai", classification=FREE_LIMITED, verified=True,
       context=131_072, tools=True, logs_prompts=False,
       note="Alias (no provider prefix) of cloudflare-workers-ai/@cf/zai-org/glm-4.7-flash (FLURB), verified 2026-12-18 (#45)."),
    _m("moonshotai/kimi-k2-thinking", "nvidia-nim",
       note="CANDIDATE (issue links: Rishurajgautam24/free-claude-code): NVIDIA NIM ~40 RPM (unpublished officially); phone-verified accounts; verify at build.nvidia.com."),
    _m("z-ai/glm4.7", "nvidia-nim",
       note="CANDIDATE (issue links): NVIDIA NIM free tier; quota unpublished; verify at build.nvidia.com."),
    _m("gpt-oss-120b", "ovh-ai-endpoints",
       note="CANDIDATE (issue links): OVHcloud anonymous sandbox 2 RPM/IP, EU-hosted; keyed access is paid; verify."),
    _m("Meta-Llama-3_3-70B-Instruct", "ovh-ai-endpoints",
       note="CANDIDATE (issue links): OVHcloud anonymous sandbox 2 RPM/IP; verify at help.ovhcloud.com."),
    _m("gemini-flash-latest", "google-ai-studio", context=1_000_000, vision=True,
       note="CANDIDATE (issue links: janus-sh/Janus ranks it #1 free): AI Studio free tier, no card; EEA/UK/CH restrictions; free tier may train on prompts. Verify at ai.google.dev."),
    _m("gemini-3.8-flash", "google-ai-studio", vision=True,
       note="CANDIDATE (issue links): AI Studio free tier; per-model quotas unpublished; verify at ai.google.dev/pricing."),
    _m("google/gemini-2.5-flash-lite", "google-ai-studio", classification=FREE_LIMITED, verified=True,
       context=1_048_576, tools=True, vision=True, logs_prompts=True,
       note="Gemini 2.5 Flash-Lite (model code gemini-2.5-flash-lite) is listed as Free of charge on the Gemini API pricing page "
             "(https://ai.google.dev/gemini-api/docs/pricing). Per-project RPM/TPM/RPD limits are shown in AI Studio and are not "
             "published as fixed numbers in docs (https://ai.google.dev/gemini-api/docs/rate-limits). Free-tier content may be used "
             "to improve Google products (https://ai.google.dev/gemini-api/terms)."),
    _m("google/gemma-4-31b-it", "google-ai-studio", classification=FREE_LIMITED, verified=True,
       tools=True, vision=True, logs_prompts=True,
       note="Gemma 4 31B IT (Gemini API model code gemma-4-31b-it) is listed as Free of charge on the Gemini API pricing page "
             "(https://ai.google.dev/gemini-api/docs/pricing); no paid Gemma 4 tier is listed there. Per-project RPM/TPM/RPD limits "
             "are shown in AI Studio and are not published as fixed numbers in docs (https://ai.google.dev/gemini-api/docs/rate-limits). "
             "Image input and function calling are documented for Gemma on the Gemini API (https://gemma.ai/deployment/gemini-api/); "
             "context length is not published on those pages, so it stays unknown (0). "
             "Free-tier content may be used to improve Google products (https://ai.google.dev/gemini-api/terms)."),
    _m("codestral-latest", "mistral",
       note="UNVERIFIED — NOT A FREE MODEL (#46): absent from Mistral's current API pricing page "
             "(https://docs.mistral.ai/inference/pricing). Mistral has no free API allowance: Free mode covers Vibe usage only and "
             "API usage is paid (Pro/Team monthly allowance or pay-as-you-go prepaid credits — https://docs.mistral.ai/admin/billing-usage/subscriptions). "
             "Kept UNKNOWN/unverified on purpose; never routed as free. If codestral returns, verify it against Mistral's own docs first."),
    _m("command-a", "cohere",
       note="CANDIDATE (issue links): Cohere TRIAL key (1000 calls/month, NON-COMMERCIAL) - a trial is NOT a free tier (2.3); verify at docs.cohere.com."),
    _m("kilo/kilo-auto/free", "kilo", classification=FREE_RECURRING, verified=True, note="Kilo's free auto model"),
    _m("deepseek-v4-1-flash-1017", "venice", classification=PAID, verified=True, logs_prompts=False, note="Venice private model (no retention)"),
    _m("groq/*", "groq", classification=FREE_LIMITED, verified=False, note="Wildcard for discovery only: a groq/* id is NOT automatically free — check it against https://console.groq.com/docs/rate-limits; slim agent required (8K TPM free cap)"),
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
    _r("gemini", "Gemini CLI", verified=False,
       note="NOT USABLE: reportedly shut down on 2026-06-18, replaced by Antigravity (our DERP runs agy) (#14 C3)."),
    _r("goose", "Goose (block)", headless=True, session=True, model_selectable=True, auth="env", verified=False,
       note="EVALUATED (#28): MAYBE, the best of the three. `goose run -t` + --output-format json, sessions, "
            "GOOSE_PROVIDER/GOOSE_MODEL + OPENAI_HOST; no documented exit codes, parallel safety or sandbox."),
    _r("openhands", "OpenHands", verified=False, note="CANDIDATE: heavy; evaluate isolation needs."),
    _r("aider", "Aider", headless=True, model_selectable=True, auth="env", verified=False,
       note="EVALUATED (#30): MAYBE. --message + --yes-always, OPENAI_API_BASE; auto-commits each edit and documents "
            "no parallel use on one repo (one worktree per instance); no exit-code or JSON contract, no sandbox."),
    _r("cline", "Cline", verified=False, note="CANDIDATE: IDE-shaped; headless story unclear."),
    _r("qwen", "Qwen Code", verified=False,
       note="NOT USABLE for free: its free OAuth tier reportedly ended on 2026-04-15 (#14 C3); would need a paid key."),
    _r("continue", "Continue", verified=False, note="CANDIDATE: IDE-shaped."),
    _r("pi", "Pi (badlogic)", verified=False, note="CANDIDATE."),
    _r("crush", "Crush (charmbracelet)", model_selectable=True, auth="env", verified=False,
       note="EVALUATED (#29): MAYBE, leaning no. `crush run` flags, exit codes and output are undocumented; project "
            "config runs at startup; FSL-1.1-MIT licence (source-available) needs review."),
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

    def __init__(self, path: Path = REGISTRY_FILE, discovery_sources=None):
        self.path = path
        self.discovery_sources: Dict[str, DiscoverySource] = {"openrouter": OpenRouterCatalogueSource()}
        if discovery_sources:
            for source_id, source in discovery_sources.items():
                self.register_discovery_source(source_id, source)
        self.providers: Dict[str, ProviderRecord] = {p.id: p for p in CURATED_PROVIDERS}
        self.models: Dict[str, ModelRecord] = {m.id: m for m in CURATED_MODELS}
        self.runtimes: Dict[str, RuntimeRecord] = {r.id: r for r in CURATED_RUNTIMES}
        # Candidate Goobers from Goober Scout (issue 7.4 Stage G/H): plain dicts on purpose - their
        # shape is the UI's contract (name/role/talents/avatar/status), not an AgentConfig. Approved
        # candidates become real Goobers at orchestrator start (agents.load_dynamic_roster).
        self.goobers: Dict[str, dict] = {}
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
        for row in data.get("goobers", []):
            if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]:
                self.goobers.setdefault(row["id"], row)

    def save(self):
        """Persist ONLY non-curated (discovered/edited) records, so the file stays a small delta."""
        data = {}
        for kind, store in (("providers", self.providers), ("models", self.models), ("runtimes", self.runtimes)):
            curated_ids = {p.id for p in CURATED_PROVIDERS} if kind == "providers" else (
                {m.id for m in CURATED_MODELS} if kind == "models" else {r.id for r in CURATED_RUNTIMES})
            rows = [asdict(rec) for rid, rec in store.items() if rid not in curated_ids]
            if rows:
                data[kind] = rows
        if self.goobers:
            data["goobers"] = list(self.goobers.values())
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

    # ---------- candidate Goobers (issue 7.4 Stage G/H: proposed -> approved/rejected -> registered) ----------
    def add_goober_candidate(self, profile: dict) -> bool:
        """Store/refresh a scout-proposed Goober profile. Existing ids are never clobbered: an
        approved identity is stable (issue 4)."""
        cid = profile.get("id")
        if not isinstance(cid, str) or not cid or cid in self.goobers:
            return False
        self.goobers[cid] = profile
        self.save()
        return True

    def set_goober_flag(self, cid: str, **flags):
        if g := self.goobers.get(cid):
            g.update(flags)
            self.save()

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
        return [FREE_RECURRING, FREE_LIMITED]

    # ---------- provider-neutral catalogue discovery (issue 7.4) ----------
    def register_discovery_source(self, source_id: str, source: DiscoverySource):
        """Register an explicit adapter; source IDs are local keys, not arbitrary URLs."""
        if not isinstance(source_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", source_id):
            raise ValueError("discovery source id is invalid")
        if not isinstance(getattr(source, "source_id", None), str) or not isinstance(
            getattr(source, "provider_id", None), str
        ) or not callable(getattr(source, "fetch_models", None)):
            raise ValueError("discovery source does not implement the adapter contract")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", source.provider_id):
            raise ValueError("discovery source provider id is invalid")
        self.discovery_sources[source_id] = source

    def discover_models(self, source_id: str, fetcher=None, limit: int = 30) -> List[dict]:
        """Import unknown catalogue candidates from a registered source without verifying them."""
        source = self.discovery_sources.get(source_id)
        if source is None:
            raise ValueError("discovery source is not registered")
        rows = source.fetch_models(fetcher=fetcher, limit=max(1, min(int(limit), 30)))
        discovered = []
        for row in rows:
            if len(discovered) >= max(1, min(int(limit), 30)):
                break
            if not isinstance(row, dict):
                continue
            upstream_id = row.get("upstream_id")
            canonical_id = row.get("canonical_id")
            if not isinstance(upstream_id, str) or not re.fullmatch(
                r"@?[A-Za-z0-9][A-Za-z0-9._:/-]{0,239}", upstream_id
            ):
                continue
            expected_id = source.provider_id + "/" + upstream_id
            if canonical_id != expected_id or expected_id in self.models:
                continue
            context = row.get("context", 0)
            if not isinstance(context, int) or isinstance(context, bool) or not 0 <= context <= 10_000_000:
                context = 0
            name = _safe_catalogue_text(row.get("display_name", ""), 200)
            pricing = row.get("pricing_hint") if isinstance(row.get("pricing_hint"), dict) else {}
            modalities = row.get("input_modalities_hint") if isinstance(row.get("input_modalities_hint"), list) else []
            safe_pricing = {
                str(k)[:40]: _safe_catalogue_text(str(v), 80)
                for k, v in pricing.items()
                if isinstance(k, str) and isinstance(v, (str, int, float)) and not isinstance(v, bool)
                and not (isinstance(v, float) and not math.isfinite(v))
            }
            safe_modalities = [_safe_catalogue_text(x, 40) for x in modalities[:12] if isinstance(x, str)]
            safe_modalities = [x for x in safe_modalities if x]
            source_name = _safe_catalogue_text(getattr(source, "source_id", source_id), 80)
            record = ModelRecord(
                id=expected_id, provider_id=source.provider_id, classification=UNKNOWN, verified=False,
                context=context,
                note="Discovered from public catalogue; pricing, terms, access and capabilities are unverified.",
                extra={"discovery_source": source_name, "upstream_id": upstream_id,
                       "display_name": name, "pricing_hint": safe_pricing,
                       "input_modalities_hint": safe_modalities, "discovered_at": _now()},
            )
            self.models[expected_id] = record
            discovered.append({"id": expected_id, "name": name, "context": context,
                               "classification": UNKNOWN, "verified": False,
                               "pricing_hint": safe_pricing, "input_modalities_hint": safe_modalities})
        if discovered:
            self.save()
        return discovered

    def discover_openrouter(self, fetcher=None, limit: int = 30) -> List[dict]:
        """Backward-compatible OpenRouter entry point; all normalization uses its source adapter."""
        return self.discover_models("openrouter", fetcher=fetcher, limit=limit)

    # ---------- bounded manual capability probe (issue 5 / 7.4) ----------
    def probe_openrouter_free_model(self, model_id: str, api_key: str, fetcher=None) -> dict:
        """Send one tiny synthetic request to an explicitly discovered :free candidate.

        This checks basic chat-completions reachability only. It never verifies pricing/terms,
        tool use, streaming, or model quality, and never promotes the model into the active roster.
        """
        model = self.models.get(model_id)
        if not model or model.extra.get("discovery_source") != "openrouter-public-models":
            raise ValueError("Model is not an imported OpenRouter discovery candidate")
        upstream_id = model.extra.get("upstream_id", "")
        if not isinstance(upstream_id, str) or not upstream_id.endswith(":free"):
            raise ValueError("Capability probes are restricted to explicitly free catalogue IDs")
        if model.classification != UNKNOWN or model.verified:
            raise ValueError("Only UNKNOWN, unverified candidates may be probed")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("OPENROUTER_API_KEY is not configured")

        url = "https://openrouter.ai/api/v1/chat/completions"
        body = json.dumps({
            "model": upstream_id,
            "messages": [{"role": "user", "content": "Reply with exactly: GOOBER_PROBE_OK"}],
            "max_tokens": 8,
            "temperature": 0,
            "stream": False,
        }).encode("utf-8")
        headers = {"Authorization": "Bearer " + api_key.strip(),
                   "Content-Type": "application/json", "Accept": "application/json",
                   "User-Agent": "GooberSwarm-capability-probe/1.0"}
        try:
            if fetcher is None:
                req = urllib.request.Request(url, data=body, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=12) as response:
                    payload = response.read(64 * 1024 + 1)
            else:
                payload = fetcher(url, headers, body, 12)
        except Exception as exc:
            # Never include exception text: HTTP libraries can echo request details.
            raise RuntimeError("OpenRouter capability probe request failed") from exc
        if not isinstance(payload, bytes):
            raise ValueError("OpenRouter probe returned an invalid response")
        if len(payload) > 64 * 1024:
            raise ValueError("OpenRouter probe response exceeds 64 KiB")
        try:
            data = json.loads(payload)
            choices = data.get("choices")
            message = choices[0].get("message", {}) if isinstance(choices, list) and choices else {}
            content = message.get("content") if isinstance(message, dict) else None
        except (ValueError, TypeError, AttributeError, IndexError):
            raise ValueError("OpenRouter probe returned invalid chat-completions JSON") from None
        if not isinstance(content, str) or not content.strip():
            raise ValueError("OpenRouter probe response contained no text")
        result = {"status": "reachable", "checked_at": _now(), "check": "chat_completions",
                  "response_chars": min(len(content), 1000), "verified": False}
        model.extra["probe"] = result
        self.save()
        return {"id": model_id, **result,
                "note": "Basic endpoint reachability only; pricing, terms and capabilities remain unverified."}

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
                "discovered_models": discovered[-30:], "roles": ROLE_CATALOG,
                "goober_candidates": [
                    {"id": g["id"], "name": g.get("name", ""), "model_id": g.get("model_id", ""),
                     "role": g.get("role", ""), "status": g.get("status", ""),
                     "experimental": g.get("experimental", False), "registered": g.get("registered", False)}
                    for g in self.goobers.values()][-30:]}


def role_of(name: str) -> dict:
    """Look up a specialist role by role id."""
    return next((r for r in ROLE_CATALOG if r["role"] == name), {})
