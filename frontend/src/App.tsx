import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  BookOpen,
  FileCheck2,
  GitPullRequest,
  LayoutDashboard,
  Radar,
  ShieldCheck,
} from 'lucide-react';
import { techWriterApi } from './api/client';
import type {
  AuditLogEntry,
  AuditVerifyResult,
  DashboardSummary,
  DocPullRequest,
  DocSource,
  DriftFinding,
  HealthStatus,
  StyleLintRun,
} from './types/techWriter';

type TabId = 'overview' | 'sources' | 'drift' | 'style' | 'publishing' | 'audit';

const TABS: Array<{ id: TabId; label: string; icon: typeof LayoutDashboard }> = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'sources', label: 'Sources', icon: BookOpen },
  { id: 'drift', label: 'Drift Detection', icon: Radar },
  { id: 'style', label: 'Style Linter', icon: FileCheck2 },
  { id: 'publishing', label: 'Publishing & HITL', icon: GitPullRequest },
  { id: 'audit', label: 'Audit Trail', icon: ShieldCheck },
];

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>('overview');
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [offline, setOffline] = useState(false);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [sources, setSources] = useState<DocSource[]>([]);
  const [driftFindings, setDriftFindings] = useState<DriftFinding[]>([]);
  const [styleRuns, setStyleRuns] = useState<StyleLintRun[]>([]);
  const [prs, setPrs] = useState<DocPullRequest[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogEntry[]>([]);
  const [auditVerify, setAuditVerify] = useState<AuditVerifyResult | null>(null);
  const [docPathInput, setDocPathInput] = useState('docs/api/webhooks.md');
  const [styleTextInput, setStyleTextInput] = useState(
    'Users can call POST /v1/webhooks/replay with an explicit Idempotency-Key header.',
  );
  const [editorInput, setEditorInput] = useState('Staff Technical Writer');
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [sRes, srcRes, dRes, stRes, prRes, aRes] = await Promise.all([
        techWriterApi.getSummary(),
        techWriterApi.listSources(),
        techWriterApi.listDrift(),
        techWriterApi.listStyleRuns(),
        techWriterApi.listPrs(),
        techWriterApi.listAuditLogs(),
      ]);
      setSummary(sRes);
      setSources(srcRes);
      setDriftFindings(dRes);
      setStyleRuns(stRes);
      setPrs(prRes);
      setAuditLogs(aRes);
    } catch {
      // handled in UI
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function boot() {
      try {
        const h = await techWriterApi.getHealth();
        if (!cancelled) {
          setHealth(h);
          setOffline(false);
          await refreshAll();
        }
      } catch {
        if (!cancelled) setOffline(true);
      }
    }
    void boot();
    return () => {
      cancelled = true;
    };
  }, [refreshAll]);

  async function handleStyleCheck(e: React.FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    setBanner(null);
    try {
      const run = await techWriterApi.checkStyle({
        doc_path: docPathInput,
        markdown_content: styleTextInput,
      });
      setBanner(`Checked ${run.doc_path}: score ${run.score}/100 (${run.issues_count} issues)`);
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Style check failed');
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-indigo-600">
              Phase 3 — Self-Hosted Docs Engineering Workbench
            </p>
            <h1 className="mt-0.5 text-2xl font-bold tracking-tight">
              AI Technical Writer & Knowledge Base Engineer
            </h1>
          </div>
          <div className="flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3.5 py-1.5 text-xs font-medium">
            <Activity
              className={`h-3.5 w-3.5 ${
                health?.status === 'ok'
                  ? 'text-emerald-600'
                  : offline
                  ? 'text-amber-600'
                  : 'text-slate-400'
              }`}
            />
            <span>
              {health?.status === 'ok'
                ? `API Healthy (${health.llm_provider})`
                : offline
                ? 'Offline Preview'
                : 'Connecting...'}
            </span>
          </div>
        </div>
        <nav className="mx-auto flex max-w-6xl gap-1 overflow-x-auto px-6">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-medium ${
                  activeTab === tab.id
                    ? 'border-indigo-600 text-indigo-700'
                    : 'border-transparent text-slate-600 hover:text-slate-900'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {tab.label}
              </button>
            );
          })}
        </nav>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-6 py-6">
        {banner && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2 text-xs text-emerald-900">
            {banner}
          </div>
        )}
        {errorMsg && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-2 text-xs text-rose-900">
            {errorMsg}
          </div>
        )}

        {activeTab === 'overview' && (
          <section className="grid gap-4 sm:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <p className="text-xs text-slate-500">Indexed Sources</p>
              <p className="mt-1 text-2xl font-bold">{summary?.indexed_sources ?? 0}</p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <p className="text-xs text-slate-500">Open Drift Findings</p>
              <p className="mt-1 text-2xl font-bold text-amber-600">
                {summary?.open_drift_findings ?? 0}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <p className="text-xs text-slate-500">Avg Style Score</p>
              <p className="mt-1 text-2xl font-bold">{summary?.avg_style_score ?? 100}</p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <p className="text-xs text-slate-500">Pending Editorial PRs</p>
              <p className="mt-1 text-2xl font-bold text-indigo-600">
                {summary?.pending_editorial_prs ?? 0}
              </p>
            </div>
          </section>
        )}

        {activeTab === 'sources' && (
          <section className="space-y-3">
            {sources.map((s) => (
              <article key={s.id} className="rounded-xl border border-slate-200 bg-white p-4 text-xs">
                <div className="flex justify-between font-semibold">
                  <span>
                    {s.source_name} ({s.version_tag})
                  </span>
                  <span>{s.target_doc_path}</span>
                </div>
                <p className="mt-1 text-slate-600">{s.excerpt}</p>
              </article>
            ))}
          </section>
        )}

        {activeTab === 'drift' && (
          <section className="space-y-3">
            {driftFindings.map((d) => (
              <article key={d.id} className="rounded-xl border border-slate-200 bg-white p-4 text-xs">
                <div className="flex justify-between font-semibold">
                  <span>{d.endpoint_or_symbol}</span>
                  <span className="text-amber-700">
                    {d.severity} · {d.status}
                  </span>
                </div>
                <p className="mt-1 text-slate-600">{d.suggested_patch}</p>
              </article>
            ))}
          </section>
        )}

        {activeTab === 'style' && (
          <section className="space-y-4">
            <form
              onSubmit={(e) => void handleStyleCheck(e)}
              className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 text-xs"
            >
              <input
                aria-label="Doc path"
                value={docPathInput}
                onChange={(e) => setDocPathInput(e.target.value)}
                className="w-full rounded border border-slate-300 px-3 py-1.5"
              />
              <textarea
                aria-label="Markdown snippet"
                value={styleTextInput}
                onChange={(e) => setStyleTextInput(e.target.value)}
                rows={3}
                className="w-full rounded border border-slate-300 px-3 py-1.5"
              />
              <button
                type="submit"
                className="rounded bg-indigo-600 px-3 py-1.5 font-medium text-white"
              >
                Run Style-Guide Linter
              </button>
            </form>
            {styleRuns.map((r) => (
              <div key={r.id} className="rounded-xl border border-slate-200 bg-white p-4 text-xs">
                <p className="font-semibold">
                  {r.doc_path} · Score {r.score}/100 ({r.status})
                </p>
                <p className="mt-1 text-slate-600">{r.findings}</p>
              </div>
            ))}
          </section>
        )}

        {activeTab === 'publishing' && (
          <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 text-xs">
            <div className="flex justify-between">
              <h2 className="text-sm font-semibold">HITL Editorial Publish Gate</h2>
              <input
                aria-label="Editorial reviewer"
                value={editorInput}
                onChange={(e) => setEditorInput(e.target.value)}
                className="rounded border border-slate-300 px-2 py-1"
              />
            </div>
            {prs.map((pr) => (
              <div key={pr.id} className="rounded border border-slate-200 p-3">
                <div className="flex justify-between font-semibold">
                  <span>{pr.title}</span>
                  <span>{pr.status}</span>
                </div>
                <p className="mt-1 text-slate-600">{pr.diff_summary}</p>
                <div className="mt-2 flex gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      void techWriterApi
                        .approvePr(pr.id, editorInput)
                        .then(async (updated) => {
                          setErrorMsg(null);
                          setBanner(`Approved PR "${updated.title}" by ${editorInput}`);
                          await refreshAll();
                        })
                        .catch((err) =>
                          setErrorMsg(err instanceof Error ? err.message : 'Approval failed'),
                        )
                    }
                    className="rounded bg-slate-800 px-2.5 py-1 text-white"
                  >
                    Approve PR
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      void techWriterApi
                        .publishPr(pr.id)
                        .then(async (updated) => {
                          setErrorMsg(null);
                          setBanner(`Published PR "${updated.title}" to ${updated.doc_path}`);
                          await refreshAll();
                        })
                        .catch((err) => {
                          setBanner(null);
                          setErrorMsg(err instanceof Error ? err.message : 'Blocked');
                        })
                    }
                    className="rounded bg-indigo-600 px-2.5 py-1 text-white"
                  >
                    Publish Docs
                  </button>
                </div>
              </div>
            ))}
          </section>
        )}

        {activeTab === 'audit' && (
          <section className="rounded-xl border border-slate-200 bg-white p-4 space-y-2 text-xs">
            <div className="flex justify-between">
              <h2 className="text-sm font-semibold">SHA-256 Hash-Chained Editorial Audit</h2>
              <button
                type="button"
                onClick={() => void techWriterApi.verifyAudit().then(setAuditVerify)}
                className="rounded bg-slate-900 px-2.5 py-1 text-white"
              >
                Verify Chain
              </button>
            </div>
            {auditVerify && (
              <p className="text-emerald-700">Valid: {String(auditVerify.valid)}</p>
            )}
            {auditLogs.map((l) => (
              <div key={l.id} className="rounded bg-slate-50 p-2">
                #{l.sequence_num} {l.action}: {l.summary}
              </div>
            ))}
          </section>
        )}
      </main>
    </div>
  );
}
