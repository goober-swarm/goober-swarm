# IBM watsonx.ai provider prospect research

**Research status:** Evidence recorded; not an approval or roster change  
**Last checked:** 2026-12-24  
**Scope:** IBM watsonx.ai hosted inference API, prompted by issue #226; one prospect per provider, not per model.

## Summary

IBM watsonx.ai is a hosted, enterprise AI development studio offering an inference REST API over IBM and third-party foundation models. It exposes a native (non-OpenAI) chat/completions endpoint at `<region>.ml.cloud.ibm.com/ml/v1/text/chat`, authenticated with an IBM Cloud IAM bearer token plus a project/space ID. A recurring monthly free allowance is documented by IBM on its pricing page: **Free Toolbox** plan with up to **300,000 foundation-model tokens/month**, 20 CUH/month, and 100 text-extraction documents/month. The allowance is recurring and monthly, but requires an IBM Cloud account and is subject to geographic availability and possible identity/card checks; official docs state Lite services are deleted after 30 days of inactivity. OpenAI compatibility is **not native** (LiteLLM or a proxy is required). Tool calling and streaming are supported per IBM docs. No live API calls or credential use were performed.

## Provider identity and API

- **Provider/service identity:** IBM watsonx.ai, a hosted AI development studio and inference service operated by IBM. Distinct from model publishers (Meta, Mistral, OpenAI, etc.) whose models it hosts.
- **Canonical public domain:** `https://www.ibm.com/products/watsonx-ai`; pricing at `https://www.ibm.com/products/watsonx-ai/pricing`; API host `https://<region>.ml.cloud.ibm.com` (e.g. `us-south.ml.cloud.ibm.com`).
- **Legal entity:** IBM (IBM Corporation). Region-specific contracting entity may vary; not stated in retrieved materials.
- **Product/API type:** Hosted REST inference API (chat/completions, text generation, embeddings, tool calling); also Studio (PromptLab/AgentLab), ML tools, text extraction.
- **API base URL:** `https://<region>.ml.cloud.ibm.com/ml/v1/text/chat?version=YYYY-MM-DD` (native, non-OpenAI). Region example: `us-south`.
- **Authentication:** IBM Cloud IAM bearer token (`Authorization: Bearer ${TOKEN}`) plus `project_id` (or space ID) in request body. Token obtained via IBM Cloud API key. See https://cloud.ibm.com/apidocs/watsonx-ai.
- **OpenAI compatibility:** **No native OpenAI-compatible endpoint.** Third-party sources (awesome-free-ai-apis) recommend LiteLLM in front of it to obtain an OpenAI-compatible endpoint. Native request/response schema differs (model_id, project_id, messages with content arrays, tool_choice_option).
- **Streaming:** Supported (IBM docs: "Quick code tutorial: Stream text").
- **Tool/function calling:** Supported for models that advertise it (e.g. mistral-large, granite). Uses `tools` (OpenAI-style function definitions) and `tool_choice`/`tool_choice_option`. Granite models benefit from a system prompt instructing tool-call format.
- **Model IDs (free-tier relevant):** `ibm/granite-4-h-small`, `meta-llama/llama-3-3-70b-instruct`, `meta-llama/llama-4-maverick-17b-128e-instruct-fp8`, `openai/gpt-oss-120b`, `mistralai/mistral-small-3-1-24b-instruct-2503` (per third-party aggregator; official model catalog shows broader set). Context 128K–131K per third party.

## Model evidence

| Lead/model | Official evidence and exact name/ID | Capabilities and limits | Offer/pricing finding |
|---|---|---|---|
| Granite 4 H Small | Listed in IBM pricing model table as `granite-4h-small` (IBM), pay-as-you-go USD 0.0636/1M input, 0.265/1M output. Third-party aggregator lists `ibm/granite-4-h-small`, 131K context, chat. | Context 131K per third party; max output **Unknown**. Tool calling **Unknown** for this specific ID (Granite family supports tool calling per IBM docs). | Available under Free Toolbox allowance (300K tokens/month) per pricing page "Free" tier; pay-as-you-go price applies beyond free allowance. |
| Llama 3.3 70B Instruct | IBM pricing table: `llama-3-3-70b-instruct` (Meta), USD 0.7526/1M. Third-party: `meta-llama/llama-3-3-70b-instruct`, 131K context, chat. | Context 131K per third party; max output **Unknown**. | Free Toolbox allowance. |
| Llama 4 Maverick | IBM pricing table: `llama-4-maverick-17b-128e-instruct-fp8` (Meta), USD 0.371/1M input, 1.484/1M output. Third party: same ID, 131K context, vision. | Context 131K; vision supported per third party. | Free Toolbox allowance. |
| GPT-OSS 120B | IBM pricing table: `gpt-oss-120b` (OpenAI), USD 0.159/1M input, 0.636/1M output. Third party: `openai/gpt-oss-120b`, 131K context, chat. | Context 131K per third party; max output **Unknown**. Tool calling demonstrated in IBM sample notebooks. | Free Toolbox allowance. |
| Mistral Small 3.1 24B | IBM pricing table: `mistral-small-3-1-24b-instruct-2503` (Mistral AI), USD 0.106/1M input, 0.318/1M output. Third party: same ID, 128K context, chat. | Context 128K per third party. Tool calling demonstrated (mistral-large example). | Free Toolbox allowance. |

**Free-credit/allowance distinction:** IBM pricing page lists a **Free** "Toolbox playground" plan: Foundation Models up to 300,000 tokens/month, Machine Learning Tools up to 20 CUH/month, Text Extraction up to 100 documents/month. This is a recurring monthly allowance, not one-time credits. Pay-as-you-go Essentials/Standard plans charge per token beyond the free tier. Third-party aggregator claims 20 CUH/month (vs. 10 CUH/month Studio Lite mentioned in issue); the pricing page itself states 20 CUH/month for the Free plan's ML tools. The issue's "10 CUH Studio Lite" refers to the separate watsonx.ai Studio Lite plan (10 CUH/month for Studio), distinct from the Runtime's 20 CUH/month ML allowance in the Free Toolbox plan. These are separate metering dimensions: tokens (inference) vs. CUH (compute for ML tools/training/deployments).

## Limits, account and regions

- **Rate limit:** Third-party aggregator claims ~2 requests/second on Lite. Official rate-limit values (RPM/TPM/TPD/concurrency) **Unknown** from retrieved materials; not stated on pricing page.
- **Monthly allowance:** 300,000 foundation-model tokens/month (recurring, monthly reset). 20 CUH/month for ML tools. 100 text-extraction documents/month.
- **Account/signup:** Requires IBM Cloud account. Card requirement **unclear/possibly required for identity** (third-party sources disagree: awesome-free-ai-apis says card required; Free Shelf says unknown). Phone verification **Unknown**.
- **Geographic availability:** "Not offered in some countries" per Free Shelf; exact supported-country list **Unknown**. IBM Cloud regions include us-south, eu-de, jp-tok, etc.; model availability may vary by region.
- **Inactivity deletion:** Lite services are deleted after 30 days of inactivity (per Free Shelf, verified 2026-12-16 on official page).
- **Expiry:** Ongoing Lite plan, no published end date (per Free Shelf). The 300K token allowance is recurring monthly.
- **Unspecified limit fields:** Per-model quotas, RPM/TPM/TPD, concurrency, exact reset schedule, max output tokens, context limits per model **Unknown** from official sources (third-party values only).

## Privacy, data handling and use restrictions

- IBM Cloud / watsonx.ai terms govern data handling. Official privacy policy and terms of service pages were not retrieved (IBM docs returned 403). Specifics on retention, training use, and commercial-use terms **Unknown** from retrieved materials.
- IBM enterprise positioning implies commercial use is supported on paid plans; whether the Free Toolbox plan permits commercial use is **Unknown** and must be verified against IBM Cloud terms before any commercial deployment.
- Data residency depends on selected region; model inference data handling per IBM's data processing terms **Unknown** from retrieved materials.

## Contradictions, negative evidence and limits of this check

1. IBM official docs (ibm.com/docs) returned HTTP 403 for the signing-up and Studio-plans pages; key facts rely on IBM pricing page (accessible) and third-party aggregators. Direct verification of Studio Lite vs. Runtime Lite CUH distinction could not be completed against official docs.
2. Third-party sources disagree on card requirement (card required vs. unknown) and on CUH figure (10 vs. 20). The IBM pricing page itself states 20 CUH/month for the Free plan's ML tools, so the 20 figure is authoritative for the Toolbox plan; the 10 CUH/month is a separate Studio Lite plan not confirmed here.
3. OpenAI compatibility is not native; Goober Swarm would need a translation layer (LiteLLM) or a native adapter, increasing integration cost.
4. No live API calls, signup, or credential use performed. Model IDs and context limits come from third-party aggregators, not an official live model list.
5. Geographic availability and card/phone requirements remain unknown.

## Official sources

- IBM watsonx.ai product page: https://www.ibm.com/products/watsonx-ai (checked 2026-12-24)
- IBM watsonx.ai pricing page (Free Toolbox plan, model tables): https://www.ibm.com/products/watsonx-ai/pricing (checked 2026-12-24)
- IBM watsonx.ai API reference (credentials, text chat): https://cloud.ibm.com/apidocs/watsonx-ai (referenced; not fully retrieved)
- IBM docs — agent-driven chat / tool calling: https://dataplatform.cloud.ibm.com/docs/content/wsj/analyze-data/fm-api-chat-tools.html (checked 2026-12-24)
- IBM docs — Studio plans (403): https://www.ibm.com/docs/en/watsonx/saas?topic=cloud-watsonxai-studio-plans
- IBM docs — signing up (403): https://www.ibm.com/docs/en/watsonx/saas?topic=tutorials-signing-up-watsonx
- Third-party aggregator (free tier details): https://github.com/RitOnchain/awesome-free-ai-apis/blob/main/providers/ibm-watsonx-ai.md (checked 2026-12-24)
- Third-party freebie listing: https://satira-freebies.pages.dev/offers/ibm-watsonx-ai-lite/ (checked 2026-12-24)

All sources checked on 2026-12-24.

## Minimal API test

Not performed. No credentials were used and no live calls were made, per research constraints. A minimal test would be: obtain an IBM Cloud API key, exchange it for an IAM bearer token, then POST to `https://us-south.ml.cloud.ibm.com/ml/v1/text/chat?version=2024-10-08` with `model_id: "ibm/granite-4-h-small"`, `project_id`, and a short user message; expect a JSON response with `choices[0].message.content` and `usage.total_tokens`. Tool-calling variant would include a `tools` array. This is feasible on the Free Toolbox plan within the 300K token allowance provided the account is provisioned in a supported region and no card/payment is triggered.

## Conclusion

IBM watsonx.ai qualifies as a hosted inference/API provider prospect. It offers a **recurring monthly free allowance** (300,000 tokens/month + 20 CUH/month + 100 documents/month) under the Free Toolbox plan, with a native REST chat API supporting streaming and tool calling. However, it is **not OpenAI-compatible natively** (requires LiteLLM/proxy), requires an IBM Cloud account with possible card/identity friction and geographic restrictions, and official docs were partially inaccessible (403). Privacy/commercial-use terms and exact rate limits remain unknown. Classification: **FREE_LIMITED** (recurring free allowance with account/region/card friction and non-native API requiring an adapter; not a drop-in OpenAI-compatible provider). Free API use is viable only with an adapter and only after verifying region availability, card requirements, and commercial-use terms. Do not route a Goober to it without an IBM Cloud account provisioned in a supported region and a native adapter or LiteLLM proxy.
