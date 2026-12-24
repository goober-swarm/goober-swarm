# Hugging Face provider prospect research

**Research status:** Evidence recorded; not an approval or roster change
**Last checked:** 2026-12-24
**Scope:** Hugging Face-hosted inference API service (Inference Providers, incl. the legacy HF-Inference server), prompted by issue #110 (Row 35) and prospect issue #209; one prospect per provider, not per model.

## Summary

Hugging Face, Inc. (Delaware corporation; privacy policy says "Hugging Face, Inc.") operates an independently useful hosted inference API service: **Inference Providers** (formerly bundled with the legacy "Inference API (serverless)", now exposed as one of the providers via the Inference Providers router). It is a real API service with its own router (`router.huggingface.co`), unified token authentication and billing — not only a CLI/runtime, local model, reseller, or compute platform. It is **not free for inference on free accounts**: official pricing tables show Free users get **no monthly inference credits** (none to spend on; extra usage requires purchasing credits). A **$2/month inference credit** allowance exists only on the paid **PRO** plan ($9/month) and Team/Enterprise ($2 per seat per month). The API is OpenAI-compatible at `https://router.huggingface.co/v1`, using a Hugging Face token as the bearer key. This is an evidence record only; no roster changes, provider approval, or automatic promotion were made.

## Provider identity and API

- **Provider/service identity:** Hugging Face, Inc. (Delaware corporation per Terms of Service; "Hugging Face, Inc." per Privacy Policy); servers located in the United States.
- **Canonical public domain:** `https://huggingface.co/`; documentation at `https://huggingface.co/docs/`; pricing at `https://huggingface.co/pricing`; billing at `https://huggingface.co/settings/billing`.
- **Product/API type:** Hosted serverless inference via API. Related products: **Inference Providers** (serverless, pay-as-you-go, routed through OpenRouter to partner providers such as Together AI, Fireworks, Novita, Cerebras, DeepInfra, Baseten, Nebius, CoreWeave, Replicate, fal, Amazon Bedrock, and others); **HF-Inference API** (one provider within Inference Providers; previously called "Inference API (serverless)", mostly CPU inference as of July 2025 — embeddings, text ranking, classification, smaller historical LLMs such as BERT/GPT-2); **Inference Endpoints** (dedicated, hourly-priced, separate service). Inference Providers is the independently useful serverless API provider; Inference Endpoints is a separate dedicated-inference service.
- **API base URL:** OpenAI-compatible router `https://router.huggingface.co/v1` — chat completions `POST /v1/chat/completions`, embeddings `POST /v1/embeddings`, speech `POST /v1/audio/speech`, transcriptions `POST /v1/audio/transcriptions`, decision models `POST /v1/systemone`. Legacy serverless inference endpoint (api-inference.huggingface.co) is no longer the documented primary surface for chat inference; chat inference goes through the router.
- **API/authentication:** `Authorization: Bearer <HF_TOKEN>` (or `apiKey` in the OpenAI SDK); fine-grained token with "Make calls to Inference Providers" permission created at `https://huggingface.co/settings/tokens/new`.
- **OpenAI compatibility:** Yes — "Drop-in replacement for the OpenAI chat completions API"; OpenAI SDK works with `baseURL: https://router.huggingface.co/v1` and `apiKey: <HF_TOKEN>`. Not supported for image generation via the OpenAI-compatible path.
- **Model IDs:** Hub model IDs (e.g. `meta-llama/Llama-3.1-8B-Instruct`, `Qwen/Qwen4-35B-A3B`); optional routing suffixes: `:fastest`, `:cheapest`, or a provider suffix (`:together`, `:novita`, etc.). Full list: `GET https://router.huggingface.co/v1/models` or the models page `https://huggingface.co/inference/models`.
- **Clients:** Official Python `huggingface_hub.InferenceClient` (`pip install huggingface_hub`, `hf auth login`); JavaScript `@huggingface/inference` (`npm install @huggingface/inference`); OpenAI SDK; raw HTTP/cURL; `hf` CLI (`hf models ls --warm`, `hf auth login`). Other CLI clients are **Unknown**.

## Model evidence

| Lead/model | Official evidence and exact name/ID | Capabilities and limits | Offer/pricing finding |
|---|---|---|---|
| Llama-3.1-8B-Instruct (`meta-llama/Llama-3.1-8B-Instruct`) | Official model page: text-generation model; gated (requires accepting HF information-sharing and Llama 3.1 Community License + Meta Acceptable Use Policy). Serverside via Inference Providers. | Text generation; context 131,072 per the official models page; served by deepinfra, coreweave, amazon-bedrock and other providers | Example live listing (models page, 2026-12-24): deepinfra cheapest $0.02/1M input, $0.04/1M output; coreweave fastest $0.22/$0.22; amazon-bedrock $0.22/$0.22 |
| Qwen4-35B-A3B (`Qwen/Qwen4-35B-A3B`) | Official model page: image-text-to-text; causal language model with vision encoder; 35B params (3B activated) plus n-gram/MTP components; native context 1,048,576. Note: model card points to Qwen's own cloud API (Qwen Cloud) for managed production inference — that is the model maker's alternative service, not evidence against HF serving it. | Image-text-to-text chat; native 1,048,576 context; served via deepinfra, featherless-ai, coreweave, primeintellect and other providers | Example live listing (models page, 2026-12-24): deepinfra fastest $0.06/1M input, $0.36/1M output; featherless-ai cheapest $0.05/$0.27; coreweave $0.06/$0.36; primeintellect $0.06/$0.36 |
| Additional models | `https://huggingface.co/inference/models` lists 200+ models with per-provider input/cached input/output prices, context length, latency, throughput, tool/structured output support; `GET https://router.huggingface.co/v1/models` lists them programmatically | Varies per model/provider | Per-model, per-provider prices; HF adds no markup |

- The lead's "Llama / Qwen serverless inference" maps to these Hub model IDs served through Inference Providers (chat completion). The legacy `hf-inference` provider is described as mostly CPU workloads (embedding, ranking, classification, smaller historical LLMs) as of July 2025, so current Llama/Qwen serverless chat is expected via Inference Providers rather than `hf-inference` (inference endpoints/compute still sold hourly via Inference Endpoints).

## Limits, account and regions

- **Rate limits (RPM/RPD/TPM/TPD/concurrency/expiry/reset schedules):** Not published by Hugging Face in the official docs checked (Inference Providers index, routing, pricing, providers pages). Marked **Unknown**. Third-party aggregators state HF does not publish RPM figures (e.g. freellm.today compares OpenRouter's published 20 RPM against "none" for HF) and one third-party blog claims Hub throttles in 5-minute windows — these are unverified third-party claims, retained as negative/uncertain evidence, not official facts.
- **Included monthly credits (official pricing table, inference-providers/pricing):**
  - Free Users: None; cannot be spent; extra usage requires purchasing credits.
  - PRO Users: $2.00/month, spendable on all HF compute services (Inference Providers, Inference Endpoints, upgraded Spaces hardware incl. ZeroGPU beyond quota, Jobs); applied automatically before pay-as-you-go.
  - Team/Enterprise: $2.00 per seat/month; shared among members; requires passing `X-HF-Bill-To: <org>` header or `bill_to` client param to bill the organization.
  - Credits are general-purpose compute credits, not inference-only; spend rules: credited every month; handling of unused/expired credits (rollover, expiry) → **Unknown**.
- **Extra usage:** pay-as-you-go beyond credits by purchasing credits; HF charges the provider's price with no additional fees; billing tracked at `https://huggingface.co/settings/billing` and Inference Providers settings.
- **Legacy HF-Inference billing:** compute time × hardware price (example in docs: 10s on a $0.00012/sec machine = $0.0012).
- **Account/signup:** ToS: account must be a natural person age 13+ or a duly registered legal entity; basic info collected: email, password, username, full name, optional avatar/interests, and payment info for paid services. Billing: monthly in advance; usage overage billed as incurred; third-party payment processor.
- **Card/phone requirements:** Payment method required for paid plans (PRO/Team/Enterprise, or purchasing extra credits). Phone number requirement: **not stated in official sources checked → Unknown** (third-party reports phone verification may be requested; unverified). Signup geography/region restrictions: no supported-country list found in official sources → **Unknown**. ToS/Privacy note processing/transfer outside the user's country (servers in the US).
- **Free allowance conclusion:** The lead's "free monthly serverless allowance" is **not supported** by official sources: free accounts receive **no** monthly inference credits. The $2/month allowance is a PRO paid benefit. No recurring free monthly free tier was found; any older serverless free tier is not confirmed by current official docs.

## Privacy, data handling and use restrictions

- **Privacy Policy** (effective March 28, 2023): collects account data, payment data, usage/session data, IP, device/OS/browser data; retention "as long as necessary" to deliver services/comply/security — no fixed period → retention duration **Unknown**; no sale/rent/lease of personal information; international transfers possible; servers in the United States; EU/GDPR lawful bases listed; deletion on request via privacy@huggingface.co.
- **Terms of Service** (effective September 15, 2022): "Inference Providers" is defined as hosted services on huggingface.co running inference via API on HF-Hub models. Users own their Content; HF states it will not sell Content nor use it in other ways as permitted under the Terms/Privacy Policy, but does grant a worldwide, royalty-free license to provide Services. Inference Providers billing is through HF's service (with partner providers routed by OpenRouter).
- **Routed data policy (OpenRouter, linked from HF docs):** Requests for language models/speech/embeddings go through OpenRouter, which publishes data-policy tiers per endpoint: **ZDR** (no routine storage after processing, not trained on), **Safety Retention** (retained only for abuse detection/investigation, not trained on), **Retention and Training** (may be retained and used for training under the provider's policy). HF docs state OpenRouter routes to providers the settings may not list, "all with Zero Data Retention"; users can turn off "Other OpenRouter providers" to skip them and enforce ZDR for all other models. Per-endpoint retention/training policy for the actual provider serving a request: **Unknown** (varies by provider/endpoint; provider-specific privacy policies exist).
- **Commercial use:** The ToS and pricing pages do not restrict commercial use of Inference Providers; paid plans and credit purchase support production workloads. Model-specific licenses/acceptable-use policies apply to models (e.g. Meta Llama 3.1 Community License and Acceptable Use Policy for Llama-3.1-8B-Instruct; Qwen model card notes Qwen Cloud as the official managed service but does not prohibit serving/using the model via other APIs). Commercial use on the free tier (no credits) is not possible for inference since free users have no allowance — commercial use is effectively via paid PRO/Team/Enterprise or purchased credits.
- **Logging:** Routing via OpenRouter with per-endpoint data policies and optional ZDR enforcement; HF-specific logging/retention durations for inference requests are not stated in official docs → **Unknown**.

## Contradictions, negative evidence and limits of this check

1. **Lead claim "free monthly serverless allowance" contradicted/clarified:** Official pricing tables show Free users have **no** monthly inference credits; the $2/month allowance is PRO-only (paid). The lead's claim is unsupported for free accounts and is recorded as negative/contradicted evidence.
2. **Third-party free-tier claims conflict with official docs:** Third-party pages claim small monthly free inference allowances (e.g. "~$0.10/mo free tier"); the official inference-providers pricing table shows "None" for Free users. Official docs take precedence; the third-party claim is retained as negative evidence and treated as unverified.
3. **Legacy vs current serverless API:** "Inference API (serverless)" was renamed to "HF-Inference" and is now one provider within Inference Providers; chat inference is expected via the router (OpenRouter), while hf-inference focuses mostly on CPU workloads (as of July 2025).
4. **Model maker alternatives:** The Qwen4-35B-A3B model card points users to Qwen Cloud's API for managed production inference; this is the model maker's own service and is not evidence against HF offering the model through Inference Providers.
5. **Gated models:** Some model pages (e.g. Llama-3.1-8B-Instruct) require accepting an information-sharing agreement and the model's license/AUP before access.
6. **No live API calls, signup, or credential use was performed.** Pricing is provider-variable (up to ~10x spread for the same model/provider across providers) and can change; figures are a 2026-12-24 snapshot. Per-model price data on the models page was partly rendered with truncated/odd model names during scraping; verified IDs used above were confirmed on their official model pages.
7. **Unknowns:** RPM/RPD/TPM/TPD, concurrency, credit rollover/expiry, signup phone requirement, geographic restrictions, HF-specific logging/retention durations.

## Official sources

All sources checked on 2026-12-24.

- Inference Providers overview/index: https://huggingface.co/docs/inference-providers/index
- Inference Providers (Hub integration overview): https://huggingface.co/docs/hub/models-inference
- Pricing and billing: https://huggingface.co/docs/inference-providers/pricing
- Providers (list incl. hf-inference, fal, replicate, wavespeed): https://huggingface.co/docs/inference-providers/providers
- Routing and providers (router behavior, speech/embeddings endpoints, ZDR/turn-off settings): https://huggingface.co/docs/inference-providers/routing
- Supported models and live per-provider pricing/context: https://huggingface.co/inference/models (and `GET https://router.huggingface.co/v1/models`)
- Hugging Face pricing plans: https://huggingface.co/pricing
- Model: meta-llama/Llama-3.1-8B-Instruct (license/AUP): https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct
- Model: Qwen/Qwen4-35B-A3B: https://huggingface.co/Qwen/Qwen4-35B-A3B
- Terms of Service: https://huggingface.co/terms-of-service
- Privacy Policy: https://huggingface.co/privacy
- OpenRouter Zero Data Retention (data-policy tiers, linked from HF docs): https://openrouter.ai/docs/guides/features/zdr

## Conclusion

Hugging Face qualifies as an independently useful hosted inference API provider prospect: it operates a production serverless inference API (Inference Providers) with a documented OpenAI-compatible router, token auth, partner-provider routing with failover, explicit free/paid credit structures, and per-model live pricing. Named Llama/Qwen serverless models are documented with exact IDs, context lengths and per-provider prices. The lead's claimed free monthly allowance is **not supported** — free users receive no inference credits; the $2/month allowance is PRO-only. Rate-limit figures, credit rollover/expiry, geographic availability, phone requirements, and HF-specific retention durations remain Unknown. No roster changes, provider approval, or automatic promotion were made.
