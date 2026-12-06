import type {
  AuditLogEntry,
  AuditVerifyResult,
  DashboardSummary,
  DocPullRequest,
  DocSource,
  DriftFinding,
  HealthStatus,
  StyleLintRun,
} from '../types/techWriter';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const errBody = (await response.json()) as { detail?: string };
      if (errBody.detail) detail = errBody.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export const techWriterApi = {
  getHealth: () => requestJson<HealthStatus>('/api/v1/health'),
  getSummary: () => requestJson<DashboardSummary>('/api/v1/dashboard/summary'),
  listSources: () => requestJson<DocSource[]>('/api/v1/ingestion'),
  listDrift: () => requestJson<DriftFinding[]>('/api/v1/drift'),
  scanDrift: (payload: {
    doc_path: string;
    code_symbols: string[];
    documented_symbols: string[];
  }) =>
    requestJson<DriftFinding[]>('/api/v1/drift/scan', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listStyleRuns: () => requestJson<StyleLintRun[]>('/api/v1/style-lint'),
  checkStyle: (payload: { doc_path: string; markdown_content: string }) =>
    requestJson<StyleLintRun>('/api/v1/style-lint/check', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listPrs: () => requestJson<DocPullRequest[]>('/api/v1/publishing/prs'),
  approvePr: (id: string, approved_by: string) =>
    requestJson<DocPullRequest>(`/api/v1/publishing/prs/${id}/approve`, {
      method: 'POST',
      body: JSON.stringify({ approved_by }),
    }),
  publishPr: (id: string) =>
    requestJson<DocPullRequest>(`/api/v1/publishing/prs/${id}/publish`, { method: 'POST' }),
  listAuditLogs: () => requestJson<AuditLogEntry[]>('/api/v1/audit'),
  verifyAudit: () => requestJson<AuditVerifyResult>('/api/v1/audit/verify'),
};
