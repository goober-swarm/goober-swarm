# ModelScope provider prospect research

**Research status:** Evidence recorded; not an approval or roster change  
**Last checked:** 2026-12-24  
**Scope:** ModelScope API-Inference service, prompted by issue #206 (issue #110 Rows 29–30); one prospect per provider, not per model.

## Summary

ModelScope (魔搭) is Alibaba's model hub/community offering an OpenAI-compatible hosted inference API ("API-Inference") rather than only a CLI, runtime, local model, reseller, or compute platform. It is operated by Alibaba and serves organization-prefixed model IDs (e.g. `Qwen/Qwen3.5-27B`) behind an OpenAI-compatible endpoint. Access requires a ModelScope account bound to a verified Alibaba Cloud account (real-name verification), with no credit card but a phone/Alibaba account requirement. A free daily allowance is documented by third parties (2,000 requests/day total, ≤500/model), but official docs are JavaScript-rendered and could not be fully retrieved; terms state API-Inference is non-commercial. This is an evidence record only.

## Provider identity and API

- **Provider/service identity:** ModelScope (魔搭社区), an open-source model community and hosted inference service operated by Alibaba. Distinct from model publishers (Qwen, DeepSeek, etc.) and from Alibaba Cloud Model Studio/DashScope.
- **Canonical public domain:** `https://modelscope.cn/` (China) and `https://modelscope.ai/` (international). API host: `api-inference.modelscope.cn` (China) or `api-inference.modelscope.ai` (international).
- **Legal entity:** Alibaba (Alibaba Cloud / ModelScope). Exact registered entity not stated in retrieved materials; **Unknown** specifics.
- **Product/API type:** Hosted OpenAI-compatible inference API (API-Inference) over community models; also model hosting/demos.
- **API base URL:** `https://api-inference.modelscope.cn/v1` (China) / `https://api-inference.modelscope.ai/v1` (international).
- **API/authentication:** OpenAI-compatible chat-completions and Responses API; bearer token = ModelScope access token. Native Responses documented for Qwen3.5. Anthropic Messages in beta.
- **Clients:** OpenAI Python SDK documented via third parties; coding assistants (Cursor, Codex, Claude Code) documented by third parties. Official client support list **Unknown**.

## Model evidence

| Lead/model | Official evidence and exact name/ID | Capabilities and limits | Offer/pricing finding |
|---|---|---|---|
| Qwen3-32B (`Qwen/Qwen3-32B`) | **Not confirmed** in retrieved materials. The freellm third-party list does not include `Qwen/Qwen3-32B`; it lists `Qwen/Qwen3.5-27B` and `Qwen/Qwen3.8-27B`. ModelScope retires IDs as new models are added. Official model page not retrieved. | Context/output limits **Unknown** for this ID. | No official pricing; API-Inference is free allowance-based, not priced per token. Availability **Unverified**. |
| DeepSeek V4.1 Flash (`deepseek-ai/DeepSeek-V4.1-Flash`) | Listed in third-party freellm directory as `deepseek-ai/DeepSeek-V4.1-Flash` with 8K context, free tier, chat. Not confirmed on official ModelScope pages (docs JS-rendered). | Context 8K per third-party; max output **Unknown**. | Free allowance (part of 2,000 RPD total). |
| Other/current models | Third-party directory lists 35 free models (Qwen, DeepSeek, GLM, MiniMax, StepFun, InternVL, ERNIE, Mistral, etc.) with organization-prefixed IDs. Official catalog not retrieved. | Context range 8K–1.0M per third party. | Free allowance-based; no per-token price published in retrieved sources. |

**Free-credit/allowance distinction:** Third parties document 2,000 requests/day total per account, ≤500/model/day, dynamic. Whether this is recurring, trial-only, promotional, or subject to change is **Unknown** from official sources. No credit card required. Models.dev publishes a zero input/output price for listed ModelScope models, but that is a gateway cost-metadata convention, not an official price.

## Limits, account and regions

- **Rate limit metrics documented (third party):** 2,000 RPD total per account, ≤500 RPD per model, dynamic. RPM/TPM/TPD/concurrency **Unknown** from official sources.
- **Account/signup:** Requires ModelScope account bound to a verified Alibaba Cloud account (real-name verification). Chinese phone or Alibaba account. No credit card. Geographic availability **Unknown**; service China-hosted, high latency outside APAC.
- **Unspecified limit fields:** RPM, TPM, TPD, concurrency, expiry/reset schedule, max output tokens **Unknown**.

## Privacy, data handling and use restrictions

- Official docs state API-Inference itself is non-commercial ("API-Inference 本身为非商业化"). Commercial-use suitability is therefore restricted per official statement.
- Data logging, retention, training use, privacy policy details **Unknown** from retrieved materials (official policy pages not retrieved).

## Contradictions, negative evidence and limits of this check

1. Official ModelScope documentation pages are JavaScript-rendered and could not be retrieved as static text; key facts above come from a third-party gateway doc (AISIX) and a third-party aggregator (freellm.net), not direct official pages. Must be verified against official docs before any decision.
2. Third-party lists 35 free models, but official catalog could not be confirmed; ModelScope retires IDs, so availability changes.
3. `Qwen/Qwen3-32B` from issue #110 is not present in the third-party model list checked; its availability is unverified.
4. Free allowance figures (2,000 RPD) are third-party claims; official limits page could not be read.
5. No live API calls, signup, or credential use performed.

## Official sources

- ModelScope home (CN): https://modelscope.cn/
- ModelScope home (intl): https://modelscope.ai/
- API-Inference intro (CN, JS-rendered): https://www.modelscope.cn/docs/model-service/API-Inference/intro
- API-Inference limits (CN, JS-rendered): https://www.modelscope.cn/docs/model-service/API-Inference/limits
- Access tokens: https://modelscope.cn/my/myaccesstoken
- AISIX gateway provider doc (third party, concrete base URL/auth): https://docs.api7.ai/ai-gateway/providers/modelscope
- Third-party aggregator (third party): https://freellm.net/providers/modelscope

All sources checked on 2026-12-24.

## Conclusion

ModelScope qualifies as a hosted inference/API provider prospect (not merely a CLI/runtime/local model/reseller/compute platform). It offers an OpenAI-compatible API with a free daily allowance, but access requires Alibaba account binding and real-name verification, and official docs state API-Inference is non-commercial. Exact model IDs from issue #110 (Qwen3-32B) are not confirmed; DeepSeek V4.1 Flash appears only in third-party lists. Quotas, privacy, and terms need direct official verification. This is an evidence record only: no roster changes, provider approval, or issue-status transition made.
