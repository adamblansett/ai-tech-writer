import hashlib
import hmac
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.pii import redact_pii
from app.main import create_app


@asynccontextmanager
async def _client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    db_file = tmp_path / "ai_tech_writer_test.db"
    cfg = Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        auto_seed_demo_data=True,
    )
    app = create_app(cfg)
    transport = ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield client


async def test_tech_writer_ingestion_drift_and_style_lint(tmp_path: Path) -> None:
    async with _client(tmp_path) as client:
        summary = await client.get("/api/v1/dashboard/summary")
        assert summary.status_code == 200
        assert summary.json()["indexed_sources"] == 2
        assert summary.json()["open_drift_findings"] == 2

        src = await client.post(
            "/api/v1/ingestion",
            json={
                "source_name": "auth-openapi.yaml",
                "source_type": "openapi_spec",
                "version_tag": "v3.1.0",
                "target_doc_path": "docs/auth.md",
                "excerpt": "Added POST /v1/tokens/revoke",
            },
        )
        assert src.status_code == 201

        drift = await client.post(
            "/api/v1/drift/scan",
            json={
                "doc_path": "docs/auth.md",
                "code_symbols": ["POST /v1/tokens/revoke", "GET /v1/tokens/me"],
                "documented_symbols": ["GET /v1/tokens/me"],
            },
        )
        assert drift.status_code == 201
        findings = drift.json()
        assert len(findings) == 1
        assert findings[0]["endpoint_or_symbol"] == "POST /v1/tokens/revoke"

        lint = await client.post(
            "/api/v1/style-lint/check",
            json={
                "doc_path": "docs/auth.md",
                "markdown_content": "You can simply run the token command here.\n```\ncurl /x\n```",
            },
        )
        assert lint.status_code == 201
        assert lint.json()["status"] == "flagged"
        assert lint.json()["issues_count"] >= 2


async def test_tech_writer_hitl_editorial_gate_and_audit(tmp_path: Path) -> None:
    async with _client(tmp_path) as client:
        pr = await client.post(
            "/api/v1/publishing/prs",
            json={
                "title": "docs(auth): document revoke endpoint",
                "doc_path": "docs/auth.md",
                "notes": "Add POST /v1/tokens/revoke curl example.",
            },
        )
        assert pr.status_code == 201
        pr_id = pr.json()["id"]

        blocked = await client.post(f"/api/v1/publishing/prs/{pr_id}/publish")
        assert blocked.status_code == 409

        approved = await client.post(
            f"/api/v1/publishing/prs/{pr_id}/approve",
            json={"approved_by": "Staff Technical Writer"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"

        published = await client.post(f"/api/v1/publishing/prs/{pr_id}/publish")
        assert published.status_code == 200
        assert published.json()["status"] == "published"

        verify = (await client.get("/api/v1/audit/verify")).json()
        assert verify["valid"] is True
        assert verify["total_entries"] >= 4


def test_tech_writer_secret_and_pii_redaction() -> None:
    sample = "Example ghp_SecretToken123456 from author@example.com phone 555-867-5309"
    res = redact_pii(sample)
    assert res.redactions_count == 3
    assert "SecretToken" not in res.redacted_text
    assert "[REDACTED_TOKEN]" in res.redacted_text
    assert "[REDACTED_EMAIL]" in res.redacted_text


async def test_tech_writer_v11_github_pr_webhook_hmac_and_autodraft(tmp_path: Path) -> None:
    db_file = tmp_path / "ai_tech_writer_webhook.db"
    cfg = Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        auto_seed_demo_data=True,
        github_webhook_secret="test-webhook-secret-123",
    )
    app = create_app(cfg)
    transport = ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        api_payload = {
            "repository": "adamblansett/sample-api",
            "pr_number": 42,
            "title": "Add billing webhook router endpoint",
            "head_sha": "abc1234def5678",
            "changed_files": ["backend/app/api/router.py", "docs/openapi.yaml"],
            "diff_summary": "Added POST /v1/billing/webhook with idempotency key support.",
        }
        raw_api = json.dumps(api_payload).encode("utf-8")
        bad_sig = await client.post(
            "/api/v1/ingestion/webhooks/github-pr",
            content=raw_api,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
        )
        assert bad_sig.status_code == 401

        good_sig = "sha256=" + hmac.new(
            b"test-webhook-secret-123", raw_api, hashlib.sha256
        ).hexdigest()
        accepted = await client.post(
            "/api/v1/ingestion/webhooks/github-pr",
            content=raw_api,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": good_sig},
        )
        assert accepted.status_code == 200
        body = accepted.json()
        assert body["status"] == "drafted"
        assert body["hitl_gate"] == "pending_approval"
        assert len(body["api_files_detected"]) == 2
        draft_id = body["drafted_pr_id"]
        assert draft_id is not None

        # Auto-drafted PR must remain locked behind HTTP 409 until HITL approved.
        blocked = await client.post(f"/api/v1/publishing/prs/{draft_id}/publish")
        assert blocked.status_code == 409

        non_api_payload = {
            "repository": "adamblansett/sample-api",
            "pr_number": 43,
            "title": "Fix typo in internal test helper",
            "head_sha": "fedcba9876543",
            "changed_files": ["tests/helper.py"],
            "diff_summary": "Cleaned up whitespace in unit test helper.",
        }
        raw_non_api = json.dumps(non_api_payload).encode("utf-8")
        sig2 = "sha256=" + hmac.new(
            b"test-webhook-secret-123", raw_non_api, hashlib.sha256
        ).hexdigest()
        res2 = await client.post(
            "/api/v1/ingestion/webhooks/github-pr",
            content=raw_non_api,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig2},
        )
        assert res2.status_code == 200
        assert res2.json()["status"] == "indexed_only"
        assert res2.json()["drafted_pr_id"] is None
