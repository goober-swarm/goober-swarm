# SiliconFlow provider prospect research

**Research status:** Evidence recorded; not an approval or roster change  
**Last checked:** 2026-12-23  
**Scope:** SiliconFlow-hosted API service, prompted by issue #110 (Row 34); one prospect per provider, not per model.

## Summary

SiliconFlow is an independently operated hosted model-inference/API platform, rather than only a CLI, runtime, local model, reseller, or compute platform. Its official materials describe a serverless API catalog, model hosting/deployment, pricing, and an API endpoint. The commercially relevant terms are not yet cleared: the linked Terms of Use prohibit use of the Platform or Services for any commercial purpose (section 3.4(p)), despite the site's business/production-oriented service descriptions. Do not treat this research as approval to use the service commercially or to add any model/provider to the usable roster.

## Provider identity and API

- **Provider/service identity:** SiliconFlow, an AI infrastructure and hosted inference service. Its site describes an API for hosted models and serverless inference. This is distinct from the original publishers of the hosted models.
- **Canonical public domain:** `https://www.siliconflow.com/`; documentation is at `https://docs.siliconflow.com/`. The official Terms of Use also references `https://siliconflow.cn`; the relationship between the .com and .cn domains is not explained there. API host: `api.siliconflow.com`.
- **Legal entity:** **Unknown.** The retrieved materials name SiliconFlow but do not establish the registered legal entity.
- **Product/API type:** Hosted, serverless inference API (with other offerings such as on-demand deployment and reserved GPUs also described).
- **API base URL:** `https://api.siliconflow.com/v1`.
- **API/authentication:** OpenAI-compatible chat-completions API; API key supplied as `Authorization: Bearer <token>`. Official API docs also document `GET /v1/models` with bearer authentication. No authenticated/live calls were made.
- **Clients:** Official quickstart demonstrates the OpenAI Python SDK against that base URL; an official user guide documents use with OpenCode. Other CLI/client support is **Unknown**; general protocol compatibility is not evidence that a specific client is supported.

## Model evidence

| Lead/model | Official evidence and exact name/ID | Capabilities and limits | Offer/pricing finding |
|---|---|---|---|
| Qwen2.5-72B | The Chat Completions reference's `model` enumeration includes `Qwen/Qwen2.5-72B-Instruct` and `Qwen/Qwen2.5-72B-Instruct-128K`. The model page is titled `Qwen2.5-72B-Instruct-128K`. | Page describes instruction following, coding, math, multilingual and structured/JSON output; 72B dense Transformer Decoder; context 131K, max output 4K; FP8; Apache-2.0. | The page says **Deprecated**. Neither variant appears in the retrieved current serverless pricing table. Price for these variants is **Unknown**. API-reference enumeration conflicts with the deprecated page and does not establish that either ID is currently callable. |
| DeepSeek-R1-Distill | Official SiliconFlow page fetched for `DeepSeek-R1-Distill-Qwen-32B`; the page describes a distilled Qwen2.5-32B model. It is not in the retrieved Chat Completions model enumeration. Exact API ID/namespace is **Unknown**. | Qwen-32B distill page: reasoning/math/programming use cases; 32B dense Transformer; context 131K, max output 131K; FP8; MIT. | Page says **Deprecated**. It displays $0.18/M input and $0.18/M output in its comparison section, but this conflicts with its deprecated state and absence from the current pricing table; do not treat that as a confirmed current offer/price. |
| Related Distill variants | Official pages exist for additional DeepSeek-R1-Distill variants (including Qwen-14B and Qwen-7B); exact current API IDs and availability are **Unknown**. The official Chat Completions model enumeration fetched for this review did not list any DeepSeek-R1-Distill ID. | Per-variant capabilities/context/output limits not established here; do not infer them from the family name. | The model page comparison showed $0.10/M input and output for Qwen-14B; this is not confirmed as current pricing. Current price/availability for other variants is **Unknown**. |
| Other/current serverless models | Official docs enumerate many other model IDs; the official model catalog and pricing page show currently marketed model offerings with nonzero prices. The exact live API catalog was not queried. | Per-model details are on the official catalog/model pages and can change. | No zero-priced model is confirmed by the sources checked. |

**Free-credit distinction:** Pricing FAQ says a user can start with **$1 in free credits**. It does not say whether this is recurring, trial-only, promotional, conditional, or when it expires. Expiry and eligibility details are **Unknown**. No permanently free model was confirmed; the rate-limit documentation's mention of “free models” is not itself evidence that a specific free model is currently available.

## Limits, account and regions

- **Rate limit metrics documented:** RPM, RPH, RPD, TPM, TPD, IPM and IPD. General page values for chat models range 1,000–10,000 RPM and 50,000–5,000,000 TPM; they are tier/model-dependent, not a per-model promise.
- **Account tiers:** General L0–L5 table gives RPM 1,000 / 1,200 / 2,000 / 4,000 / 8,000 / 10,000 and TPM 40,000 / 60,000 / 80,000 / 160,000 / 500,000 / 2,000,000. Tiering depends on monthly spend, with level selected by comparing prior-month and current-month spending. Limits are account-level and separate by model.
- **Special limits:** Rate-limit docs state 30 RPH for `deepseek-ai/DeepSeek-R1` and `deepseek-ai/DeepSeek-V3`, and 100 RPD for users without identity verification on those models. These do not establish limits for the deprecated Distill variants or Qwen2.5-72B.
- **Unspecified limit fields:** Per-target RPM/RPD/TPM/TPD, exact TPD behavior, concurrency, and rate-limit expiry/reset schedule are **Unknown**. No concurrency value was found. The rate-limit page states that limits vary by usage tier/model and can be changed.
- **Account/signup:** Quickstart requires logging into the platform and creating an API key. Terms say registration is through a third-party account and SiliconFlow may require additional registration data. Exact third-party account options and whether phone, card, or identity verification is required to sign up/use these target models are **Unknown**. Identity verification is mentioned for separate DeepSeek R1/V3 rate limits only.
- **Geographic availability:** **Unknown.** Terms refer to Singapore law and a limited license to use the service “in Singapore,” but do not provide a complete supported-country/territory list. No signup was attempted.

## Privacy, data handling and use restrictions

- The Privacy Policy defines data processed through the service as “Interaction Data,” including inputs and other generated/processed data. It says this is business/customer data; where it contains personal data, SiliconFlow says it processes it according to the user's instructions.
- The policy says the customer is responsible for storing Interaction Data and that, absent legal or service-specific requirements, SiliconFlow has no obligation to store it. This is not a concrete retention duration or a guarantee of immediate deletion.
- For **personal data**, the policy says it may be retained as long as needed for its collection purpose or as required/permitted by law, and removed/de-associated once retention is no longer reasonably necessary. A fixed retention period is **Unknown**.
- The policy permits sharing personal data with affiliates, service providers (including payment, customer service and analytics providers), authorities, and certain business successors/advisers. It notes processing may occur within or outside Singapore.
- Whether prompts/outputs are used to train or improve provider or third-party models is **Unknown** in the reviewed policy. The Terms permit SiliconFlow to monitor access/use for compliance; that does not by itself establish prompt logging or model-training use.
- **Commercial-use restriction:** Terms of Use section 3.4(p) says users may not use the Platform or Services “for any commercial purposes,” including advertising, selling/offering goods or services, or conducting trainings/events/courses. Section 3.4(e) also restricts making the service available to, or using it for the benefit of, anyone other than the user; resale and sublicensing are restricted in section 3.4(f). This is a material conflict with the commercial/production language on product pages. Obtain clarification from SiliconFlow/legal review before any commercial deployment; this research is not legal advice.

## Contradictions, negative evidence and limits of this check

1. Current product/pricing pages market pay-as-you-go and production/business use, while the Terms of Use broadly prohibit commercial use. These sources conflict; the restrictive written terms are recorded and must not be disregarded.
2. Qwen2.5-72B IDs appear in the Chat Completions reference enumeration, but the model detail page labels Qwen2.5-72B-Instruct-128K deprecated and current pricing omits it. The enumeration is not a live availability guarantee.
3. The DeepSeek-R1-Distill-Qwen-32B page says Deprecated but still displays a price in its model comparison. The API reference enumeration retrieved did not include a Distill model ID. Current offer, API ID and price remain unconfirmed.
4. Pricing describes $1 free credits, not recurring free usage. No currently zero-priced model was identified in the checked official pricing/catalog pages.
5. No live API/model-list request, account signup, provider probe, benchmark, or credential use was performed. The API model list endpoint is documented but was not queried.

## Official sources

All sources below were checked on 2026-12-23. Model catalog/pricing and terms can change.

- About/provider service description: https://www.siliconflow.com/about
- Official model catalog: https://www.siliconflow.com/models
- Serverless pricing and free-credit FAQ: https://www.siliconflow.com/pricing
- Quickstart, API key, OpenAI SDK/base URL: https://docs.siliconflow.com/en/userguide/quickstart
- Chat Completions reference (endpoint, auth, model ID enumeration and max_tokens): https://docs.siliconflow.com/en/api-reference/chat-completions/chat-completions
- List models reference (authenticated API endpoint): https://docs.siliconflow.com/en/api-reference/models/get-model-list
- OpenCode integration guide: https://docs.siliconflow.com/en/usercases/how-to-use-opencode-with-siliconflow-apis
- Qwen2.5-72B-Instruct-128K model detail: https://www.siliconflow.com/models/qwen2-5-72b-instruct-128k
- DeepSeek-R1-Distill-Qwen-32B model detail: https://www.siliconflow.com/models/deepseek-r1-distill-qwen-32b
- Rate limits and account tiers: https://docs.siliconflow.com/en/userguide/rate-limits/rate-limit-and-upgradation
- Terms of Use (updated 2026-09-09 in page): https://docs.siliconflow.com/en/legals/terms-of-service
- Privacy Policy (updated 2026-09-09 in page): https://docs.siliconflow.com/en/legals/privacy-policy

## Conclusion

SiliconFlow qualifies for one provider-level prospect record as a hosted inference/API service. The named Qwen2.5-72B and DeepSeek-R1-Distill offerings are not confirmed as currently usable: relevant official pages mark them deprecated and current model/pricing documentation is inconsistent or incomplete. Current pricing supports a small $1 free-credit starting balance, but no recurring free allowance or zero-priced model was established. Important quota, geography, enrollment and data-training facts remain unknown. The broad commercial-use prohibition is a blocker to assuming suitability for commercial workloads. This is an evidence record only: no roster changes, provider approval, or issue-status transition were made.
