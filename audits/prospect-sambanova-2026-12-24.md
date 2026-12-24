# SambaNova provider prospect research

**Research status:** Evidence recorded; not an approval or roster change
**Last checked:** 2026-12-24
**Scope:** SambaNova Cloud (SambaCloud) hosted inference API, prompted by issue #110 (Rows 32–33); one prospect per provider, not per model.

## Summary

SambaNova is a distinct hosted inference/API provider (SambaNova Cloud), not only a CLI, runtime, local model, reseller, or compute platform. Its public Cloud API currently exposes four **Preview** models, all intended for evaluation and developer experimentation, not production. The lead's free-tier numbers are confirmed for two of them (`gpt-oss-120b`, `gemma-4-31B-it`) at 20 RPM / 20 RPD / 200,000 TPD each. The lead's `DeepSeek-V3.1` is **not** offered on the public SambaCloud API; it appears only in SambaStack (on-prem/enterprise) documentation, where it is marked DEPRECATED. That is a negative finding for the lead's model list. Pricing for the four Cloud models is published per 1M tokens. No roster change or approval is made.

## Provider identity and API

- **Provider/service identity:** SambaNova Systems, Inc., a Delaware corporation with offices at 2460 N. First St, Suite #100, San Jose, CA 95131 (per the SambaCloud Terms of Service). SambaNova Cloud/SambaCloud is its hosted inference service. This is distinct from the publishers of the hosted models.
- **Canonical domains:** Company `https://sambanova.ai`; console `https://cloud.sambanova.ai`; documentation `https://docs.sambanova.ai`; API host `https://api.sambanova.ai`.
- **Legal entity:** SambaNova Systems, Inc. is named in the SambaCloud Terms of Service. No separate legal entity specific to the Cloud service was established.
- **Product/API type:** Hosted, serverless/OpenAI-compatible inference API for developer accounts; the compatibility page also documents Anthropic Messages API support. SambaStack is a separate on-prem/enterprise deployment product, not the public Cloud API.
- **API base URL:** `https://api.sambanova.ai/v1` for the OpenAI client. Chat completions: `https://api.sambanova.ai/v1/chat/completions`. Responses API: `/v1/responses`.
- **Authentication:** API key created in the SambaCloud dashboard and sent as a bearer token (`Authorization: Bearer <key>`); up to 25 keys per user (each user can generate and use up to 25 API keys). The dashboard page states: "Requests authenticate with a bearer key."
- **OpenAI compatibility:** Official examples use the OpenAI Python client with `base_url` and `api_key`, for non-streaming and streaming chat completions, and use the Responses API with `gpt-oss-120b`. The docs list unsupported OpenAI features: `presence_penalty` and `frequency_penalty` (both accept only their default `0`), plus unknown request parameters; `repetition_penalty` is recommended on models that support it. `seed` and `system_fingerprint` behavior differ. `logit_bias` is supported for `gpt-oss-120b` and some MiniMax bundles, but not for `gpt-oss-20b`, `gemma-4-31B-it`, MiniMax-M2.5/M3, DeepSeek-V3.1/V3.2, Meta-Llama-3.3-70B-Instruct, or Qwen3-235B-A22B-Instruct-2507.
- **Supported CLI/clients:** The official integrations guide documents OpenAI-compatible use with many coding/CLI tools, including Aider, Claude Code, Codex, Cline, Continue, Crush, Cursor, goose, KiloCode, mini-SWE-agent, Open Interpreter, OpenCode, OpenHands, Pi, Qwen Code CLI, and term-llm, plus frameworks/gateways such as LiteLLM and vLLM. These are documented integrations; general protocol compatibility is not proof that every client version works.
- No live API call, key creation, signup, or provider probe was performed.

## Model evidence

| Lead/model | Official status and exact ID | Capabilities, context, output | Pricing (per 1M tokens) | Quota / notes |
|---|---|---|---|---|
| `gpt-oss-120b` (lead) | SambaCloud model ID `gpt-oss-120b`, OpenAI; Preview | 128k context; Text. Max output: **Unknown** (not stated). Responses API supported; `logit_bias` supported. | Input $0.22, output $0.59; cached input N/A | Free Tier: 20 RPM / 20 RPD / 200,000 TPD. Developer Tier: 60 RPM / 12,000 RPD. Preview, eval-only. |
| `DeepSeek-V3.1` (lead) | **Not listed** in the SambaCloud models or pricing pages. Appears only in SambaStack (on-prem/enterprise) supported models/bundles as `DeepSeek-V3.1` and `DeepSeek-V3.1-Terminus`, both marked **DEPRECATED** (retirement March 31, 2027); 128k context; bundle `deepseek-4in1-fp8-128k` and `deepseek-v3-v31-fp8-8k`. | SambaStack context 128k. Cloud capabilities/context: not applicable on the public Cloud API. | Cloud price: **not available / Unknown**; not on the SambaCloud pricing page. | Unavailable on the public SambaCloud API. The SambaStack route is on-prem/enterprise and deprecated; no Cloud API ID or quota is documented. |
| `gemma-4-31B-it` (additional Cloud model) | SambaCloud model ID `gemma-4-31B-it`, Google; Preview | 128k context; Text + Image (audio not supported). Max output: **Unknown**. `logit_bias` not supported. | Input $0.38, output $1.15; cached input N/A | Free Tier: 20 RPM / 20 RPD / 200,000 TPD. Developer Tier: 60 RPM / 12,000 RPD. Preview, eval-only. |
| `MiniMax-M3.1-Flash` (additional Cloud model) | SambaCloud model ID `MiniMax-M3.1-Flash`, MiniMax; Preview | 1M context; Text, Image, Video. Max output: **Unknown**. `logit_bias` not listed as supported for this model; the compatibility page states `logit_bias` is not supported for multimodal models (MiniMax-M3.1-Flash is text/image/video). | Input $0.30, output $1.20; cached input $0.03 | Free/Developer rate limits not listed in the retrieved rate-limit table → **Unknown**. Preview, eval-only. |
| `GLM-5.3` (additional Cloud model) | SambaCloud model ID `GLM-5.3`, Z.ai; Preview | 1M context; Text. Max output: **Unknown**. Accepts `reasoning_effort` `low`/`high`/`max` (default `max`; `medium`/`xhigh` served as `max`). `logit_bias` not supported. | Input $2.80, output $8.80; cached input $0.14 | Free/Developer rate limits not listed in the retrieved rate-limit table → **Unknown**. Preview, eval-only. |

SambaStack (separate on-prem/enterprise product) lists 30 models, including DeepSeek-V3.1, DeepSeek-V3.1-Terminus, gpt-oss-20b, Meta-Llama variants, Qwen3-32B, and others, with 128k/256k/1M contexts. It is not a free hosted tier and is not the public Cloud API. Its model lifecycle marks DeepSeek-V3.1 and DeepSeek-V3.1-Terminus DEPRECATED.

**Free-credit distinction:** No permanently free model or recurring free allowance beyond the Free Tier quotas was established. The pricing page lists pay-as-you-go per-token prices for the four Cloud models. A January 2025 SambaNova community reply offered $5 in credits (plus $5 for community signup) during a free-to-developer tier transition; current pricing/plans pages do not mention any such credit. Whether any credit remains, and whether it is recurring or promotional, is **Unknown**. The current docs describe the Free Tier as a standing tier that applies when no payment method is linked, not as a trial.

## Limits, account and regions

- **Rate-limit metrics documented:** RPM, RPD, and TPD (Free tier only). No TPM is documented; TPM is **Unknown/not published**. No concurrency value was found; concurrency is **Unknown**. Response headers expose remaining/reset timestamps, but the exact reset/expiry schedule is **Unknown**.
- **Free Tier** (no payment method linked): `gpt-oss-120b` and `gemma-4-31B-it` — 20 RPM, 20 RPD, 200,000 TPD each (per model). `MiniMax-M3.1-Flash` and `GLM-5.3` are not in the table → **Unknown**.
- **Developer Tier** (payment method linked): `gpt-oss-120b` and `gemma-4-31B-it` — 60 RPM and 12,000 RPD each. Developer accounts are limited to 20M tokens/day across all models. `MiniMax-M3.1-Flash` and `GLM-5.3` are not in the table → **Unknown**.
- **Model status:** All SambaCloud models are Preview: evaluation/developer experimentation only, not production; limited capacity; may be removed at short notice.
- **Account/signup:** SambaCloud dashboard account with API keys; up to 25 keys. Free Tier requires no payment method; Developer Tier requires a payment method processed by Stripe, with recurring monthly charges for fees. Card is required for Developer Tier. Phone/identity verification: **Unknown**. Signup method/SSO: not stated in the retrieved official docs (third-party guides mention email/SSO, which were not treated as evidence).
- **Geographic availability:** **Unknown.** No supported-country/region list was found in the retrieved official materials. No signup was attempted.
- **Payment:** Prices exclude VAT; applicable VAT is added. The pricing page lists only the four models above; no DeepSeek-V3.1 price is published. Treatment of Free Tier usage (whether it is billed) is **Unknown**; the pages show per-token pay-as-you-go rates.

## Privacy, data handling and use restrictions

- **Customer Content:** Customer retains all right, title, and interest. SambaNova receives a non-exclusive, worldwide, royalty-free right to access, store, and/or process Customer Content during the Term solely to the extent necessary to provide the Service or as required by law, and for no other purposes. Customer is responsible for any required consents/notices.
- **Service Usage Data:** SambaNova may collect and use query logs and other data (but not Customer Content) relating to operation, support, and/or use of the Service. The retrieved Terms text was truncated at section 5.2, so the remainder must be read in full before reliance. Whether query logs contain prompt/completion text is **Unknown**.
- **Training use:** No clause affirmatively stating that Customer Content is used to train provider or third-party models was found. The processing grant is limited to providing the Service or legal requirement, and Service Usage Data excludes Customer Content. Treat "no training" as **not established**; whether prompts/outputs are used for training or improvement is **Unknown**. The 2023 Privacy Policy is website/communications-focused and does not establish API data handling.
- **Retention:** No fixed retention period is documented. Customer Content processing is tied to the Term; specific deletion/retention periods are **Unknown**. The website cookie policy retains cookies for 13 months, which is not API data retention.
- **Commercial/use restrictions:** Use is solely for the benefit of Customer or its authorized Users. Resale, sublicense, rental, transfer, service-bureau, or outsourced offering is prohibited without consent. Use to develop a competing product/service is prohibited. Publishing or disclosing capabilities, performance, performance comparisons, or other benchmarking results requires prior written consent. Reverse engineering/tampering, malware/spam/unlawful content, and similar conduct are prohibited. These are not a blanket ban on Customer commercial use, but the Preview/eval-only status means the service is not production-ready. Plan descriptions mention "Production models" and Enterprise "Production Rate Limits," while the SambaCloud models page says all SambaCloud models are Preview; the production catalog/access is not published and is **Unknown** pending sales confirmation.
- **Data residency/processing location:** **Unknown.** The EULA identifies a Delaware corporation and US offices, but no processing-location or data-residency statement was retrieved.

## Contradictions, negative evidence and limits of this check

1. **DeepSeek-V3.1 (lead) is not on SambaCloud.** It appears only in SambaStack (on-prem/enterprise) documentation as a deprecated model. The free Cloud API cannot serve it, and no Cloud API ID or price is documented. The lead's model list is therefore not supported for Cloud use.
2. **Free tier history conflicts.** Current docs describe a standing Free Tier by billing status (20/20/200K for two models). A January 2025 SambaNova community reply said the free tier was being transferred to the developer tier and offered $5 in credits. Current pricing/plans pages do not mention the credit. The historical transition and any remaining credit are unresolved; the $5 offer is not current evidence.
3. **Plans-page marketing vs. rate-limit docs.** The Plans page describes Free as "Start exploring… Add a payment method and purchase credits to run your first requests," while the rate-limit docs define Free Tier as applying when no payment method is linked. The operational definition is recorded; the plans copy may be generic or misleading.
4. **Preview-only vs. "Production models."** Plan pages mention Developer/Enterprise access to "all Production & Preview models," but the SambaCloud models page says all SambaCloud models are Preview. Either a separate production catalog exists or the plans copy is stale; the production catalog and access are not published.
5. **Catalog completeness.** The pricing page lists only four models; the free-tier table lists only `gpt-oss-120b` and `gemma-4-31B-it`. `MiniMax-M3.1-Flash` and `GLM-5.3` are priced but their rate limits are not published in the retrieved rate-limit table.
6. **Documentation rendering.** The rate-limit HTML page omits the Free Tier table in normal rendering; the machine-readable `.md` version documents 20/20/200000. The free-tier figures come from that official `.md` version, not from third-party lists.
7. **Unknowns.** Concurrency, max-output tokens, TPM, TPD reset/expiry, phone/ID verification, geographic availability, data residency, and fixed retention were not established. The EULA retrieval was truncated at section 5.2, so later clauses (including any training/retention language) should be read in full before legal reliance.

## Official sources

All sources were checked on 2026-12-24. Model catalogs, pricing, and terms can change.

- SambaCloud models overview: https://docs.sambanova.ai/docs/en/models/sambacloud-models (and `.md` version)
- SambaCloud rate limits: https://docs.sambanova.ai/docs/en/models/rate-limits (and `.md` version, which contains the Free Tier table)
- API keys and URLs: https://docs.sambanova.ai/docs/en/get-started/api-keys-urls
- OpenAI compatibility: https://docs.sambanova.ai/docs/en/features/openai-compatibility
- API reference overview: https://docs.sambanova.ai/docs/en/api-reference/overview
- Integrations overview: https://docs.sambanova.ai/docs/en/integrations/overview
- Vapi integration guide (free-tier 20 RPD per model; model limits): https://docs.sambanova.ai/docs/en/integrations/vapi
- SambaCloud pricing: https://cloud.sambanova.ai/plans/pricing
- Plans: https://cloud.sambanova.ai/plans
- Billing: https://cloud.sambanova.ai/plans/billing
- SambaCloud Terms of Service: https://sambanova.ai/cloud-end-user-license-agreement
- Privacy Policy (last revised 2023-05-27): https://sambanova.ai/privacy-policy
- SambaStack supported models and bundles: https://docs.sambanova.ai/docs/en/sambastack/service-administration/model-deployment/supported-models-and-bundles
- SambaNova Developer Community, "Is free tier going away?" (2025-01-29 to 2025-01-30): https://community.sambanova.ai/t/is-free-tier-going-away/847

## Conclusion

SambaNova Cloud qualifies as one provider-level prospect: a distinct hosted OpenAI-compatible inference API. The lead's free-tier numbers are verified for two models (20 RPM / 20 RPD / 200,000 TPD each), and the Developer Tier is 60 RPM / 12,000 RPD for those models with a 20M-token/day account cap. The lead's `DeepSeek-V3.1` is not available on the public Cloud API; it is a deprecated SambaStack/on-prem model. All Cloud models are Preview and explicitly not for production. Pricing exists for four models; quotas for the other two are unpublished; concurrency, max output, reset/expiry, regions, phone/ID verification, residency, and fixed retention are Unknown. The Free Tier appears to be a standing billing-status tier rather than a trial, but a 2025 community post described a free-to-developer transition with $5 credits that current pages do not mention. No roster change, provider approval, or issue-status transition is made.

**Next step:** Maintainer review of this audit. If SambaNova is pursued, obtain the full Terms of Service from section 5.2 onward, current free-credit status, and written confirmation of production/Enterprise availability before any use beyond evaluation.
