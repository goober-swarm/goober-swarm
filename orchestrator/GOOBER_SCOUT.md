# Goober Scout

Goober Scout currently performs provider/model discovery. The target Scout → Goober Prospect pipeline is explicitly opt-in: disabled by default, including manual scans and background publication. The existing implementation still permits manual scans while scheduled discovery is disabled; issue #202 tracks closing that gap and adding the GitHub publishing gate. Discovery now uses a provider-neutral adapter contract (`DiscoverySource`) with a registry of explicitly registered source IDs. The implemented adapter is the public OpenRouter model catalogue; additional provider adapters can be registered without changing Scout's candidate pipeline. Catalogue rows are untrusted leads, not verified provider terms or capability claims. Source adapters return normalized hints only and cannot classify models as free or authorize routing.

## Modes and approval

- `discovery`: import catalogue candidates only; create no Goober profiles.
- `suggest` (default): create proposed profiles for human review.
- `auto`: currently remains approval-gated. A `:free` model ID, catalogue pricing hints, or a successful reachability probe do not prove recurring pricing, provider terms, or model quality. Auto-approval is blocked until trusted pricing/terms verification and a passing benchmark are connected. The report includes `auto_blocked`; candidates remain proposed.
- Experimental isolated evaluation is not yet implemented as a separate mode.

Human approval is an explicit operator action. Only supported OpenCode/OpenRouter model families can enter the dynamic roster; unsupported runtime families are marked blocked. Discovery never installs a CLI or sends private repository content to a provider.

## Configuration

The current JSON configuration is stored at `~/.config/goober/discovery.json`:

```json
{
  "enabled": false,
  "schedule": "weekly",
  "mode": "suggest",
  "limits": {
    "max_models_per_scan": 30,
    "max_candidates_per_run": 10,
    "max_runtime_seconds": 60
  }
}
```

Supported schedules are `hourly`, `daily`, and `weekly`. Invalid or absent settings fall back to safe defaults. A manual scan is available while scheduled discovery is disabled.

## Durability and concurrency

Manual and scheduled scans share a non-blocking process lock. A second scan is reported as skipped rather than racing registry writes. Candidate decisions and configuration updates are rejected with HTTP 409 while a scan is active. State is written to a same-directory temporary file, flushed and fsynced, atomically replaced, and followed by a directory fsync. Persistence errors are surfaced.

The audit tail and scan state are stored in the same JSON file. Registry candidates are independently persisted with deterministic IDs, so a process interruption partway through a scan does not create duplicate candidate identities on the next scan.

## Current limitations

- OpenRouter is the only implemented discovery source; the adapter seam is in place, but adapters for other providers, official pricing/terms ingestion, GitHub releases, and Hugging Face ingestion remain outstanding.
- The capability probe checks only basic chat-completions reachability. It does not verify pricing, terms, tool use, streaming, or model quality.
- The ten benchmark definitions and adjudication recorder exist, but no end-to-end model benchmark runner is connected.
- Automatic candidate registration and the isolated experimental mode remain disabled pending those evidence and sandbox gates.
- The Goober-dex now includes a Scout tab for settings, manual scans, candidate review, and audit history. Provider-neutral ingestion, official pricing/terms verification, and benchmark integration remain outstanding.


## Provider evidence records

The orchestrator exposes authenticated `/api/provider-evidence` endpoints backed by
`evidence_store.py`. Evidence types are pricing, quotas, terms, regions, and retention.
Every record captures the provider (and optional model), a bounded claim, HTTPS source URL,
source title/locator, SHA-256 digest of the reviewed source snapshot, creation time, and
mandatory expiry. Submitted evidence starts **unverified**. A separate review action records
the reviewer's supplied identifier, timestamp, decision, and rationale. Expired records are
reported with effective status `expired` and cannot be verified; add a fresh record instead.

The evidence API never fetches a submitted URL, so recording a link cannot trigger server-side
requests or SSRF. URL syntax is restricted to public HTTPS DNS names. The JSON store is written
atomically with owner-only permissions and fails closed on corrupt existing state.

Important: the reviewer field is an attestation record, not an identity-provider signature or
cryptographic proof of employment. This feature does not grant provider/model verified status,
change cost classifications, authorize routing, or enable Scout auto-approval. Those decisions
still require separately implemented identity/RBAC controls, policy checks, and passing
end-to-end benchmark evidence.


### Evidence coverage and supersession

`GET /api/provider-evidence/readiness?provider_id=...` (optionally with `model_id=...`) reports the latest evidence status for each of the five evidence types. A model-specific record overrides provider-wide evidence for that type; otherwise provider-wide evidence applies. A newer unverified, rejected, or expired record supersedes an older record in the same scope, so stale approval cannot silently survive a correction or expiry. The response is explicitly advisory and does not change registry verification, pricing classification, routing, or candidate approval.


### Benchmark API and trust boundary

The authenticated benchmark API exposes versioned case definitions at `GET /api/benchmarks/cases`, synthetic data-only fixtures at `GET /api/benchmarks/fixtures`, and aggregate recorded results at `GET /api/benchmarks`. `POST /api/benchmarks/runs` accepts explicit adjudications plus independent per-case measurements, with zero-cost default and bounded cost/runtime ceilings. Adjudication and measurement case IDs must match exactly. The endpoint only records supplied results; it never invokes a provider, model, shell, or candidate code. Raw prompts, responses, and evidence text are not persisted. Recorded scores remain externally supplied attestations, not automatic model-quality certification or Scout approval.

Benchmark history writes are serialized within the process, reject symlink/non-regular-file reads, and use owner-only temporary files, file fsync, atomic replacement, and directory fsync. This is process-local serialization, not a cross-process locking protocol.
\n\n## Scout → Goober Prospect workflow\n\nProvider discovery creates research leads, never approved Goobers. The canonical public research record is one GitHub issue per provider, labelled `prospect`; multiple models and endpoints belong in that provider's issue. The structured registry remains the operational data layer and is not replaced by issue bodies.\n\nUse the repository's native GitHub Status field, not labels, for workflow: Backlog (new lead/default), In progress (research), Ready (evidence checked/vetted), In review (human decision), Blocked (stale evidence or cannot proceed), Done (completed/rejected; rejected prospects are closed). Vetted does not mean approved for the roster. A separate explicit human decision is required for roster promotion.\n\nThe canonical form is `.github/ISSUE_TEMPLATE/new-llm-candidate.yml`. It requires explicit Unknown values for unknown information, direct evidence URLs, and separation of claims from verified facts. Never use colon-separated labels or lifecycle labels.\n\nThe native Status migration for the autonomous issue bridge is tracked by #219. Until it is implemented, the bridge still uses its legacy lifecycle-label implementation; keep the bridge disabled rather than mixing the two conventions.\n