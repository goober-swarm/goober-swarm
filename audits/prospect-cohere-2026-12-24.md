# Cohere provider prospect research

**Research status:** Evidence recorded; not an approval or roster change  
**Last checked:** 2026-12-24  
**Scope:** Cohere-hosted API service, prompted by issue #110 (Rows 27–28) and prospect issue #205; one prospect per provider, not per model.

## Summary

Cohere is an independently operated hosted model/API provider with its own dashboard, API keys, and pricing. It is not only a CLI/runtime, local model, reseller, or compute platform. Trial API keys are free but rate-limited and explicitly not permitted for production or commercial use; production usage requires a paid production key obtained through Cohere's billing workflow. The named Command A / Command R+ models are documented with exact IDs and contexts. This is an evidence record only.

## Provider identity and API

- **Provider/service identity:** Cohere Inc. (Canadian AI company); hosted AI models/products via the Cohere API SaaS Platform.
- **Canonical public domain:** `https://cohere.com/`; documentation at `https://docs.cohere.com/`; dashboard `https://dashboard.cohere.com/`.
- **Legal entity:** Cohere Inc. (named in Privacy Policy).
- **Product/API type:** Hosted generative/embed/rerank/transcribe API; native Cohere Chat/Embed/Rerank APIs plus an OpenAI-compatible Compatibility API.
- **API base URL:** Native Cohere API (docs reference `https://api.cohere.com`); Compatibility API base URL `https://api.cohere.ai/compatibility/v1`.
- **API/authentication:** `Authorization: Bearer <API_KEY>`; JSON request bodies; POST requests.
- **Clients:** Official SDKs in Python, TypeScript/JavaScript, Java, Go. OpenAI SDK supported via Compatibility API. Other CLI/client support is **Unknown**.

## Model evidence

| Lead/model | Official evidence and exact name/ID | Capabilities and limits | Offer/pricing finding |
|---|---|---|---|
| Command A (`command-a`) | Docs: `command-a-03-2025` (Live). Lead shorthand `command-a` maps to this dated ID. | Text; context 256k; max output 8k; endpoints: Chat. | Docs pricing (existing customers): Command A not separately listed in legacy Command pricing block; current per-model production pricing is on cohere.com/pricing. Trial key usage free but rate-limited; production paid. |
| Command R+ (`command-r-plus`) | Docs: `command-r-plus-08-2024` (Live), plus deprecated `command-r-plus-04-2024` and alias `command-r-plus` (deprecated Sept 15, 2025). | Text; context 128k; max output 4k; endpoints: Chat. | Legacy pricing: Command R+ 04-2024 $3.00/1M input, $15.00/1M output; Command R+ 08-2024 $2.50/1M input, $10.00/1M output (existing customers). Current pricing to verify on cohere.com/pricing. |
| Related Command models | `command-a-plus-05-2026`, `command-r7b-12-2024`, `command-r-08-2024`, `command-a-reasoning-08-2025`, `command-a-vision-07-2025`, `command-a-translate-08-2025` documented Live. | Contexts 8k–256k; outputs 4k–64k per docs table. | Same trial/production terms. |
| Deprecated aliases | `command`, `command-light`, `command-r`, `command-r-plus` (undated) deprecated Sept 15, 2025. | Context 4k–128k. | Do not use undated aliases; use dated IDs. |

## Limits, account and regions

- **Rate limits (Chat API, per model):** Trial 20 req/min for Command A+, Command A Reasoning, Command A Translate, Command A Vision, Command A, Command R+, Command R, Command R7B, North Mini Code. Production/evaluation 500 req/min for Command A, Command R+, Command R, Command R7B, North Mini Code; Command A+, Reasoning, Translate, Vision require contacting sales.
- **Other endpoints:** Audio Transcriptions 20 req/min and 1,000 req/month trial; Embed 2,000 inputs/min trial and production; Rerank 10/1,000 req/min; Tokenize 100/2,000; Parse 500/500; default 500/500.
- **Other limit fields:** TPM/TPD/concurrency/expiry/reset schedule not documented in sources checked → **Unknown**.
- **Account/signup:** Trial key auto-created on account signup; production key requires Owner privileges, billing setup, and a "Go to Production" application. Payment method required for production. Trial keys free with no payment method on file.
- **Card/phone requirements:** Payment info required to move to production; phone requirement **Unknown**. Signup geography/region restrictions **Unknown** (no supported-country list found).
- **Free allowance:** Trial API key usage is free but rate-limited and not permitted for production or commercial purposes. No recurring monthly free call quota was found in official docs (the 1,000 calls/month figure from the lead is not confirmed by official sources). Free allowance is trial-only, not a recurring free tier.

## Privacy, data handling and use restrictions

- **Trial vs production data use:** For Trial Users and Researchers, Cohere may collect submitted content and outputs and use them for research and development, including improving performance and safety, with de-identification steps. Enterprise Users can control training on their data and request a DPA.
- **Commercial use:** Trial keys are not permitted for production or commercial purposes. Production keys are paid and designed for production use at scale.
- **Retention:** Fixed retention period not stated in the reviewed policy → **Unknown**. Personal data retained as needed; de-identified aggregate data may be used.
- **Regions/transfers:** International transfers possible; EEA/UK/Switzerland and California addenda exist. Complete region availability **Unknown**.
- **Privacy policy:** Cohere Inc.; last updated May 1, 2026. Enterprise Data Commitments and Model Training Privacy Notice referenced for more detail.

## Contradictions, negative evidence and limits of this check

1. Lead claimed "20 RPM / 1,000 calls monthly" trial allowance. Official docs confirm 20 RPM for chat models on trial keys but do not confirm a 1,000 calls/month chat quota; the 1,000 req/month figure appears only for Audio Transcriptions trial. Treat the lead's monthly figure as unverified for chat.
2. Undated aliases `command-a`, `command-r-plus` are deprecated (as of Sept 15, 2025); must use dated IDs (`command-a-03-2025`, `command-r-plus-08-2024`).
3. Trial keys explicitly not for commercial/production use, so free usage is not a commercial free tier.
4. No live API calls, signup, or credential use was performed. Pricing page lists some legacy prices; current per-model production prices require the dedicated pricing docs/page and may change.
5. Concurrency, TPM/TPD, exact geographic availability, and retention duration remain Unknown.

## Official sources

All sources checked on 2026-12-24.

- API overview/SDKs: https://docs.cohere.com/reference/about
- Models overview and IDs/contexts: https://docs.cohere.com/docs/models
- Command R+ docs: https://docs.cohere.com/docs/command-r-plus
- Rate limits: https://docs.cohere.com/docs/rate-limits
- Pricing: https://cohere.com/pricing
- Pricing explanation: https://docs.cohere.com/docs/how-does-cohere-pricing-work
- OpenAI compatibility: https://docs.cohere.com/docs/compatibility-api
- Privacy policy: https://cohere.com/privacy
- Legal terms: https://cohere.com/legal

## Conclusion

Cohere qualifies as an independently useful hosted API provider prospect. Named models are documented with exact IDs, contexts, and output limits. Trial access is free but rate-limited and non-commercial; production use is paid. Key quota, geography, retention, and current pricing details remain partially unknown. No roster changes, provider approval, or automatic promotion were made.

```<|end|><|start|>goober_done<|channel|>analysis <|constrain|>xml<|message|><rfl:parameter name="report">
Created audits/prospect-cohere-2026-12-24.md with Cohere prospect research: provider identity, API/auth/OpenAI compatibility, model IDs/contexts, trial vs production terms, rate limits, privacy/commercial-use restrictions, contradictions, sources, and conclusion. No roster changes.
