# AI Technical Writer & Knowledge Base Engineer

> Open-source, self-hosted AI technical writing and knowledge-base engineering platform for OpenAPI/code ingestion, documentation drift detection, style-guide linting, and HITL-gated publishing.

**Roadmap Stage:** Phase 3 — Engineering, Security, Customer & Operational Specialists · **Status:** MVP Workbench Released (`v1.0.0`)

## Core Capabilities

- **Source & OpenAPI Ingestion (`/api/v1/ingestion`):** Tracks OpenAPI specs, code changelogs, and release notes mapped to target Markdown docs.
- **Documentation Drift Detection (`/api/v1/drift`):** Compares code symbols/endpoints against documented symbols to surface undocumented API changes and suggested Markdown patches.
- **Deterministic Style-Guide Linter (`/api/v1/style-lint`):** Flags dismissive adverbs, passive voice, broken relative links, untyped code fences, and long sentences with composite quality scoring.
- **HITL Editorial Publishing Gate (`/api/v1/publishing`):** Drafts doc PRs and enforces an explicit HTTP `409 Conflict` Human-in-the-Loop technical-writer approval gate before publishing.
- **Cryptographic Audit Trail & Token/PII Scrubbing (`/api/v1/audit`):** SHA-256 hash-chained audit ledger with chain verification plus deterministic token/PII redaction (`redact_pii`) prior to cloud LLM fallback.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the domain module plan.

## License

Licensed under the [MIT License](LICENSE).
