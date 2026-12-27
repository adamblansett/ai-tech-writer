# AI Technical Writer & Knowledge Base Engineer

> Open-source, self-hosted AI technical writing and knowledge-base engineering platform for OpenAPI/code ingestion, documentation drift detection, style-guide linting, and HITL-gated publishing.

**Roadmap Stage:** Phase 3 — Engineering, Security, Customer & Operational Specialists · **Status:** Production Hardened (`v1.2.0`)

## Core Capabilities

- **Source, OpenAPI & GitHub PR Webhook Ingestion (`/api/v1/ingestion`):** Tracks OpenAPI specs, code changelogs, release notes, and HMAC-SHA256 signed GitHub PR webhooks (`/api/v1/ingestion/webhooks/github-pr`) that auto-draft 409-gated doc PRs on API changes.
- **Documentation Drift Detection (`/api/v1/drift`):** Compares code symbols/endpoints against documented symbols to surface undocumented API changes and suggested Markdown patches.
- **Deterministic Style-Guide & Glossary Linter (`/api/v1/style-lint`):** Flags dismissive adverbs, passive voice, glossary violations, broken relative links, untyped code fences, and long sentences with composite quality scoring.
- **HITL Editorial Publishing Gate (`/api/v1/publishing`):** Drafts doc PRs and enforces an explicit HTTP `409 Conflict` Human-in-the-Loop technical-writer approval gate before publishing.
- **Scheduled Celery Beat Workers (`/api/v1/workers`):** Runs periodic OpenAPI drift scan sweeps, glossary & Markdown style-guide lint sweeps, stale changelog / pending editorial PR SLA checks, and SHA-256 audit-chain verifications with RBAC-protected manual trigger (`POST /api/v1/workers/tasks/{task_key}/run`) and offline eager/inline test execution.
- **Prometheus Observability (`GET /metrics`):** Rate-limit-exempt Prometheus 0.0.4 metrics endpoint exposing HTTP request counts/latency, open drift & style-violation gauges, HITL approval & HTTP 409 blocked counters, worker run counters, and a live SHA-256 audit-chain integrity gauge.
- **Cryptographic Audit Trail & Token/PII Scrubbing (`/api/v1/audit`):** SHA-256 hash-chained audit ledger with live tamper verification plus deterministic token/PII redaction (`redact_pii`) prior to cloud LLM fallback.
- **End-to-End Verification (`frontend/e2e`):** Deterministic Chromium Playwright E2E test suite (`npm run test:e2e`) wired into GitHub Actions CI.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the domain module plan.

## License

Licensed under the [MIT License](LICENSE).
