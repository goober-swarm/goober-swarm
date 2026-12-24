# Ollama Cloud provider prospect research

**Research status:** Evidence recorded; not an approval or roster change  
**Last checked:** 2026-12-24  
**Scope:** Ollama Cloud hosted inference service, prompted by the unverified lead in issue #110 (Row 44: "Cloud starter models"); one prospect per provider identity, not per model.

## Summary

Ollama Inc. operates **Ollama Cloud**, a hosted inference service with its own API endpoints, API keys, usage-based pricing, plans, and terms. It is distinct from the local Ollama runtime/CLI: local models run on the user's hardware, while `:cloud` models and `https://ollama.com` API calls run inference on Ollama's hosted infrastructure. It is not only a CLI, local model, reseller, or compute platform.

No universal permanent free allowance for all cloud models was found in the official pricing page, cloud docs, cloud FAQ, or terms checked. The published Pay as you go plan is **$0/month with no subscription and no service fee, but cloud model usage is billed per token**. Included usage credits exist on Pro, Max, and Team paid plans. The lead's phrase "Cloud starter models" is not an official model category or starter-quota list in the sources checked; which models or amounts the lead refers to is **Unknown**. This is an evidence record only.

## Provider identity and API

- **Provider/service identity:** Ollama Cloud, operated by Ollama Inc. (named in Terms of Service and Privacy Policy).
- **Canonical public domain:** `https://ollama.com/`; documentation at `https://docs.ollama.com/`.
- **Legal entity:** Ollama Inc.
- **Product/API type:** Hosted inference API for cloud-enabled Ollama models, plus local Ollama server support. Native Ollama API, OpenAI-compatible API subset, and Anthropic-compatible client endpoint.
- **API base URLs (direct cloud):**
  - Ollama native API: `https://ollama.com/api`
  - OpenAI compatibility: `https://ollama.com/v1`
  - Anthropic client base URL: `https://ollama.com` (client appends `/v1/messages`)
  - Local Ollama server equivalent: `http://localhost:11434/api` and `http://localhost:11434/v1`
- **Authentication:** Direct cloud access uses an Ollama API key sent as `Authorization: Bearer $OLLAMA_API_KEY`. Through an installed local Ollama server, `ollama signin` authenticates cloud model requests without passing an API key.
- **OpenAI compatibility:** Supported for a subset of the OpenAI API via `https://ollama.com/v1`, including `/v1/chat/completions` and stateless `/v1/responses`. The docs state stateful Responses and custom/freeform tool-call replay are not supported. Official Python and JavaScript libraries are linked.
- **CLI/clients:** Official Ollama app/CLI and local server; OpenAI-compatible SDK clients directly against `https://ollama.com/v1`; Anthropic-compatible clients. Other third-party client support is **Unknown**.

## Model evidence

The official cloud model library is dynamic at `https://ollama.com/search?c=cloud`; the fetched index did not enumerate a static list. A few model IDs also appear in the official cloud models docs (e.g., `gemma4`, `clef`); the full library list is **Unknown**. Cloud model IDs can also be listed via the tags endpoint: `curl https://ollama.com/api/tags` (local: `curl http://localhost:11434/api/tags`). The official pricing page publishes exact model identifiers and per-million-token rates (input, cached input, and output). Cloud model context lengths and maximum output limits were not published in the pricing/API pages checked; those per-model fields are **Unknown** here and must be read from each model page if needed.

| Exact model ID (pricing page) | Input USD / 1M tokens | Cached input USD / 1M tokens | Output USD / 1M tokens |
|---|---:|---:|---:|
| `beam` | $0.125 | $0.015 | $0.40 |
| `clef` | $0.24 | - | - |
| `clef-2` | $0.24 | - | - |
| `deepseek-v4.1-flash` | $0.30 | $0.006 | $1.20 |
| `deepseek-v4.1-flash` (Off-Peak) | $0.15 | $0.003 | $0.60 |
| `deepseek-v4-pro` | $1.32 | $0.044 | $3.96 |
| `deepseek-v4-pro` (Off-Peak) | $0.66 | $0.022 | $1.98 |
| `ergo` | $1.10 | $0.033 | $3.30 |
| `gemma4` | $0.14 | $0.05 | $0.40 |
| `glm-5.4` | $1.40 | $0.26 | $4.40 |
| `glm-5.3` | $1.40 | $0.26 | $4.40 |
| `glm-5.3-flash` | $0.15 | $0.03 | $0.50 |
| `glm-5.2` | $1.40 | $0.26 | $4.40 |
| `gpt-oss:120b` | $0.15 | $0.014 | $0.60 |
| `gpt-oss:20b` | $0.07 | $0.035 | $0.30 |
| `hy4` | $0.834 | $0.042 | $2.501 |
| `inkling-2-small` | $0.30 | $0.03 | $1.00 |
| `kimi-k3.1-pro` | $2.00 | $0.20 | $10.00 |
| `kimi-k3` | $3.00 | $0.30 | $15.00 |
| `kimi-k2.7-code` | $0.95 | $0.19 | $4.00 |
| `kimi-k2.6` | $0.95 | $0.16 | $4.00 |
| `mimo-v2.6-flash` | $0.14 | $0.0028 | $0.28 |
| `mimo-v2.6-pro` | $0.435 | $0.0036 | $0.87 |
| `minimax-m3.1-flash` | $0.15 | $0.015 | $0.60 |
| `minimax-m3` | $0.60 | $0.12 | $2.40 |
| `mistral-large-4` | $0.70 | $0.07 | $2.10 |
| `muse-spark-open` | $1.25 | $0.15 | $4.25 |
| `nemotron-3.5-super` | $0.19 | $0.025 | $0.63 |
| `nemotron-3-super` | $0.015 | $0.015 | $0.60 |
| `nemotron-3-ultra` | $0.10 | $0.10 | $3.00 |

A `-` in the cached input or output column means the pricing page does not list a separate rate for that column.

- **"Cloud starter models" lead:** Exact starter model IDs and any starter allowance are **Unknown**; no official starter-model tier appears in pricing, cloud docs, or FAQ checked.
- **Capabilities:** Pricing FAQ says cloud models trained to support tools are tested for tool calling and real agent workflows. The OpenAI-compatibility page mentions web search tool support for `/v1/responses` when available to the account. Per-model vision/reasoning/capability support is **Unknown** here.

## Pricing, quotas, limits and account requirements

- **Pay as you go ($0/month):** No subscription, no service fee, 3 concurrent requests, run local models unlimited, cloud models billed per token. This is not a free-token allowance for cloud models.
- **Pro:** `$200 billed annually` shown on pricing page; `$60` of usage credits per month; 3 concurrent requests; access to larger pro models; includes Pay as you go features.
- **Max:** `$300` of usage credits per month; 10 concurrent requests; early access to newest models; includes Pro features.
- **Team:** Starts at `$500/month`, unlimited users, `$1,000` of usage credits included monthly, shared team balance; owned usage beyond included credits billed as you go.
- **Credits/rollover:** Included monthly usage resets on the subscription's monthly anniversary and does not roll over. Purchased usage credits work on every plan, including Pay as you go, and expire one year after being added to the account (Terms §6).
- **Concurrency/queueing:** Pay as you go and Pro: 3 concurrent requests; Max and Team: 10. Requests beyond the concurrency limit are queued; if the queue is full, requests are rejected until a slot opens. Exact queue time limit is **Unknown**.
- **Rate limits:** RPM, RPD, TPM, TPD, and per-model limits are not published in the official pricing/FAQ/API pages checked → **Unknown**.
- **Off-peak pricing:** Pricing page states off-peak pricing applies outside 12:00–18:00 UTC on weekdays and all day on weekends; the table lists explicit off-peak rows for `deepseek-v4.1-flash` and `deepseek-v4-pro`. Other models' off-peak behavior is not separately listed.
- **Accounts:** One account per person; multiple Ollama accounts are not allowed (Pricing FAQ; Terms §4). Payment processing is via Stripe (Terms §6; Privacy Policy).
- **Age eligibility:** Terms §2 states at least 18 years old. Privacy Policy §9 says services are intended for 18+, but also represents at least 13 or parent/guardian consent for a minor dependent's use — a contradiction.
- **Signup geography/regions:** No supported-country list or explicit blocked regions found → **Unknown**. Hosting is primarily in the United States, and Ollama may route to Europe for capacity.
- **Card/phone requirements:** Stripe payment information is required for paid plans/credits; whether signup or free Pay as you go requires a card on file, and whether phone verification is required, is **Unknown**.

## Privacy, data handling and legal restrictions

- **Prompts/responses:** Ollama states a zero data retention (ZDR) policy for cloud models: prompts and responses are processed transiently to provide the service, are not logged or stored, and are never used to train models. Support requests are handled to resolve the issue and not used for training. Local models do not leave the user's device.
- **Collected data:** Account information (name, email, user ID, password), payment information processed by Stripe, support communications, device/browser metadata, IP address and general location, cookies, model download metadata, and limited usage metadata not containing prompt/response content.
- **Subprocessors/hosting:** Stripe for payments; cloud infrastructure providers; model inference providers including NVIDIA Cloud Providers (NCPs). Ollama says partners must meet no-logging, no-training, and zero-data-retention policies. Primary hosting is US; possible route to Europe.
- **Retention:** Account data retained while active and deleted on request subject to legal obligations; billing records retained per tax/accounting law; support communications retained until resolved then archived/deleted; metadata retained as needed then deleted or de-identified. Specific retention durations are **Unknown**.
- **Sale/cross-context advertising:** Privacy Policy says Ollama does not sell personal information and does not share it for cross-context behavioral advertising. CCPA/CPRA and GDPR rights are described; account deletion available via settings/profile.
- **Security/compliance certifications:** No SOC 2, ISO 27001, HIPAA, or similar certification is stated in sources checked → **Unknown**.
- **Commercial use:** No clause found that bans commercial use of outputs; Terms §7 says users retain ownership of created content and grant Ollama a limited license to process it solely to provide the Service. Terms §4 prohibits using services to develop competing products, reverse engineering, automated access without permission, and creating multiple accounts to circumvent restrictions. Terms §5 confirms inputs/outputs are not used for training. §10 allows suspension/termination for violations, fraud/illegal activity, or any reason with notice. §12 liability is capped at amounts paid in the prior 12 months or $100 where no payment obligation exists. §14 requires binding AAA arbitration in San Francisco with a class-action waiver; California law governs.
- **Data breach:** Privacy Policy says applicable supervisory authorities are notified no later than 72 hours after awareness unless unlikely to pose risk.

## Contradictions, negative evidence and limits of this check

1. **Lead's "Cloud starter models" and starter quota:** No official starter-model list or universal free starter allowance was found. Pay as you go is $0/month but cloud usage is per-token; Pro/Max/Team use paid plans with included monthly credits. Whether any limited-time or account-specific starter promotion exists is **Unknown** and not verified here.
2. **"Free plan" claims from third-party lists:** Official pricing has no permanent free cloud-token tier; a $0 Pay as you go plan with pay-per-token usage is not the same as free usage. Third-party claims were not treated as authoritative.
3. **Age eligibility contradiction:** Terms state 18+; Privacy Policy mentions 13+ with parent/guardian consent.
4. **Rate limits unknown:** No published RPM/RPD/TPM/TPD figures in checked official sources.
5. **Geographic availability unknown:** No public country allow/block list found; hosting/transfer regions differ from signup eligibility.
6. **Model context/output/capabilities unknown:** Pricing page gives IDs and prices, not context windows or maximum output; dynamic cloud model library was not enumerable from the fetched index.
7. **No live probes or credentials:** No API calls, signup, payment, or credential use was performed. Pricing and plan details can change.

## Official sources

All sources checked on 2026-12-24.

- Cloud overview and API endpoints: https://docs.ollama.com/cloud
- API introduction, base URLs and authentication: https://docs.ollama.com/api/introduction.md
- OpenAI compatibility: https://docs.ollama.com/api/openai-compatibility.md
- Cloud FAQ (ZDR, hosting, accounts): https://docs.ollama.com/cloud/faq
- Pricing, plans, model rates and concurrency: https://ollama.com/pricing
- Cloud model library: https://ollama.com/search?c=cloud
- Cloud models docs (model names, tags endpoint): https://docs.ollama.com/cloud/models
- Terms of Service (Aug 2026): https://ollama.com/terms
- Privacy Policy (Mar 2026): https://ollama.com/privacy

## Conclusion

Ollama Cloud qualifies as an independently useful hosted API provider prospect: it has its own identity, endpoints, authentication, model IDs, pricing, plans, and terms, and is not merely the local Ollama runtime or a reseller. However, it is **not verified as a free provider**: cloud usage is pay-per-token, and the lead's "Cloud starter models" claim remains unverified with exact starter model IDs/amounts **Unknown**. No roster changes, provider approval, or automatic model promotion were made. Next step: a human reviewer or follow-up verification should check the cloud model library and any account-specific starter promotion if that claim must be resolved; otherwise retain as a paid/freemium-candidate prospect and do not add to the free roster.
