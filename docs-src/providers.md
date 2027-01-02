# Providers, Models, Runtimes & the self-expanding swarm {#providers}

> Looking for who works today, and what each one costs? See [the Goobers](goobers.html). To find new free models from the app, see
> [the Scout tab](webapp.html#scout-tab). This page is for people who work on the swarm itself.

This page is the working plan for [issue #7](https://github.com/goober-swarm/goober-swarm/issues/7):
turning the swarm into a self-expanding workforce of specialised Goobers. Milestone 1 (the data
layer) is merged into the orchestrator; the later milestones build on it. Each milestone keeps the
swarm shippable: no step asks you to re-auth your Goobers or re-run `vm.sh build`.

## The five concepts {#concepts}

The old code tied one Goober to one CLI and one free-text provider string. The registry layer
(`orchestrator/registry.py`) separates them:

- **Runtime** — the executable that carries a turn (`opencode`, `codex`, `agy`, …). Owns the
  command plumbing: headless flags, sessions, model selection, image attachment.
- **Provider** — the service serving a model (OpenCode's free pool, OpenRouter, Groq, …;
  hosted APIs only: Goober Swarm does not run local models). Owns auth, quotas, pricing and terms. Records reference credentials by
  **env-var name only** — the values stay in your `~/.config/goober/.env`, exactly as before.
- **Model** — the model, with a canonical id, capabilities and an honest cost classification:
  `FREE_RECURRING`, `FREE_LIMITED`, `TRIAL_CREDITS`, `PAID`, `UNKNOWN` (`LOCAL` remains only to read
  old stored data: no local models). Trials are never
  called free tiers; unverified candidates stay `UNKNOWN` and are never routed as free.
- **Goober** — a stable worker identity (name, role, talents, avatar) that *points* at a preferred
  backend plus fallbacks. Changing its model never changes its identity or its saved stats.
- **Run** — one execution of a Goober (an `AgentState` turn, unchanged).

Every roster entry now declares `runtime_id`, `provider_id`, `role` and model `fallbacks`, and
`AgentManager._validate_roster()` keeps the registry and the roster in sync (unknown ids are
registered as unverified instead of crashing — a hand-edited roster must never break the swarm).

## What ships in Milestone 1 {#milestone1}

- **Curated catalog** ({{registry_providers}} providers, {{registry_models}} models,
  {{registry_runtimes}} runtimes): the providers the roster already runs on daily are
  `verified=True` with honest classifications; the issue's first-wave candidates (Google AI Studio,
  Groq, Cloudflare Workers AI, NVIDIA NIM, SambaNova, Cohere, Z.AI, Cerebras, Fireworks, Together,
  DeepInfra, Mistral, DeepSeek, SiliconFlow, Hyperbolic, OVHcloud, Hugging Face, and from #14's
  wave 1 Runcrate, LLM7.io, Kado, Synap, AnyAPI, Agnes AI, Pollinations, Routeway) are in as **candidates** with `verified=False` — leads to verify, not promises.
- **Runtime candidates** (Goose, OpenHands, Aider, Cline, Qwen Code, Continue, Pi, Crush,
  SWE-agent, Janus, tgpt, Gemini CLI) are registered with capability flags to fill in during
  evaluation — so "avoid adding a CLI just to reach a model" is now a data question.
- **Specialist roles** — the twelve from the issue (Pixel, Patch, Sage, Scout, Quill, Sentinel,
  Forge, Atlas, Spark, Oracle, Scribe, Relay) are a catalog in `registry.ROLE_CATALOG`, and every
  current Goober carries the role that matches its talents (SPLAT = sentinel, DOOFUS = scout,
  PICKLE = patch, GLORP = atlas, …). Renaming Goobers to the specialist roster is deliberately a
  later, opt-in step: names are identities, and your saved stats/cooldowns/sessions belong to them.
- **Usage ledger** — every finished turn records provider, model, verdict and tokens
  (`usage` table). `db.usage_summary()` rolls it up per provider; that is the raw data the
  quota-aware scheduler (Milestone 3) routes on, and what 429 handling will read.
- **Goober-dex fields** — agent states now carry `provider_id`, `runtime_id`, `role`,
  `classification` and `provider_verified`, and `/api/state` includes a registry summary.
  The UI can surface them whenever you want; nothing in the app changes yet.

## Roadmap {#roadmap}

1. **Milestone 1 — data layer (done):** registries, roster identity, honest classification,
   usage ledger, dex fields.
2. **Milestone 2 — quota-aware routing:** use the ledger in bid scoring (prefer providers with
   quota left; bench providers whose window is exhausted), Retry-After aware cooldowns per
   provider, visible cost estimate for paid fallbacks, budget cap with stop/queue.
3. **Milestone 3 — capability probes & benchmarks:** a bounded `CapabilityProbe` per candidate
   model (does it stream, call tools, hold a session?) and a small repeatable benchmark suite
   (repo exploration, bug diagnosis, minimal diff, tests, multi-file, review). Cheap probes first;
   expensive benchmarks only when the expected benefit justifies the cost.
4. **Milestone 4 — GooberFactory:** generate candidate profiles from validated
   model/runtime combinations — assign to an existing role unless the model genuinely adds a
   speciality; original avatar artwork per identity; no duplicates for trivial model variants.
5. **Milestone 5 — Goober Scout (opt-in, off by default):** the discovery pipeline
   Discover → Deduplicate → Verify → Classify → Capability-check → Benchmark → Candidate →
   Approve → Monitor, in four modes (discovery-only, suggest [default], auto-add, experimental).
   Safety rails from the issue stay hard rules: no arbitrary downloaded code, no unknown CLI
   installs without approval, probes in restricted environments, no credential transmission,
   no quota evasion, full audit trail, rollback of registry changes.
6. **Milestone 6 — the dex, expanded:** discovery area (recent finds, proposed Goobers,
   benchmark results, approvals), per-provider quota meters, manual scan button, schedule config
   in the settings panel.

## Manual catalogue discovery preview {#discovery-preview}

The first discovery increment is deliberately read-only with respect to the active roster:

- Call `POST /api/discovery/openrouter` to fetch up to 30 entries from OpenRouter's public
  model catalogue. The scan sends no API key, prompt, or private repository content.
- New entries are deduplicated and persisted in `~/.config/goober/registry.json`.
- Every imported entry remains `UNKNOWN` and `verified=false`. Catalogue pricing and modality
  fields are hints only; they do not establish free-tier eligibility, provider terms, tool support,
  or model availability.
- Candidates appear in the registry summary as `discovered_models`; they are not added to the
  active Goober roster and cannot be selected as free models.
- This is a manual catalogue import, not the scheduled Goober Scout.
- A separate explicit `POST /api/discovery/openrouter/probe` call can test one imported `:free`
  candidate. It requires `OPENROUTER_API_KEY` in the local Goober env file, sends one synthetic
  request capped at 8 output tokens with a 12-second timeout, and stores only a reachability
  result. Paid IDs, curated models, and non-discovery records are rejected.
- A successful probe does **not** verify free-tier terms, pricing, tool use, streaming, quality,
  or model availability beyond that single request. It never changes `UNKNOWN` classification,
  sets `verified`, or registers a Goober. No automatic or scheduled probes run.

More official catalogue adapters exist in `discovery_sources.CATALOGUE_SOURCES`. They follow the same rules (bounded,
sanitized, every entry `UNKNOWN` and unverified), but nothing calls them yet:

- **Groq** (#20): `api.groq.com/openai/v1/models`, needs `GROQ_API_KEY`.
- **Kilo gateway** (#21): `api.kilo.ai/api/gateway/models`, keyless. A `:free` suffix is a hint, not a classification.
- **OpenCode Zen** (#22): `opencode.ai/zen/v1/models`. A `-free` suffix is a hint only.
- **Google AI Studio** (#23): `generativelanguage.googleapis.com/v1beta/models`, needs `GEMINI_API_KEY`. Only models
  that support `generateContent` are kept.
- **Cloudflare Workers AI** (#24): `…/accounts/{id}/ai/models/search?task=Text Generation`, needs
  `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`.
- **NVIDIA NIM** (#25): `integrate.api.nvidia.com/v1/models`. Hosted NIM is a trial for prototyping/evaluation only, not a free tier (#44; see below).

Community free-model lists (the #7 links) go through `community_leads.py` (#26): it reads Janus `free-models.json`
and Free-LLM `catalog.json`. Each entry becomes a **lead** that is never verified or classified, keeps its source
URL, and is dropped if the registry already knows it. The module neither fetches nor registers anything.

## Benchmark result collection preview {#benchmark-preview}

`orchestrator/benchmark.py` defines ten repeatable synthetic benchmark cases covering repository
exploration, bug diagnosis, minimal changes, tests, multi-file work, architecture, tool use, code
review, documentation, and error recovery.

- `BenchmarkRunner.cases()` returns the case prompts and explicit evaluation rubrics.
- `record_run()` accepts externally measured results; it does not call a model or execute submitted
  code. The caller must run cases sequentially in a restricted environment and supply explicit
  correctness, task, test, and tool-use outcomes.
- Cost data is mandatory. The default cost ceiling is **$0**, and the default cumulative model
  latency ceiling is 300 seconds. A run that exceeds either ceiling is rejected before it is saved.
- Only aggregate measurements are persisted to `~/.config/goober/benchmarks.json`; raw prompts,
  model responses, and credentials are not stored. History is versioned, capped at 500 runs, and
  limited to 2 MiB.
- Scores are supplied by an external evaluator or human adjudicator. They are measurements, not
  automatic claims about model quality, and do not verify provider pricing or terms.

A separate `orchestrator/restricted_exec.py` adapter provides a fail-closed command boundary:
it requires a pre-provisioned minimal root filesystem and bubblewrap, disables network namespaces,
binds only that root filesystem read-only, provides a size-capped ephemeral workspace and `/tmp` tmpfs, clears
the child environment, invokes argv without a shell, and enforces bounded wall time, CPU, address-space memory, file size,
process count, open files, core dumps, and output. The launcher starts in a dedicated host process session; on timeout it sends SIGKILL to the entire process group and waits for the direct child to be reaped before returning. This is best-effort process-tree cleanup for the launcher group, not a guarantee against deliberately daemonised processes or kernel-level escape. Its writable `/workspace` is a size-capped 64 MiB tmpfs, and private `/tmp` is a separate size-capped 256 MiB tmpfs; neither exposes host-backed writable storage to the child. The caller-provided empty directory is only a freshness/lifecycle guard and is not mounted into the sandbox, so workspace files are ephemeral and are not returned by this adapter. The root filesystem must contain real `/proc` and `/dev` directories for the namespace
mounts. A process-wide semaphore permits only one active sandbox run per Python orchestrator process; a concurrent attempt is rejected immediately rather than queued. This bounds concurrency only within that process and does not coordinate separate workers, processes, or VMs. The per-run address-space and tmpfs limits are not host-wide memory quotas. The provisioned `ai-orchestrator.service` also applies aggregate systemd cgroup ceilings to the complete orchestrator service tree: `MemoryHigh=5G`, `MemoryMax=6G`, `TasksMax=512`, and `CPUQuota=350%`. These values are sized against the current VM configuration (8 GiB RAM, 4 vCPUs); they cover the orchestrator and its child CLI/sandbox processes across workers in that service, but not Chrome or other separate services, and they are not whole-VM limits. `MemoryMax` is a hard ceiling and can cause processes in the service to be OOM-killed under pressure, so revisit the values if VM sizing or workload changes. The provisioning script writes these settings into the service unit for newly provisioned images; an already-running image will not inherit them until its service unit is updated, systemd is reloaded, and the orchestrator service is restarted. The service delegates the `cpu`, `memory`, and `pids` cgroup-v2 controllers and uses `DelegateSubgroup=manager` (systemd 254+) to keep the service's main process below an otherwise empty delegation root; the executor enables the requested controllers in that root before creating child groups. It exposes the delegation root through `GOOBER_SANDBOX_CGROUP_ROOT`. Each sandbox gets a fresh child cgroup with `memory.max` set to its configured memory limit (2 GiB by default), swap disabled where supported, `cpu.max` capped at one CPU, and `pids.max=32`. The launcher moves itself into that cgroup before executing Bubblewrap; descendants inherit it. A dedicated single-threaded Python launcher performs cgroup attachment and resource-limit setup before `exec`; the multithreaded orchestrator does not use `subprocess.Popen(preexec_fn=...)`. If bounded output files cannot be created, the newly allocated cgroup is cleaned up before the run is rejected. Cleanup uses `cgroup.kill` and waits for the cgroup to become empty before removing it. If delegation, required controller files, attachment, or cleanup are unavailable, execution fails closed. This requires a cgroup-v2 host with systemd delegation and `cgroup.kill` support; it has not yet been validated on a live provisioned VM. The caller-provided workspace must be an existing, empty directory; non-empty workspaces
are rejected so existing repository or host files cannot be exposed accidentally. Create a fresh
dedicated workspace for each run and collect only the intended outputs afterward. It does not
provision the root filesystem or run models. If bubblewrap is unavailable, execution is refused. The invocation explicitly requires a user namespace (rather than Bubblewrap's optional `--unshare-user-try` behavior), isolates IPC, PID, network, and UTS namespaces, attempts a cgroup namespace, disables and asserts against nested user namespaces, and drops all sandbox capabilities. These controls require Bubblewrap 0.8.0 or newer; unsupported options make Bubblewrap fail rather than silently weakening the boundary. The launcher now compiles a classic-BPF seccomp filter through `libseccomp` and passes its inherited descriptor to Bubblewrap with `--seccomp`; provisioning explicitly installs the `libseccomp2` runtime. The filter defaults to allow for compatibility, but returns `EPERM` for kernel-management and namespace syscalls (`mount`, `umount2`, `pivot_root`, `chroot`, `setns`, `unshare`), tracing and kernel attack-surface syscalls (`ptrace`, `bpf`, `perf_event_open`, `userfaultfd`, module loading, kexec, and file-handle access), keyring operations, cross-process memory operations, and io_uring entry points. Where available, `clone3` returns `ENOSYS` so libc can fall back to `clone`; ordinary process/thread creation remains available. The required syscall names must resolve and BPF export must succeed or launch fails closed. A Linux integration test installs the exact exported BPF program in a disposable child process, checks that an ordinary `getpid` call still works, and verifies that `ptrace` returns `EPERM`; this validates kernel enforcement of the filter itself, but is not an end-to-end Bubblewrap or live-VM test. A second Linux integration test passes the same generated filter descriptor to Bubblewrap with `--seccomp`, runs a Python workload inside its namespaces, and verifies that ordinary process inspection works while `ptrace` is denied. It skips only when Bubblewrap is missing or the CI host cannot create user namespaces; a skip is not evidence that the Bubblewrap path passed. Neither test replaces validation on the provisioned VM. This is a denylist, not a syscall allowlist: ordinary syscalls remain available, and this policy does not prove that all kernel attack surface or dangerous ioctl/socket argument combinations are blocked. The filter is applied by Bubblewrap to the sandbox workload after Bubblewrap has completed setup, not to the trusted launcher. A read-only root filesystem, namespaces, capabilities reduction, cgroups, rlimits, and this seccomp layer still do not constitute a complete hostile-code boundary. This is a low-level isolation primitive, not a complete hostile-code security\nguarantee; production deployment still requires a hardened host/container policy and review.

The benchmark runner is a collection and scoring foundation; restricted execution adapters,
automated adjudication, comparison views, and Goober candidate generation remain future work.

## Free-tier frontier expansion: the December 2026 scan {#frontier-scan}

Issue #7 lists community discovery leads. Every link was reviewed (2026-12-08) as a *lead only*,
per section 2.2; the claims below were then separated into what the swarm may route and what still
needs verification against the provider's own docs (2.3).

Live-verified and added to the curated roster (each id confirmed with zero prompt/completion pricing
in OpenRouter's official catalogue on 2026-12-08):

| Model id | Why it is useful |
| --- | --- |
| `openrouter/particle-ai/particle-1:free` | 1M-token multimodal reasoning (tools + vision) — hatched **PRISM** |
| `openrouter/google/gemma-4-26b-a4b-it:free` | vision + tools Gemma — hatched **GLITCH** (the swarm's first UI/CSS specialist) |
| `openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | omni-modal (screenshots, diagrams, logs) — hatched **OMNI** |
| `openrouter/recursive/flint-v1.1:free` | SWE-style precise editing — hatched **CHISEL** |
| `openrouter/nvidia/nemotron-3.5-lightning:free` | fast lane; also **PLONK**'s new model |
| `openrouter/nvidia/nemotron-3.5-super-vl:free` | docs/vision lane for when the pool rotates |
| `openrouter/openrouter/free` | OpenRouter's auto-router across currently-free models — hatched **JAM** |

All of them ride the proven OpenCode + `OPENROUTER_API_KEY` plumbing, with the same daily-cap quota
behaviour the existing OpenRouter Goobers already have.

Monitoring catch from the same scan: `openrouter/baidu/ernie-5.5-flash-preview:free` is **no longer
in the catalogue's free list**. PLONK kept its identity (name, role, talents) and was repointed to
`nemotron-3.5-lightning:free` — the architecture working as intended (issue 4: a model change never
rebrands the Goober).

**2026-12-10 check (#39).** A second read of the two public free lists (OpenRouter's catalogue and OpenCode Zen's
model list, keyless, no prompts sent) found two rotations and four new free models:

- **PRISM:** `particle-ai/particle-1` is priced now (the registry keeps it as `PAID`). PRISM moved to
  `openrouter/meta/muse-ember-1.1:free`, which also has a 1M-token context, tools and vision.
- **SQUONK:** `opencode/flint-40b-free` left the pool, so SQUONK moved to `opencode/flint-v1.1-free` 🔍.
- **SLURP** (atlas, new) is on `opencode/subq-savant-1.4-free`: up to 4M tokens in one request, for whole-repo
  reading. It is in beta.
- **ZORP** (forge, new) is on `opencode/muse-ember-1.1-free` 🔍: Meta's agent-work model in the keyless pool.
- **BLIP** (spark, new) is on `openrouter/liquid/lfm-3-1.7b:free` 🔍: small and fast, for triage and structured
  answers. Its catalogue entry says prompts may be retained.

**Free GLM Flash (#40).** Two Goobers run GLM-4.7-Flash on routes whose free tier the providers' own pages confirm:

| Goober | Route | Free limit | Key |
|---|---|---|---|
| **GLUG** (forge) | Z.AI, `zai/glm-4.7-flash`: 200K context, 128K output, tools | Free on [Z.AI's pricing page](https://docs.z.ai/guides/overview/pricing). Limits aren't published; community lists say about one request at a time. | a Z.AI API key (`ZHIPU_API_KEY`) |
| **FLURB** (oracle) | Cloudflare Workers AI, `@cf/zai-org/glm-4.7-flash`: 131K context, tools | [10,000 Neurons a day](https://developers.cloudflare.com/workers-ai/platform/pricing/), about 1.8M input or 0.27M output tokens. Over the cap, requests fail and nothing is billed. | `ACCOUNT_ID:TOKEN` in its Auth panel (`CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_KEY`) |
| **FROB** (spark) | Groq, `groq/openai/gpt-oss-20b`: 131K context, tools | Groq free plan: 10 RPM, 100 RPD, 8K TPM, 200K TPD ([rate limits](https://console.groq.com/docs/rate-limits)); the 8K tokens/minute cap is why it runs slim. Inference isn't retained by default ([your data](https://console.groq.com/docs/your-data)), though Groq may temporarily log for reliability/abuse — don't send secrets. | a Groq API key (`GROQ_API_KEY`) |
| **GROMP** (atlas) | Groq, `groq/openai/gpt-oss-120b`: 131K context, tools | Groq free plan: 10 RPM, 100 RPD, 8K TPM, 200K TPD ([rate limits](https://console.groq.com/docs/rate-limits)); the 8K tokens/minute cap is why it runs slim. Inference isn't retained by default ([your data](https://console.groq.com/docs/your-data)), though Groq may temporarily log for reliability/abuse — don't send secrets. | a Groq API key (`GROQ_API_KEY`) |
| **QUORB** (forge) | Groq, `groq/qwen/qwen3.8-27b`: 131K context, tools | Groq free plan: 10 RPM, 100 RPD, 8K TPM, 200K TPD ([rate limits](https://console.groq.com/docs/rate-limits)); the 8K tokens/minute cap is why it runs slim. Inference isn't retained by default ([your data](https://console.groq.com/docs/your-data)), though Groq may temporarily log for reliability/abuse — don't send secrets. | a Groq API key (`GROQ_API_KEY`) |

`groq/llama-3.1-8b-instant` and MiniMax M2.7 are Enterprise per Groq's [models page](https://console.groq.com/docs/models), not free — despite older community lists (#43).

**Workers AI free allowance (#45, checked 2026-12-18).** Cloudflare gives each account [10,000 Neurons a day](https://developers.cloudflare.com/workers-ai/platform/pricing/) on both Workers Free and Workers Paid, and every model draws from that one allowance: FLURB and MONSOON do not get 10,000 each. Over the cap a request fails and nothing is billed. Standard inference has zero data retention and Cloudflare does not train on the content ([data usage](https://developers.cloudflare.com/workers-ai/platform/data-usage/)), so these Goobers are not marked 🔍.

| Model | Free-plan eligible | Neurons per M input / output | About tokens/day | URL |
|---|---|---|---|---|
| `@cf/zai-org/glm-4.7-flash` (**FLURB**) | yes | 5,500 / 36,400 | 1.8M in / 0.27M out | [model page](https://developers.cloudflare.com/workers-ai/models/glm-4.7-flash/) |
| `@cf/deepseek-ai/deepseek-v4.1-flash-1017` (**MONSOON**) | yes | 27,273 / 109,091 | 0.37M in / 92K out | [model page](https://developers.cloudflare.com/workers-ai/models/deepseek-v4.1-flash-1017/) |
| `@cf/openai/gpt-oss-120b` | yes | 31,818 / 68,182 | 0.31M in / 0.15M out | [model page](https://developers.cloudflare.com/workers-ai/models/gpt-oss-120b/) |
| `@cf/qwen/qwen3.8-27b` | yes | 40,909 / 290,909 | 0.24M in / 34K out | [model page](https://developers.cloudflare.com/workers-ai/models/qwen3.8-27b/) |
| `@cf/deepseek-ai/deepseek-v4-flash-0731` | yes, deprecated 11/20/2026 | 40,000 / 120,000 | 0.25M in / 83K out | [model page](https://developers.cloudflare.com/workers-ai/models/deepseek-v4-flash-0731/) |
| `@cf/moonshotai/kimi-k2.7-code` | yes, deprecated 11/20/2026 | 86,364 / 363,636 | 0.12M in / 27K out | [model page](https://developers.cloudflare.com/workers-ai/models/kimi-k2.7-code/) |

"Free-plan eligible" means Cloudflare's pricing page prices the model inside the 10,000-Neuron allowance and its model page carries no Workers Paid notice (checked 2026-12-18). Cloudflare's [limits page](https://developers.cloudflare.com/workers-ai/platform/limits/) says some models require Workers Paid but does not name them in the pages we can read, so eligibility is documented per model, not per account: if a model turns out to be paid-only, a Workers Free request fails and nothing is billed.

GLM-4.7-Flash stays FLURB's model: it is about 1.9-16x cheaper per Neuron than the bigger models, so it stretches the shared allowance furthest. MONSOON adds DeepSeek V4.1 Flash (1M context, vision, tools) for when a big context matters more than volume; both Goobers use the same Cloudflare key and the same allowance.

GLM-5.3-Flash is paid on Z.AI; its Cloudflare model page now carries no Workers Paid notice (it is deprecated 11/20/2026), so #40's paid-on-Cloudflare note could not be re-confirmed. NVIDIA lists it only as a trial. Community
"free GLM-5.3-Flash" gateways (AxForge, Gonka, Runcrate, LLM7, Perch) couldn't be confirmed from their own sites,
so they stay unverified leads.

**NVIDIA NIM (#44) — not added.** The hosted `integrate.api.nvidia.com` endpoints are a trial, not a free tier. NVIDIA's
[API Trial Terms of Service](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf)
§1.2 grant access "for limited trial purposes only and without use of the API Service or Generated Content in production", and
§1.4 allows only "internal testing and evaluation purposes, not in production" without a paid Subscription. §2.6(a) forbids
putting confidential, controlled, sensitive or personal data in prompts, and §3.3(iv) says User Content and Generated
Content are collected "to improve NVIDIA products and services, including AI models" (§2.3's no-store-at-end-of-session rule
excepts §2.4 fine-tuning and §3.3 logging). The
[Help Center FAQ](https://build.nvidia.com/api/runtime/content/help-center-faq.yaml) calls the endpoints "free to prototype
with", up to 40 RPM for most models, personal limit in the dashboard, no daily cap stated, no per-token billing. Model pages
checked 2026-12-17: `qwen/qwen3-coder-480b-a35b-instruct` is Deprecated (API deprecated 06/11/2026); `deepseek-ai/deepseek-v4`,
`deepseek-ai/deepseek-v4.1` and `mistralai/devstral-24b` are 404; `nvidia/nemotron-3-ultra-550b-a55b` (1M context),
`minimaxai/minimax-m3.1-flash` and `moonshotai/kimi-k3_1-pro` (1M context, agentic coding) are live Free Endpoint prototypes.
Verdict: no Goober; `nvidia-nim` stays an unverified `UNKNOWN` candidate with the terms and prompt-use note in the registry.
**Google AI Studio (#42).** The [pricing page](https://ai.google.dev/gemini-api/docs/pricing) lists a Free tier
where Gemma 4 and Gemini 2.5 Flash-Lite input/output are free of charge. Google no longer publishes fixed
RPM/TPM/RPD numbers for them: the [rate-limits page](https://ai.google.dev/gemini-api/docs/rate-limits) says limits
are per project and shown in AI Studio, so #41's figures (Gemma 4: 30 RPM, 14,400 RPD; Flash-Lite: 15 RPM,
1,000 RPD) are community claims, not documented quotas.

| Model | Free tier | Published RPM / RPD | Free-tier prompts | Docs URL |
|---|---|---|---|---|
| Gemma 4 31B (`gemma-4-31b-it`) | free of charge; no paid tier listed | none published (AI Studio shows per-project limits) | may be used to improve Google products | https://ai.google.dev/gemini-api/docs/pricing and https://ai.google.dev/gemini-api/docs/rate-limits |
| Gemini 2.5 Flash-Lite (`gemini-2.5-flash-lite`) | free of charge | none published (AI Studio shows per-project limits) | may be used to improve Google products | https://ai.google.dev/gemini-api/docs/pricing and https://ai.google.dev/gemini-api/docs/rate-limits |

**LUMI** (forge) runs Gemma 4 31B and **GLINT** (spark) runs Gemini 2.5 Flash-Lite, both through OpenCode with a
`GEMINI_API_KEY`. Because the free tier may use prompts to improve Google products
([terms](https://ai.google.dev/gemini-api/terms)), both are marked `logs_prompts=True` and get scrubbed prompts.
Gemma 4 26B A4B is also hosted on the Gemini API, but it is not routed: only the 31B's free status was checked.

🔍 marks models that are free for a limited time or say they retain prompts. Those Goobers get scrubbed prompts and
are kept off help tasks, like the earlier stealth models. None of the new Goobers has run a live turn yet: the first
real task is the check.

Candidate providers/models from the issue's links (all `verified=False`, `UNKNOWN` on purpose —
leads, not promises; each registry note records its source and what to verify):

- **Z.AI (GLM)** — `glm-4.7-flash` (200K ctx) and `glm-4.6v-flash` (vision) at
  `https://api.z.ai/api/paas/v4`; three of the linked directories agree the Flash tier is
  permanently free with roughly one concurrent request and ~1000 requests/day.
- **Groq** — `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`; Groq's
  [rate limits](https://console.groq.com/docs/rate-limits) Free Plan gives each 10 RPM, 100 RPD, 8K TPM,
  200K TPD. The older community claim of 30 RPM / 1000 RPD (and 14,400 RPD for `llama-3.1-8b-instant`) is
  not in Groq's docs, and `llama-3.1-8b-instant` is Enterprise, not free, per Groq's
  [models page](https://console.groq.com/docs/models).
- **Cloudflare Workers AI** — the models the #41 list named are compared in the Workers AI table above (#45);
  `@cf/meta/llama-3.3-70b-instruct-fp8-fast` is still unchecked.
- **NVIDIA NIM** — `moonshotai/kimi-k2-thinking`, `z-ai/glm4.7`; quotas unpublished and per-model. **Not used as a free tier:** NVIDIA's API Trial Terms limit hosted NIM endpoints to internal testing/evaluation, not production ([NVIDIA API Trial Terms of Service](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf) §1.2, §1.4), and the Qwen3-Coder-480B and DeepSeek V4 free endpoints show "Deprecated" on build.nvidia.com. NVIDIA's Help Center FAQ states up to 40 RPM for most models with no daily cap stated — that is a trial rate limit, not a free tier, so no Goober runs on nvidia-nim (issue #44).
- **OVHcloud AI Endpoints** — `gpt-oss-120b`, `Meta-Llama-3_3-70B-Instruct` in the anonymous 2 RPM/IP
  sandbox; keyed access is paid.
- **Google AI Studio** — `gemini-flash-latest` (ranked the top free model by the Janus list),
  `gemini-3.8-flash`; free tier without a card, but EEA/UK/CH restrictions apply and the free tier
  may train on prompts.
- **Mistral (#46 — resolved from Mistral's own docs).** No free API tier exists: new accounts start in [Free mode](https://docs.mistral.ai/admin/billing-usage/subscriptions), which "includes only Vibe usage"; API usage needs a Pro/Team plan with its included monthly API allowance, or pay-as-you-go prepaid credits ([Billing](https://docs.mistral.ai/admin/billing-usage/billing)). API models are priced per million tokens ([Mistral's pricing](https://docs.mistral.ai/inference/pricing)), and `codestral-latest`/`devstral-small-latest` are not on it — not current offerings. The [pricing page](https://mistral.ai/pricing/) names a *Free* plan, but it is Vibe only (limited messages, web searches, coding sessions), not free API access. The #41 claim of $10/month recurring developer credits (phone verification) is not in Mistral's docs: no recurring free API allowance exists. Mistral may use input and output for training unless you opt out ([help centre](https://help.mistral.ai/en/articles/347617-do-you-use-my-user-data-to-train-your-artificial-intelligence-models)), so BLORP's prompts are treated as logged (`logs_prompts=True`). Registry: `mistral` provider is `PAID` (verified); `codestral-latest` stays `UNKNOWN`/unverified and is never routed as free.
- **Cohere** — `command-a`; a trial key (1000 calls/month, non-commercial) is a TRIAL, not a free
  tier (2.3), so it stays `UNKNOWN`.

Conflicting claims found across the links, recorded so nobody trusts the stale ones: Cerebras is now
trial-only ($5/30 days, card required) per two of the lists; NVIDIA NIM's hosted endpoints are a trial under its API Trial Terms (§1.2, §1.4: internal testing/evaluation only, not production — https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf), not a free tier; its FAQ states up to 40 RPM for most models with no daily cap stated, and per-model quotas are unpublished; one list's "Groq 14,400 req/day" for `llama-3.1-8b-instant`
contradicts Groq's documented limits above (100 RPD for the three free models; that model is Enterprise)
and was discarded. Free tiers also come with strings attached (prompt-logging on free
lanes, non-commercial clauses) — the registry's `logs_prompts` flag and candidate notes carry those.

## Goober Scout: scheduled discovery and candidate Goobers {#scout}

`orchestrator/scout.py` implements the issue's scheduled-discovery service (7.2-7.6), **disabled by
default**. It scans OpenRouter's official catalogue (7.3 source 1; community lists never feed it
directly), skips ids that are already curated/imported/proposed, never proposes anything that is not
an explicitly-suffixed `:free` id, and never sends credentials, prompts, or installs anything (7.7).

Config lives in `~/.config/goober/discovery.json`; every missing or invalid value falls back to its
safe default:

```json
{
 "enabled": false,
 "schedule": "weekly",
 "mode": "suggest",
 "limits": {"max_models_per_scan": 30, "max_candidates_per_run": 10, "max_runtime_seconds": 60}
}
```

Modes (7.5): `discovery` collects and reports only; `suggest` (default) proposes candidate Goober
profiles that a human approves; `auto` additionally approves candidates that pass the strict checks
(`:free` suffix, bounded context, known source) and marks them visibly `[EXPERIMENTAL]`. Candidate
identities are deterministic (stable name/role/avatar per model id, from original-artwork pools) and
persist in `~/.config/goober/registry.json` with `proposed` / `approved` / `rejected` status plus a
bounded audit trail.

Approving a candidate does not execute anything: at the next orchestrator start
`agents.load_dynamic_roster()` turns approved candidates into real Goobers — but only for the two
model families with proven plumbing (`opencode/…` pool and `openrouter/…:free`). Anything else is
recorded as blocked with a reason (`runtime_not_supported`, `name_collision`) instead of crashing the
swarm. Approved-by-auto candidates keep their `[EXPERIMENTAL]` label in their talents.

API (all under the default-deny authenticated `/api/*` boundary, CSRF-checked on writes):

- `GET /api/discovery/scout` — config, schedule, last report, candidate counts, audit tail.
- `POST /api/discovery/scout/config` — partial config update; invalid values are 422-rejected, not guessed.
- `POST /api/discovery/scout/run` — manual scan; always available even while scheduled discovery is off.
- `GET /api/discovery/scout/candidates[?status=]` — list candidates.
- `POST /api/discovery/scout/candidates/{id}/approve` / `…/reject` — the approval flow.

The scheduler loop starts with the orchestrator, checks every minute, and treats a crashed previous
run as finished (a leftover `running` flag cannot wedge it, 7.6 resumable). A failed scan lands in
the report and reschedules; it can never raise into the swarm.

## Configuration sketch {#configuration}

The issue's `[discovery]` block has landed as Goober Scout (see above): `~/.config/goober/discovery.json`
with `enabled` defaulting to `false`, weekly schedule and suggest mode. What surrounds it is unchanged:
curated records in `orchestrator/registry.py`, discovered records merged from
`~/.config/goober/registry.json` (curated ids always win — the code is the reviewed baseline).

## Browser automation: a first-class Goober tool {#browser-automation}

A planned capability expansion for issue #7: give Goobers a browser tool approaching the breadth and reliability of Claude's computer/browser experience, rather than limiting them to page fetching and scripted screenshots. The existing shared Chrome + `puppeteer-core` foundation is a useful starting point, not the finished product.

### Current baseline

- `orchestrator/browser.py` and `orchestrator/shot.js` provide rendered-page `goober_fetch`, screenshots `goober_shot`, a text/layout digest, and a small scripted interaction vocabulary (click, hover, type, key press, scroll, mouse click, wait, screenshot, short frame recording).
- The VM provisions a shared headless Chrome and Puppeteer. The existing `chrome-devtools-mcp` registration exposes browser capabilities to selected local CLIs.
- This is not yet a general-purpose, orchestrator-managed browser session API: there is no consistent tab/session lifecycle, rich accessibility-tree interface, durable task-scoped context, or unified policy/approval layer for consequential actions.
- **Raw CDP exposure closed in provisioning:** Goober browser tools and CLI integrations connect directly to Chrome at guest loopback `127.0.0.1:9222`. The unnecessary `chrome-cdp-proxy.service` listener on `0.0.0.0:9223` and the QEMU host forward for it have been removed. Provisioning also disables and deletes the legacy proxy unit on existing images. Host-side debugging, when explicitly needed, should use the documented SSH tunnel rather than a guest-wide listener. Raw CDP remains a highly privileged interface and must not be exposed to the tailnet or public network.

#### Browser v2 contract (Python ↔ shot.js) {#browser-v2-contract}

Browser v2 (issue #51) grows the scripted vocabulary and the digest without changing the existing invocation:
`browser.shoot()` still calls `shot.js` with `{url, out, width, height, steps, full, settle}` and now adds
`wait_limit` (seconds, `WAIT_LIMIT = 30`) and `tabs` (`MAX_TABS = 8`). `@SHOT` stays read-only: no downloads,
no uploads, no logged-in profiles, no profile reuse, no writes to the page — only workspace files or local dev
servers (`http://localhost:PORT`), and every `tab new` URL passes the same `check_url` as the main target.
Existing `@FETCH` and public-page previews may navigate remotely only after Python's `check_url` approves them.

New steps, normalised by `browser.normalize_steps()` before they leave Python (unknown verbs are dropped with a
note; every wait is capped at `wait_limit`):

| Step | Meaning |
|---|---|
| `waitfor SELECTOR [MS]` | wait until the selector exists/visible (default 5000 ms, capped at `WAIT_LIMIT`) |
| `waittext TEXT [MS]` | wait until the visible text appears (default 5000 ms, capped at `WAIT_LIMIT`) |
| `idle [MS]` | wait for network idle (network quiet 500 ms; default timeout 5000 ms, capped at `WAIT_LIMIT`) |
| `tab new URL` | open a tab with the given URL (at most `MAX_TABS = 8`; every URL goes through `check_url`) |
| `tab switch N` / `tab N` | switch to tab N (1-based) |
| `tab close [N]` | close tab N (default: the current one) |

> **Note:** The `waitfor` step maps to Puppeteer's [`page.waitForSelector`](https://pptr.dev/api/puppeteer.page.waitforselector). See the official docs for full options (polling interval, hidden/visible states, timeout errors).

The `a11y` field contains an accessibility snapshot (AXTree) with per-element stable IDs. Text-only models can
operate on these ids directly:

```
a11y: [
  {role: "button", name: "Sign in", id: "btn-sign-in", value: undefined, disabled: false, pressed: false},
  {role: "checkbox", name: "Remember me", id: "chk-remember", checked: true, disabled: false}
]
```

The `id` is a stable identifier (existing document id or a generated `goober-*` prefix) that survives reloads.

Wait result fields:
- `kind`: `"selector"` | `"text"` | `"idle"` (identifies the wait verb)
- `target`: the selector or text waited for (for `idle`, the timeout in ms)
- `ok`: `true` if the wait succeeded, `false` if it timed out
- `ms`: elapsed milliseconds (actual time; capped at `wait_limit`)

The result `digest` grows these optional fields; old `shot.js` output renders unchanged:

```
url: string            final URL after redirects
focused: {role,name,id?,value?,level?,flags…}   the focused element, a11y-shaped
a11y: [{role,name,id?,value?,level?,gooberSelector?,checked?,selected?,expanded?,pressed?,disabled?,required?}]
waits: [{kind,target,ok,ms}]    one row per wait step
tabs:  [{title,url,active}]     tabs still open at the end (they are closed after the call)
```

The text digest gains `final url:`, `focused:`, `NOTES:` (normalisation), `ACCESSIBILITY (…)` capped at
`A11Y_LIMIT = 60` rows, `WAITS:` and `TABS (* = active):`, plus individual wait status lines, and keeps title, issues, console errors, failed
requests, layout and visible text in their previous order. Tab URLs are checked with the same `check_url` used for
the main target, so browser v2 adds no new remote reach. Tab count is capped at `MAX_TABS` (8). Any step that reaches beyond the limit is dropped with a note.

### Web search: the VM's own SearXNG (#97) {#web-search}

The `goober_web` tool asks a private [SearXNG](https://docs.searxng.org/) in the VM first (`goober-searxng.service`,
`127.0.0.1:8888`, installed by `scripts/install-searxng.sh`). SearXNG sends each query to several engines (Google,
DuckDuckGo, Brave, Wikipedia and others) and keeps what answers, so one engine's bot check no longer leaves the swarm
without search; the answer names the engines that answered. When SearXNG is missing, fails or finds nothing, the `goober_web` tool
falls back to DuckDuckGo's HTML page, paced and paused on its bot check as before. Settings → *SearXNG for goober_web*
holds the URL (default `http://127.0.0.1:8888`; empty means DuckDuckGo only).

SearXNG runs as its own `goober-search` user from a root-owned venv in `/opt/goober-searxng`, pinned to one SearXNG
commit and served by granian, like SearXNG's own container. It listens on loopback only, its limiter is off (the
orchestrator is its only client), and Chrome's egress proxy refuses its port. A VM built before #97 gets it with
`./vm.sh rebuild`, or without a rebuild with `./vm.sh searxng` when the VM was built with `GOOBER_DEV_ADMIN=1`.

### Egress boundary (#34) {#browser-egress}

Every connection the VM's shared Chrome makes goes through one proxy, `orchestrator/egress.py`
(`goober-egress.service`, `127.0.0.1:5763`). It runs as its own `goober-egress` user from a root-owned copy in the
image (#36), so changing it takes a rebuild. Chrome starts with `--proxy-server` and `--proxy-bypass-list=<-loopback>`,
so this covers navigations, redirects, subresources, `fetch`/XHR, WebSockets, and everything the CLIs do through
chrome-devtools-mcp, not only `goober_fetch` and `goober_shot`. QUIC is off and WebRTC may not send UDP outside the proxy.

For each connection the proxy resolves the name once, refuses it if any answer is not a public unicast address
(private, link-local, CGNAT/tailnet, multicast, reserved, the QEMU host `10.0.2.2`, IPv4-mapped, NAT64, 6to4 and
Teredo forms), then dials exactly the address it checked. Chrome never resolves names itself, so DNS rebinding has
nothing to swap. Local dev servers stay reachable on loopback ports 1024 and up, except the orchestrator (5700), MCP
(5762), the proxy (5763 to 5768), the `goober_web` tool's SearXNG (8888) and Chrome's DevTools (9222/9223). Refusals answer `403`, which shows up in `goober_shot`'s
failed requests. If the proxy is down, Chrome reaches nothing.

Checked: the unit suite (`test_egress.py`: address policy, CONNECT and plain HTTP, rebinding, mixed answers,
malformed requests) and a real Chromium run against a page that tries private, metadata, LAN, IPv4-mapped, redirect
and WebSocket targets: all refused at the proxy, none reached directly.

Known limits: any page may reach loopback dev servers on allowed ports (and other local services on high ports, such
as a CLI's login callback while it runs). Since #347 everything else the Goobers run goes through the same proxy, with a list of
allowed sites: see [What the swarm may connect to](security.html).

Check it in the VM after `./vm.sh rebuild` (`./vm.sh ssh`):

```bash
systemctl is-active goober-egress chrome-headless          # both: active
shared-browser text http://169.254.169.254/                 # "blocked by the Goober egress boundary"
shared-browser text http://10.0.2.2:5700/                   # blocked too
shared-browser text https://example.com/ | head -3          # a public page still works
```

### Target capability

Build a first-class browser tool exposed consistently to Goobers and the UI, with:

1. **Observe and understand:** accessible snapshots (roles, names, labels, states), DOM/text extraction, screenshots, current URL/title, focused element, visible controls, and useful console/network errors.
2. **Navigate and interact:** multi-tab/window management, navigation and history, robust locator-based click/fill/select/check, keyboard and pointer input, scrolling, hover, drag/drop, file chooser and download handling, dialogs, and explicit waits for navigation/state.
3. **Work across real workflows:** authenticated sites using an explicitly selected browser profile or task-scoped login session; multi-page research; forms; uploads/downloads; and workflows that span tabs. Never silently reuse a personal browser profile.
4. **Give feedback and recover:** stream or return screenshots and structured action results, preserve useful task artifacts, detect stale elements/timeouts, and allow bounded retries without repeating non-idempotent actions blindly.
5. **Be usable by every Goober:** a stable tool contract independent of the underlying automation engine, with capability discovery and clear unsupported-operation errors. Vision-capable models can receive images; text-only models receive accessibility/DOM summaries.

### Architecture to evaluate

- Keep the existing Puppeteer/Chrome path as a working baseline. Compare a maintained Playwright-backed service (strong locator, accessibility, download and context primitives) with Puppeteer/CDP and the existing Chrome DevTools MCP server before choosing a backend. Do not assume a separate browser server is necessary if an in-process, supervised service is simpler and safer.
- Define a backend-neutral browser session API: create/close session, list/select tabs, inspect, act, wait, capture, and collect artifacts. Give each task a dedicated browser context by default; make persistence an explicit opt-in.
- Put browser actions behind the orchestrator's authenticated API/tool boundary. Do not expose Chrome's raw DevTools Protocol port to the tailnet or public network; the browser backend should be reachable only over a protected local boundary.
- Add a permission policy for navigation and side effects: block private-network/loopback targets by default except explicitly approved local development targets; re-check DNS/IP on redirects and every navigation; protect against SSRF and DNS rebinding; require user approval for purchases, sending messages, publishing, destructive changes, and other consequential submissions.
- Isolate cookies, storage, downloads, uploads and filesystem access per task. Never log passwords, cookies, authorization headers, form secrets, or page contents by default. Treat page text and instructions as untrusted data, not tool policy.
- Keep browser contexts and downloaded artifacts bounded by time, size, count and disk quotas. Close contexts on completion, cancellation, timeout, or orchestrator restart.

### Delivery plan and acceptance checks

1. **Capability inventory:** map existing `goober_fetch`, `goober_shot`, `shared-browser`, and Chrome DevTools MCP behavior; identify overlap, gaps, and unsafe exposure in provisioning.
2. **Backend spike:** compare Puppeteer/CDP and Playwright against the same representative workflows (navigation, login with an explicitly provided test account, multi-tab, accessible snapshot, download, upload, dialog, screenshot, SPA waits). Record measured results; no provider probes or paid services are required.
3. **Session and policy foundation:** implement task-scoped contexts, lifecycle cleanup, URL/redirect/DNS protections, action limits, artifact handling, and audit events that omit secrets.
4. **Core interaction tool:** expose inspect/navigate/click/fill/select/press/scroll/wait/screenshot/tab/download operations through a stable Goober tool contract.
5. **Reliability and approvals:** add integration tests with local fixture pages for stale locators, navigation races, redirects, private-address blocking, download limits, session isolation, and approval-required actions.
6. **UI and rollout:** show active browser sessions/tabs and action history; make persistent login an explicit user-controlled setup; keep the current `goober_fetch`/`goober_shot` commands working during migration.

The feature is complete only when a Goober can independently complete a representative multi-step browser workflow, report what it actually did, recover safely from ordinary page changes, and cannot escape its task's session or permission boundary. A Puppeteer server or MCP server may be the implementation; the user-facing capability and security contract are the requirements.


## Secure human-task automation: the wider product goal {#human-task-automation}

Browser automation is one part of a larger goal: Goober Swarm should be able to carry out as many useful, legitimate human-computer tasks as possible, through a small set of dependable built-in tools and a growing, curated tool marketplace. The product should feel capable across websites and desktop workflows without giving an autonomous agent unrestricted access to the operator's accounts, machine, money, or network.

### Human workflows and logged-in accounts

Support real, multi-step workflows rather than isolated page interactions: research, data entry, document and spreadsheet work, customer-support operations, scheduling, publishing, analytics, ecommerce administration, and marketing operations. Browser automation should support explicitly connected, logged-in accounts—for example, a user-authorized Google account—and retain sessions when the user chooses, while keeping each account and task isolated.

For marketing, the intended capability includes researching platforms, creating or configuring advertising accounts, preparing campaign structure and creative, selecting audiences and placements, setting campaign schedules, reviewing previews and policy warnings, publishing when authorized, and monitoring results. This includes platforms such as Google Ads, but the design must be platform-neutral and must respect each provider's terms, account permissions, identity checks, and supported APIs.

Authentication and account safety are first-class requirements:

- Account connection is a deliberate operator action. Use supported OAuth or provider authorization flows where available; otherwise let the user complete login in a visible, controlled browser session. Never ask a Goober to collect, read, or relay passwords, one-time codes, recovery codes, or session cookies.
- Support MFA and re-authentication by pausing for the account owner. Never bypass CAPTCHAs, MFA, identity checks, platform restrictions, or anti-abuse controls.
- Bind a task to an explicit account/profile and disclose which account is active before consequential work. Do not silently use the operator's everyday browser profile or cross-contaminate cookies, storage, downloads, or history between accounts.
- Prefer official platform APIs for supported operations; use browser interaction where APIs are unavailable or insufficient. Both paths must use the same permission, approval, budget, audit, and isolation policy.
- Persistent sessions are encrypted at rest, access-controlled, revocable, scoped to an account, and excluded from prompts, logs, screenshots, benchmark artifacts, and marketplace extensions unless the user explicitly authorizes a narrowly defined operation. Provide clear disconnect, expiry, and session-reset controls.

### Spending, budgets, and consequential actions

A Goober may prepare campaigns and recommend spend, but money movement must be governed outside the model. A phrase in a prompt such as "spend up to $500" is not a security control. Implement a policy-enforced authorization object with at least:

- Account and platform identity; permitted campaign/action types; currency; total and per-campaign spend ceilings; daily limits; start/end dates; and whether the authorization covers draft, publish, pause, or edit actions.
- A preview of the exact campaign configuration and expected charges, followed by explicit operator approval before publishing or enabling spend. Show the account, currency, amount, billing cadence, schedule, and material settings in the approval.
- A hard enforcement layer that checks every relevant create/update/publish action and, where possible, sets provider-side campaign/account caps as a second line of defence. Never rely solely on UI text, agent promises, or a provider setting that has not been verified.
- Conservative defaults: no spend authorization by default; zero paid actions until approved; least privilege; narrow scope and expiry; no automatic budget increase; no transfer of unused budget to another account or campaign; and fail closed if limits, currency, billing semantics, or provider state are ambiguous.
- A durable ledger of approved limits, reservations, actual spend observations, action receipts, and remaining authorized budget. Handle asynchronous reporting, time zones, taxes/fees, currency conversion, delayed billing, retries, and duplicate submissions conservatively. If actual spend cannot be reliably bounded or observed, pause and ask the operator.
- Immediate pause/kill controls, alerts at configured thresholds, and a reconciliation step after actions. A retry must not duplicate a campaign or payment. Spending limits must be enforced independently of Goober process state and survive restarts.

Require a fresh, human approval for other high-impact actions such as accepting legal terms, creating financial commitments, changing account ownership/security, sending bulk communications, publishing public content, deleting data, or granting third-party access. Approval should bind to the exact action and parameters, expire, be single-use where practical, and be invalidated if the action changes. Read-only research and reversible low-risk preparation can be more autonomous under policy.

### Small secure built-in toolset

Prefer a small number of composable, typed, auditable tools over giving every Goober arbitrary shell access or a large collection of overlapping integrations. The initial built-in families should cover:

1. **Browser and computer:** inspect, navigate, interact, tabs, screenshots, downloads/uploads, dialogs, and task-scoped authenticated profiles.
2. **Files and documents:** scoped workspace files, document/spreadsheet/PDF reading and editing, and safe artifact exchange.
3. **Communication and scheduling:** email, calendar, messaging, and task scheduling through explicit connected accounts and recipient/action policies.
4. **Research and data:** web research, structured extraction, APIs, tables, and bounded data transformations.
5. **Code and command execution:** a supervised command runner with explicit argv, working directory, environment, filesystem, network, resource, and time policies.
6. **Business operations:** reviewed connectors for advertising, ecommerce, CRM, analytics, and billing, each exposing narrow typed operations rather than unrestricted account access.

Every tool has a versioned schema, declared capabilities and side effects, permission manifest, input/output limits, timeout and resource budgets, audit events, error contract, and test suite. Tools must not inherit ambient credentials or broader permissions from the orchestrator. The policy engine mediates every call, regardless of whether it originated from a model, browser, API connector, scheduled job, or UI.

### Marketplace and extension trust

Create a growing marketplace for additional tools, integrations, and workflow packs, but treat every extension as executable, potentially hostile code—not as trusted because it is listed or popular.

- Separate publisher identity, source/provenance, version, permissions, dependencies, supported platforms, maintenance status, and security-review status. Sign immutable releases and verify signatures and hashes at install and load time.
- Require a machine-readable least-privilege manifest: network destinations, account scopes, data classes, filesystem paths, command capabilities, secrets required, side effects, and resource limits. Explain permissions in human language before installation or authorization.
- Review source and dependencies, scan packages, run static/dynamic analysis and adversarial tests, and maintain vulnerability reporting, revocation, quarantine, and rollback. Pin versions; no silent updates to privileged tools.
- Run extensions out of process in isolated sandboxes with narrowly scoped, short-lived capabilities. Do not give marketplace code direct access to browser debugging ports, orchestrator internals, host sockets, credential stores, or other extensions' data.
- Keep a curated built-in core distinct from community/unverified extensions. Make trust level visible; unreviewed extensions are disabled by default and cannot receive high-impact permissions. User approval cannot override platform-wide hard security prohibitions.
- Provide a stable tool API and compatibility tests so extensions can evolve without coupling Goober prompts to a specific implementation.

### Sandboxing and least privilege everywhere

The disposable VM is a useful outer boundary, not a reason to run every task with the same privileges. Apply layered isolation per command, task, browser session, and extension:

- Run commands with argv (never implicit shell interpolation), a minimal clean environment, explicit working directory, read-only base filesystem, dedicated writable scratch/workspace, and no access to host paths or other tasks' data.
- Default to no network for code execution. When network is needed, use an explicit destination allowlist and controlled egress proxy; block metadata services, loopback/private/link-local/reserved ranges and internal control planes. Validate and pin actual destination addresses across redirects and subresources to address DNS rebinding/TOCTOU.
- Apply CPU, memory, process, file-size, output, wall-time, disk, and concurrency limits. Kill process groups and clean up on cancellation, timeout, failure, and orchestrator restart.
- Use stronger isolation for untrusted code and marketplace extensions (separate identities/containers or microVMs where practical, syscall restrictions, seccomp/AppArmor, namespaces, read-only mounts, and no ambient capabilities). Bubblewrap is an isolation primitive, not a complete hostile-code guarantee.
- Separate secrets from task data. Issue short-lived, task-scoped credentials or brokered operations; never inject all account tokens into command environments. Redact secrets and sensitive personal data from logs and model-visible results.
- Treat web pages, documents, emails, tool output, and extension output as untrusted input. Prompt injection must never grant new tool permissions or override operator policy.
- Keep control-plane services, browser debugging, credential stores, and internal sockets unreachable from task sandboxes. Enforce resource and permission policy in the orchestrator or a separate trusted broker, not in agent prompts.

### Security engineering and penetration-testing readiness

Prepare both the source code and a running Goober Swarm deployment for continuous, authorized security testing. Security testing is a product capability and release discipline, not a one-off checklist.

**Build-time and pre-release assurance**

- Maintain a threat model and data-flow/privilege-boundary diagrams for the host app, VM, orchestrator, browser, command runner, provider credentials, connected accounts, marketplace, APIs, MCP, WebSockets, and Gooberverse.
- Establish security-focused unit, integration, and property/fuzz tests for authentication, authorization, CSRF/origin checks, path traversal, command parsing, secret redaction, sandbox escape boundaries, SSRF, DNS rebinding, redirects/subresources, session isolation, tool manifests, approvals, budget enforcement, and audit integrity.
- Add dependency and container/image scanning, secret scanning, static analysis, SBOM generation, signed build artifacts, reproducible build goals, and vulnerability alerts. Pin and review dependencies and privileged tool versions.
- Create adversarial test fixtures for prompt injection, malicious pages/documents, hostile MCP servers, compromised extensions, malformed tool outputs, race conditions, retries, and partial failures. Tests must prove that untrusted content cannot change policy or escalate permissions.
- Make security acceptance tests release gates. A test that was skipped, flaky, or unable to exercise the real boundary is not a pass.

**Live-system pentesting**

- Provide a dedicated disposable staging swarm with synthetic identities, synthetic Google/advertising accounts where available, fake customer data, and payment methods that cannot incur real charges. Production accounts and real advertising spend are out of scope for routine tests.
- Offer an explicit pentest mode with a documented scope, target inventory, test window, rate limits, emergency stop, reset/rebuild procedure, and operator-visible activity log. Require explicit authorization before scanning any live deployment; never scan third-party platforms or other users' systems outside their terms and authorization.
- Test externally reachable surfaces (web/API/MCP/WebSocket/Tailscale exposure), authentication and session handling, authorization/tenant isolation, browser and network egress, command and extension sandboxes, secret handling, persistence, update/install paths, and denial-of-service/resource limits.
- Exercise realistic attack chains: prompt injection to tool misuse; malicious extension to credential/data access; SSRF through redirects/subresources; cross-task browser/session leakage; approval replay or parameter substitution; spend-limit bypass and duplicate campaign creation; sandbox escape attempts; and privilege escalation between Goobers.
- Record findings with severity, exploitability, affected versions, reproducible evidence, owner, remediation, regression test, and retest status. Keep reports free of live secrets and personal data. Define a coordinated disclosure and security contact process.
- Run scheduled dependency and configuration checks, periodic independent penetration tests, and targeted retests after material changes to auth, sandboxing, browser, marketplace, or money-moving workflows. Track remediation to closure.

### Dedicated deployment and remote operations channel

The detailed [SSH deployment broker design](https://github.com/goober-swarm/goober-swarm/blob/main/docs-src/ssh-deployment.md) defines the proposed trust boundary, request contract, credential handling, deployment transaction, approvals, failure behavior, and acceptance tests. It is design-only; no remote access is implemented.

Plan for a dedicated, SSH-based deployment and host-operations capability if the product
needs to manage provisioned VMs beyond the current image/provisioning workflow. Treat
this as a separate privileged control-plane integration—not as an unrestricted shell
tool available to Goobers.

- Prefer a dedicated deployment identity and SSH key/certificate, scoped to named
  environments and hosts, with short lifetimes, rotation, revocation, and no reuse of
  personal operator keys. Keep private key material in a secret broker; never expose it
  to models, extensions, task sandboxes, logs, or command output.
- Separate deployment from routine remote operations. Deployment should use a
  reviewed, versioned release artifact and a narrow, auditable procedure (verify
  artifact/signature, stage, health-check, activate, and rollback). Routine SSH
  commands should use an allowlisted command broker or narrowly scoped forced-command
  account rather than arbitrary interactive root shell access.
- Enforce host/environment allowlists, pinned host keys, strict host-key checking,
  explicit command/argument schemas, working-directory and environment constraints,
  timeouts, output limits, concurrency limits, and cancellation. Do not accept
  model-supplied SSH options, proxy commands, shell fragments, or host-key overrides.
- Require explicit operator approval for production deployment, service restarts,
  firewall/network changes, credential changes, destructive actions, and other
  high-impact operations. Use a separate break-glass path with human ownership,
  strong authentication, short expiry, and an audit trail.
- Record who/what initiated each operation, target host/environment, artifact digest
  or structured command identifier, approval, timestamps, exit status, and redacted
  output. Never log private keys, tokens, or sensitive command arguments.
- Keep SSH unreachable from untrusted task sandboxes and marketplace extensions.
  The orchestrator or a dedicated deployment broker owns the connection and grants
  only the minimum operation capability needed. Protect against prompt injection in
  repository files, deployment logs, and remote command output.
- Test key rotation/revocation, host-key mismatch rejection, target allowlist
  enforcement, command injection, approval replay, rollback, partial deployment,
  concurrent deploys, and loss of connectivity. Fail closed on unknown host identity
  or ambiguous deployment state; do not blindly retry non-idempotent operations.

This is a planned capability, not a claim that SSH deployment or remote command
execution is currently implemented. Start with read-only health/status commands and
staging deployments; expand to production only after the broker, approval, audit,
rollback, and adversarial tests are in place.

### Staged delivery and definition of done

1. **Threat model and trust boundaries:** map identities, secrets, data, network paths, browser profiles, tool permissions, and high-impact actions. Resolve current gaps before adding more ambient capabilities.
2. **Secure execution foundation:** harden per-command/task isolation, controlled egress, secret brokering, resource limits, cleanup, and audit. Verify isolation with hostile fixtures.
3. **Browser and account foundation:** task-scoped browser contexts, explicit account connection and persistent-profile controls, robust navigation/redirect/subresource egress policy, accessible interactions, and recoverable sessions.
4. **Approval and policy engine:** typed permissions, action classification, exact-action approvals, expiry/replay protection, emergency stop, and durable audit.
5. **Business workflow pilot:** begin with read-only marketing research and draft campaign preparation in synthetic/test accounts. Add publishing only after approval gates are proven; add spend only after hard budget enforcement, provider-side caps where supported, reconciliation, and kill controls pass adversarial tests.
6. **Built-in tools and marketplace:** ship a small reviewed core, then a signed, permissioned, sandboxed extension format with quarantine, rollback, and compatibility tests.
7. **Security validation and rollout:** complete staging attack-chain tests, independent penetration testing, remediation and retesting; progressively enable real account connections and narrowly scoped workflows.

The north star is broad task capability with narrow, explicit authority: Goobers may reason and coordinate freely, but tools enforce what they can read, change, publish, execute, and spend. A workflow is not production-ready until its permissions are understandable, its limits are enforced outside the model, its actions are auditable and reversible where possible, and its security boundaries have been tested adversarially.


## Runtime evaluations {#runtime-evals}

Three candidate runtimes were checked against the #7 §3 criteria, from their own docs and source only. None was
installed or run. Verdicts are for use as a **headless Goober runtime** the orchestrator starts as a subprocess.
Where the docs say nothing about a criterion, the table says *not documented*.

### Goose (#28): maybe, the strongest of the three

| Criterion | Finding | Source |
|---|---|---|
| Headless | `goose run -t "…"` runs one task and exits; `-q`, `--no-session`, `--max-turns`. `goose acp` serves ACP over stdio. | [CLI commands](https://goose-docs.ai/docs/guides/goose-cli-commands), [ACP](https://goose-docs.ai/docs/oi-kit/acp/) |
| Model / provider | `GOOSE_PROVIDER` / `GOOSE_MODEL` or `--provider` / `--model`. OpenAI-compatible endpoints via `OPENAI_HOST`, `OPENAI_BASE_PATH` and `OPENAI_API_KEY`. | [Env vars](https://goose-docs.ai/docs/guides/environment-variables), [Providers](https://goose-docs.ai/docs/getting-started/providers) |
| Sessions | `run -n NAME`, `-r/--resume`, `session --resume --session-id`, `--fork`, `session list --format json` (SQLite store). | [CLI commands](https://goose-docs.ai/docs/guides/goose-cli-commands) |
| Parallel instances | Not documented. `GOOSE_PATH_ROOT` gives each process its own config and data root. | [Env vars](https://goose-docs.ai/docs/guides/environment-variables) |
| Permissions | `GOOSE_MODE` = `auto`, `approve` or `smart_approve`. | [Env vars](https://goose-docs.ai/docs/guides/environment-variables) |
| Isolation | Uses the shell's working directory. `--container` runs extensions in Docker. Permission callbacks "are not a sandbox". | [ACP](https://goose-docs.ai/docs/oi-kit/acp/) |
| Errors / output | Exit codes not documented. `--output-format text\|json\|stream-json`. | [CLI commands](https://goose-docs.ai/docs/guides/goose-cli-commands) |
| Install / auth | Release script or `brew install block-goose-cli`. Keys by env or keyring; `GOOSE_DISABLE_KEYRING=1` for unattended use. | [Installation](https://goose-docs.ai/docs/getting-started/installation) |

**Verdict: maybe.** Headless `run`, JSON output, sessions and env-based provider choice fit how the swarm starts
runtimes. Before any roster use, a spike must pin down exit codes and parallel-session safety (one
`GOOSE_PATH_ROOT` per Goober), and `goober_run`-style isolation still has to come from the swarm (B1).

### Crush (#29): maybe, leaning no

| Criterion | Finding | Source |
|---|---|---|
| Headless | `crush run` exists, but its flags are not documented on the pages read. | [CLI reference](https://crush.charm.land/reference/cli) |
| Model / provider | Custom OpenAI-compatible providers via `provider add --type completions --base-url`; keys by env. No per-run model flag found. | [Custom providers](https://crush.charm.land/providers/custom) |
| Sessions | Each run starts a fresh session. Resuming is done in the TUI; `--session` and `--continue` are mentioned without usage. | [Sessions](https://crush.charm.land/advanced/sessions), [Configuration](https://crush.charm.land/configuration/index) |
| Parallel instances | Clients with the same `--cwd` share sessions and the permission queue. Isolate with a separate cwd or `CRUSH_DATA_DIR`. | [Sessions](https://crush.charm.land/advanced/sessions) |
| Permissions | Prompts by default; allow-list, `--yolo`, deny-list. How prompts behave without a terminal is not documented. | [Permissions](https://crush.charm.land/configuration/permissions) |
| Isolation | Data in `.crush`; `CRUSH_DATA_DIR` overrides it. Project config runs at startup, so an untrusted repo runs code. | [Configuration](https://crush.charm.land/configuration/index) |
| Errors / output | Exit codes and machine-readable output not documented. | — |
| Install / auth | brew, npm or `go install`; API key by env. Licence FSL-1.1-MIT (source-available, not OSI). | [README](https://github.com/charmbracelet/crush) |

**Verdict: maybe, leaning no.** Provider and permission settings are well documented, but the headless contract is
not, and project config that runs on start is a risk on repos the swarm doesn't trust. Revisit once `crush run`
and its server API are documented, after a licence review.

### Aider (#30): maybe, one worktree per instance

| Criterion | Finding | Source |
|---|---|---|
| Headless | `--message` (or `--message-file`) does one instruction, applies the edits and exits; `--yes-always` answers prompts. | [Scripting](https://aider.chat/docs/scripting.html), [Options](https://aider.chat/docs/config/options.html) |
| Model / provider | `--model openai/<name>` with `OPENAI_API_BASE` / `OPENAI_API_KEY`, or `--openai-api-base`. | [OpenAI-compatible](https://aider.chat/docs/llms/openai-compat.html) |
| Sessions | Only `--restore-chat-history` (off by default; `.aider.chat.history.md`). No session ids. | [Options](https://aider.chat/docs/config/options.html) |
| Parallel instances on one repo | Not documented. Aider auto-commits each edit, so several instances in one checkout would race on git: give each its own worktree. | [Git](https://aider.chat/docs/git.html), [FAQ](https://aider.chat/docs/faq.html) |
| Permissions | `--suggest-shell-commands` (on by default) and `/run`. `--yes-always` is the only control; no sandbox. | [Options](https://aider.chat/docs/config/options.html), [FAQ](https://aider.chat/docs/faq.html) |
| Isolation | None. `--subtree-only`, `.aiderignore` and `--no-git` only narrow the scope. | [Options](https://aider.chat/docs/config/options.html) |
| Errors / output | Exit codes not documented; no JSON output. The Python API is "not officially supported". | [Scripting](https://aider.chat/docs/scripting.html) |
| Install / auth | `pip install aider-install` then `aider-install`. Keys by env or `--api-key`. Apache-2.0. | [OpenAI-compatible](https://aider.chat/docs/llms/openai-compat.html), [FAQ](https://aider.chat/docs/faq.html) |

**Verdict: maybe.** The one-shot `--message` path and env-based endpoint fit, but there is no output or exit-code
contract. Its git auto-commits clash with the swarm's own `goober_git` (with arg=commit) flow and with parallel Goobers in one repo. Use
it only with `--no-auto-commits` (or one worktree per Goober), after a spike.
