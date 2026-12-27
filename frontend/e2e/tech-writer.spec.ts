import { expect, test, type Page } from '@playwright/test';

interface MockState {
  summary: {
    indexed_sources: number;
    open_drift_findings: number;
    flagged_style_docs: number;
    pending_editorial_prs: number;
    published_prs: number;
    avg_style_score: number;
  };
  sources: Array<{
    id: string;
    source_name: string;
    source_type: string;
    version_tag: string;
    target_doc_path: string;
    excerpt: string;
    status: string;
  }>;
  drift: Array<{
    id: string;
    doc_path: string;
    endpoint_or_symbol: string;
    drift_type: string;
    severity: string;
    suggested_patch: string;
    status: string;
  }>;
  styleRuns: Array<{
    id: string;
    doc_path: string;
    issues_count: number;
    score: number;
    findings: string;
    status: string;
  }>;
  prs: Array<{
    id: string;
    title: string;
    doc_path: string;
    diff_summary: string;
    status: string;
    approved_by: string | null;
  }>;
  auditLogs: Array<{
    id: string;
    sequence_num: number;
    actor: string;
    action: string;
    summary: string;
  }>;
}

function createInitialMockState(): MockState {
  return {
    summary: {
      indexed_sources: 2,
      open_drift_findings: 2,
      flagged_style_docs: 1,
      pending_editorial_prs: 1,
      published_prs: 0,
      avg_style_score: 85,
    },
    sources: [
      {
        id: 'src-1',
        source_name: 'payments-api-openapi.yaml',
        source_type: 'openapi_spec',
        version_tag: 'v2.4.0',
        target_doc_path: 'docs/api/payments.md',
        excerpt: 'Added POST /v2/webhooks/replay endpoint and idempotency_key header.',
        status: 'indexed',
      },
      {
        id: 'src-2',
        source_name: 'cli-release-changelog',
        source_type: 'changelog',
        version_tag: 'v1.8.0',
        target_doc_path: 'docs/cli/flags.md',
        excerpt: 'Introduced --sarif output flag and deprecation notice for --legacy-xml.',
        status: 'indexed',
      },
    ],
    drift: [
      {
        id: 'drift-1',
        doc_path: 'docs/api/payments.md',
        endpoint_or_symbol: 'POST /v2/webhooks/replay',
        drift_type: 'undocumented_symbol',
        severity: 'high',
        suggested_patch:
          'Document `POST /v2/webhooks/replay` request schema in `docs/api/payments.md`.',
        status: 'open',
      },
      {
        id: 'drift-2',
        doc_path: 'docs/cli/flags.md',
        endpoint_or_symbol: '--sarif <path>',
        drift_type: 'undocumented_symbol',
        severity: 'medium',
        suggested_patch: 'Add CLI flag reference example for `--sarif reports/out.sarif`.',
        status: 'open',
      },
    ],
    styleRuns: [
      {
        id: 'style-1',
        doc_path: 'docs/quickstart.md',
        issues_count: 1,
        score: 85,
        findings: "Avoid dismissive adverbs ('simply', 'just', 'obviously', 'easily').",
        status: 'flagged',
      },
    ],
    prs: [
      {
        id: 'pr-1',
        title: 'docs(api): document POST /v2/webhooks/replay idempotency contract',
        doc_path: 'docs/api/payments.md',
        diff_summary: '[mock] Drafted endpoint payload table, curl snippet, and 409 behavior.',
        status: 'pending_approval',
        approved_by: null,
      },
    ],
    auditLogs: [
      {
        id: 'audit-2',
        sequence_num: 2,
        actor: 'ai-tech-writer-drift',
        action: 'drift_scan_completed',
        summary: 'Scanned docs/api/payments.md: 1 undocumented symbol(s) found.',
      },
      {
        id: 'audit-1',
        sequence_num: 1,
        actor: 'ai-tech-writer-bootstrap',
        action: 'kb_workspace_seeded',
        summary: 'Seeded OpenAPI/changelog sources, drift findings, style runs, and PR.',
      },
    ],
  };
}

async function installApiMocks(page: Page, state: MockState): Promise<void> {
  await page.route('**/api/v1/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const { pathname } = url;
    const method = req.method();

    if (pathname === '/api/v1/health' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          status: 'ok',
          service: 'ai-tech-writer',
          app_name: 'AI Technical Writer & Knowledge Base Engineer',
          version: '1.2.0',
          environment: 'test',
          llm_provider: 'mock',
        }),
      });
      return;
    }

    if (pathname === '/api/v1/dashboard/summary' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(state.summary),
      });
      return;
    }

    if (pathname === '/api/v1/ingestion' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(state.sources),
      });
      return;
    }

    if (pathname === '/api/v1/drift' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(state.drift),
      });
      return;
    }

    if (pathname === '/api/v1/style-lint' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(state.styleRuns),
      });
      return;
    }

    if (pathname === '/api/v1/style-lint/check' && method === 'POST') {
      const payload = req.postDataJSON() as { doc_path: string; markdown_content: string };
      const findings: string[] = [];
      if (/\b(simply|just|obviously|easily)\b/i.test(payload.markdown_content)) {
        findings.push("Avoid dismissive adverbs ('simply', 'just', 'obviously', 'easily').");
      }
      if (payload.markdown_content.includes('```\n')) {
        findings.push('Fenced code block is missing an explicit language tag.');
      }
      const score = Math.max(40, 100 - findings.length * 15);
      const created = {
        id: `style-${state.styleRuns.length + 1}`,
        doc_path: payload.doc_path,
        issues_count: findings.length,
        score,
        findings: findings.length > 0 ? findings.join(' | ') : 'Clean: meets technical writing standard.',
        status: findings.length > 0 ? 'flagged' : 'passed',
      };
      state.styleRuns = [created, ...state.styleRuns];
      state.summary.flagged_style_docs = state.styleRuns.filter((r) => r.status === 'flagged').length;
      state.summary.avg_style_score =
        Math.round(
          (state.styleRuns.reduce((sum, r) => sum + r.score, 0) / state.styleRuns.length) * 10,
        ) / 10;

      await route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify(created),
      });
      return;
    }

    if (pathname === '/api/v1/publishing/prs' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(state.prs),
      });
      return;
    }

    const approveMatch = pathname.match(/^\/api\/v1\/publishing\/prs\/([^/]+)\/approve$/);
    if (approveMatch && method === 'POST') {
      const prId = approveMatch[1];
      const payload = req.postDataJSON() as { approved_by: string };
      const pr = state.prs.find((item) => item.id === prId);
      if (!pr) {
        await route.fulfill({ status: 404, body: JSON.stringify({ detail: 'Not found' }) });
        return;
      }
      pr.status = 'approved';
      pr.approved_by = payload.approved_by;
      state.summary.pending_editorial_prs = state.prs.filter(
        (item) => item.status === 'pending_approval',
      ).length;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(pr),
      });
      return;
    }

    const publishMatch = pathname.match(/^\/api\/v1\/publishing\/prs\/([^/]+)\/publish$/);
    if (publishMatch && method === 'POST') {
      const prId = publishMatch[1];
      const pr = state.prs.find((item) => item.id === prId);
      if (!pr) {
        await route.fulfill({ status: 404, body: JSON.stringify({ detail: 'Not found' }) });
        return;
      }
      if (pr.status !== 'approved' || !pr.approved_by) {
        await route.fulfill({
          status: 409,
          contentType: 'application/json',
          body: JSON.stringify({
            detail: `HITL editorial approval required before publishing documentation PR '${pr.title}'.`,
          }),
        });
        return;
      }
      pr.status = 'published';
      state.summary.published_prs = state.prs.filter((item) => item.status === 'published').length;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(pr),
      });
      return;
    }

    if (pathname === '/api/v1/audit' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(state.auditLogs),
      });
      return;
    }

    if (pathname === '/api/v1/audit/verify' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          valid: true,
          total_entries: state.auditLogs.length,
          latest_hash: 'a'.repeat(64),
          broken_at_sequence: null,
        }),
      });
      return;
    }

    await route.fulfill({
      status: 404,
      contentType: 'application/json',
      body: JSON.stringify({ detail: `Unhandled mock route: ${method} ${pathname}` }),
    });
  });
}

test.describe('AI Technical Writer & Knowledge Base Engineer E2E', () => {
  test('renders dashboard KPIs and live API health status', async ({ page }) => {
    const state = createInitialMockState();
    await installApiMocks(page, state);

    await page.goto('/');

    await expect(
      page.getByRole('heading', { name: 'AI Technical Writer & Knowledge Base Engineer' }),
    ).toBeVisible();
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();

    await expect(page.getByText('Indexed Sources')).toBeVisible();
    await expect(page.getByText('Open Drift Findings')).toBeVisible();
    await expect(page.getByText('Avg Style Score')).toBeVisible();
    await expect(page.getByText('Pending Editorial PRs')).toBeVisible();
    await expect(page.getByText('85', { exact: true })).toBeVisible();
  });

  test('displays OpenAPI drift detection findings and runs deterministic style-guide lint', async ({
    page,
  }) => {
    const state = createInitialMockState();
    await installApiMocks(page, state);

    await page.goto('/');
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();

    await page.getByRole('button', { name: 'Drift Detection' }).click();
    await expect(page.getByText('POST /v2/webhooks/replay', { exact: true })).toBeVisible();
    await expect(page.getByText('high · open')).toBeVisible();
    await expect(page.getByText('--sarif <path>', { exact: true })).toBeVisible();

    await page.getByRole('button', { name: 'Style Linter' }).click();
    await page.getByLabel('Doc path').fill('docs/api/webhooks.md');
    await page
      .getByLabel('Markdown snippet')
      .fill('You can simply replay events here.\n```\ncurl -X POST /v2/webhooks/replay\n```');
    await page.getByRole('button', { name: 'Run Style-Guide Linter' }).click();

    await expect(
      page.getByText('Checked docs/api/webhooks.md: score 70/100 (2 issues)'),
    ).toBeVisible();
    await expect(
      page.getByText('docs/api/webhooks.md · Score 70/100 (flagged)'),
    ).toBeVisible();
  });

  test('enforces HTTP 409 HITL editorial publish gate until approved', async ({ page }) => {
    const state = createInitialMockState();
    await installApiMocks(page, state);

    await page.goto('/');
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();

    await page.getByRole('button', { name: 'Publishing & HITL' }).click();
    await expect(page.getByText('HITL Editorial Publish Gate')).toBeVisible();
    await expect(page.getByText('pending_approval')).toBeVisible();

    // Publish attempt before HITL approval must be blocked with HTTP 409
    await page.getByRole('button', { name: 'Publish Docs' }).click();
    await expect(
      page.getByText(/HITL editorial approval required before publishing documentation PR/i),
    ).toBeVisible();
    await expect(page.getByText('pending_approval')).toBeVisible();

    // Approve PR then publish succeeds
    await page.getByLabel('Editorial reviewer').fill('Principal Technical Writer');
    await page.getByRole('button', { name: 'Approve PR' }).click();
    await expect(page.getByText('approved', { exact: true })).toBeVisible();

    await page.getByRole('button', { name: 'Publish Docs' }).click();
    await expect(page.getByText('published', { exact: true })).toBeVisible();
    await expect(
      page.getByText(/HITL editorial approval required before publishing documentation PR/i),
    ).toHaveCount(0);
  });

  test('verifies SHA-256 hash-chained editorial audit trail', async ({ page }) => {
    const state = createInitialMockState();
    await installApiMocks(page, state);

    await page.goto('/');
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();

    await page.getByRole('button', { name: 'Audit Trail' }).click();
    await expect(page.getByText('SHA-256 Hash-Chained Editorial Audit')).toBeVisible();
    await expect(page.getByText(/#2 drift_scan_completed:/i)).toBeVisible();
    await expect(page.getByText(/#1 kb_workspace_seeded:/i)).toBeVisible();

    await page.getByRole('button', { name: 'Verify Chain' }).click();
    await expect(page.getByText('Valid: true')).toBeVisible();
  });
});
