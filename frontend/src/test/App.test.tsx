import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

function createMockFetch() {
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const okJson = (data: unknown) => ({ ok: true, status: 200, json: async () => data });

    if (url.endsWith('/api/v1/health')) {
      return okJson({
        status: 'ok',
        service: 'ai-tech-writer',
        app_name: 'AI Technical Writer & Knowledge Base Engineer',
        version: '1.0.0',
        environment: 'test',
        llm_provider: 'mock',
      });
    }
    if (url.endsWith('/api/v1/dashboard/summary')) {
      return okJson({
        indexed_sources: 2,
        open_drift_findings: 2,
        flagged_style_docs: 1,
        pending_editorial_prs: 1,
        published_prs: 0,
        avg_style_score: 85,
      });
    }
    if (url.endsWith('/api/v1/drift')) {
      return okJson([
        {
          id: 'd-1',
          doc_path: 'docs/api/payments.md',
          endpoint_or_symbol: 'POST /v2/webhooks/replay',
          drift_type: 'undocumented_symbol',
          severity: 'high',
          suggested_patch: 'Document POST /v2/webhooks/replay',
          status: 'open',
        },
      ]);
    }
    return okJson([]);
  });
}

describe('AI Technical Writer & Knowledge Base Engineer workbench', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('renders live API health, KPIs, and drift detection tab', async () => {
    vi.stubGlobal('fetch', createMockFetch());
    const user = userEvent.setup();

    render(<App />);

    expect(
      screen.getByRole('heading', { name: 'AI Technical Writer & Knowledge Base Engineer' }),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(/API Healthy \(mock\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText('Indexed Sources')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Drift Detection/i }));
    await waitFor(() => {
      expect(screen.getByText('POST /v2/webhooks/replay')).toBeInTheDocument();
    });
  });
});
