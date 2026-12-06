export interface HealthStatus {
  status: string;
  service: string;
  app_name: string;
  version: string;
  environment: string;
  llm_provider: string;
}

export interface DashboardSummary {
  indexed_sources: number;
  open_drift_findings: number;
  flagged_style_docs: number;
  pending_editorial_prs: number;
  published_prs: number;
  avg_style_score: number;
}

export interface DocSource {
  id: string;
  source_name: string;
  source_type: string;
  version_tag: string;
  target_doc_path: string;
  excerpt: string;
  status: string;
}

export interface DriftFinding {
  id: string;
  doc_path: string;
  endpoint_or_symbol: string;
  drift_type: string;
  severity: string;
  suggested_patch: string;
  status: string;
}

export interface StyleLintRun {
  id: string;
  doc_path: string;
  issues_count: number;
  score: number;
  findings: string;
  status: string;
}

export interface DocPullRequest {
  id: string;
  title: string;
  doc_path: string;
  diff_summary: string;
  status: string;
  approved_by: string | null;
}

export interface AuditLogEntry {
  id: string;
  sequence_num: number;
  actor: string;
  action: string;
  summary: string;
}

export interface AuditVerifyResult {
  valid: boolean;
  total_entries: number;
}
