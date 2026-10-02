import React, { useEffect, useState, useCallback, useRef } from 'react';
import {
  Database,
  FileSpreadsheet,
  Sparkles,
  Download,
  RefreshCcw,
  AlertCircle,
  Square,
} from 'lucide-react';
import {
  api, knowledgeAPI, knowledgeBaseAPI, docxSessionsAPI,
  downloadFile,
  getErrorMessage, type KBOverviewResponse, type KBCapacityResponse,
  type KBPreviewContextResponse, type DocxSessionSummary,
} from '../services/api';
import { useTranslation } from '../context/I18nContext';

// A5 + K — the page renders the single knowledge domain "Tech devices"
// (slug: hardware-sales-knowledge). The dropdown was removed because
// the system owns exactly one group at a time; the page just labels
// it and reloads the matrix on mount. We also stop interpolating the
// group name through i18n (the previous `({GROUP})` literal leaked
// because the key was looked up with a placeholder substitution that
// was stripped at runtime) and switch the grid heading to use the
// stored group.name directly.
//
// This file now owns two tabs:
//   - "Tổng quan"  — current DOCX session + snapshot details (new)
//   - "Ma trận"    — legacy doc×prompt matrix (kept for reference)

interface KnowledgeGroup {
  id: string;
  name: string;
  slug?: string;
  description?: string | null;
  document_count: number;
}

interface MatrixRow {
  prompt_title: string;
  category: string;
  content: string;
  status?: string;
}

interface FlatMatrix {
  group_name: string;
  rows: MatrixRow[];
}

function flattenMatrix(
  groupName: string,
  res: { records: string[]; prompts: string[]; matrix: Record<string, Record<string, string>> } | null,
): FlatMatrix {
  if (!res) return { group_name: groupName, rows: [] };
  const docs = Array.isArray(res.records) ? res.records : [];
  const prompts = Array.isArray(res.prompts) ? res.prompts : [];
  const matrix = res.matrix || {};
  const rows: MatrixRow[] = [];
  docs.forEach((docTitle) => {
    const cell = matrix[docTitle] || {};
    prompts.forEach((promptName) => {
      const answer = cell[promptName];
      if (answer && answer.trim().length > 0) {
        rows.push({ prompt_title: promptName, category: docTitle, content: answer });
      }
    });
  });
  return { group_name: groupName, rows };
}

export const knowledgeAPI_extra = {
  // Background-fill one cell at a time. One HTTP call = one LLM call.
  generateOne: (payload: { group_id: string; document_id: string; prompt_id: string; force?: boolean }) =>
    api.post('/knowledge/items/generate-one', payload),
  listMissingPairs: (groupId: string) =>
    api.get('/knowledge/items/missing-pairs', { params: { group_id: groupId } }),
  listAllPairs: (groupId: string) =>
    api.get('/knowledge/items/all-pairs', { params: { group_id: groupId } }),
};

export const Knowledge: React.FC = () => {
  const { t } = useTranslation();
  const [tab, setTab] = useState<'overview' | 'matrix'>('overview');
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">
            {t('knowledgeBase.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('knowledgeBase.subtitle')}</p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setTab('overview')}
            className={`px-3 py-2 text-xs font-bold rounded-lg border ${
              tab === 'overview'
                ? 'bg-cyan-500/20 text-cyan-300 border-cyan-500/30'
                : 'bg-slate-900 text-slate-300 border-slate-700 hover:bg-slate-800'
            }`}
          >
            {t('knowledgeBase.tabOverview')}
          </button>
          <button
            type="button"
            onClick={() => setTab('matrix')}
            className={`px-3 py-2 text-xs font-bold rounded-lg border ${
              tab === 'matrix'
                ? 'bg-cyan-500/20 text-cyan-300 border-cyan-500/30'
                : 'bg-slate-900 text-slate-300 border-slate-700 hover:bg-slate-800'
            }`}
          >
            {t('knowledgeBase.tabMatrixLegacy')}
          </button>
        </div>
      </div>

      {tab === 'overview' ? <KnowledgeBaseOverview /> : <LegacyMatrixTab />}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Legacy matrix tab (unchanged behaviour, just renamed scope)
// ---------------------------------------------------------------------------
const LegacyMatrixTab: React.FC = () => {
  const { t } = useTranslation();
  const [groups, setGroups] = useState<KnowledgeGroup[]>([]);
  const [selectedGroup, setSelectedGroup] = useState<string>('');
  const [groupName, setGroupName] = useState<string>(t('knowledge.defaultGroup'));
  const [matrix, setMatrix] = useState<FlatMatrix | null>(null);
  const [loadingGroups, setLoadingGroups] = useState(true);
  const [loadingMatrix, setLoadingMatrix] = useState(false);
  const [groupsError, setGroupsError] = useState<string | null>(null);
  const [matrixError, setMatrixError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [generateNotice, setGenerateNotice] = useState<string | null>(null);

  // Background-fill state — one LLM call per missing pair.
  const [fillRunning, setFillRunning] = useState(false);
  const [fillProgress, setFillProgress] = useState<{ done: number; total: number }>({ done: 0, total: 0 });
  const [fillError, setFillError] = useState<string | null>(null);
  const fillStopRef = useRef<boolean>(false);
  const [regeneratingId, setRegeneratingId] = useState<string | null>(null);

  const loadGroups = useCallback(async () => {
    setLoadingGroups(true);
    setGroupsError(null);
    try {
      const res = await knowledgeAPI.listGroups();
      const grps: KnowledgeGroup[] = (res.data as KnowledgeGroup[]) || [];
      setGroups(grps);
      // Auto-pick the first group and lock the page onto it. The page
      // label is always the localized default name — the DB's stored
      // group name is ignored by design (spec P.6: VI "Thiết bị công
      // nghệ nguyên bộ", EN "Tech devices"). We still keep the DB
      // group id so the matrix endpoint knows which group to query.
      if (grps.length > 0) {
        setSelectedGroup(grps[0].id);
      } else {
        setSelectedGroup('');
      }
      setGroupName(t('knowledge.singleDomainName'));
    } catch (err: any) {
      console.error('Failed to load knowledge groups', err);
      setGroupsError(
        err?.response?.status
          ? t('knowledge.loadGroupsErrorWithStatus', { status: String(err.response.status) })
          : t('knowledge.loadGroupsError'),
      );
      setGroups([]);
      setSelectedGroup('');
      setGroupName(t('knowledge.singleDomainName'));
    } finally {
      setLoadingGroups(false);
    }
  }, [t]);

  useEffect(() => {
    loadGroups();
    // loadGroups owns the deps; run once on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fetchMatrix = useCallback(async (groupId: string) => {
    if (!groupId) {
      setMatrix(null);
      return;
    }
    setLoadingMatrix(true);
    setMatrixError(null);
    try {
      const res = await knowledgeAPI.getMatrix(groupId);
      setMatrix(flattenMatrix(groupName, res.data));
    } catch (err: any) {
      console.error('Failed to load matrix', err);
      setMatrixError(t('knowledge.loadMatrixError'));
      setMatrix(null);
    } finally {
      setLoadingMatrix(false);
    }
  }, [groupName, t]);

  useEffect(() => {
    fetchMatrix(selectedGroup);
  }, [selectedGroup, fetchMatrix]);

  const handleGenerate = async () => {
    if (!selectedGroup || fillRunning) return;
    setGenerating(true);
    setGenerateNotice(null);
    setFillError(null);
    fillStopRef.current = false;
    setFillRunning(true);

    let created = 0;
    let skipped = 0;
    try {
      const missingRes = await knowledgeAPI_extra.listMissingPairs(selectedGroup);
      const pairs: Array<{ document_id: string; prompt_id: string; document_title?: string; prompt_name?: string }> =
        (missingRes.data?.pairs as any[]) || [];
      const total = pairs.length;
      setFillProgress({ done: 0, total });

      if (total === 0) {
        setGenerateNotice(t('knowledge.generateAllCaughtUp'));
        return;
      }

      // Per-iteration policy:
      //   * one HTTP call per pair = one LLM call (goes through
      //     the backend's serial LLM queue — no parallel Ollama hits);
      //   * if the pair already exists we still call generate-one
      //     (idempotent, returns skipped=true) so the matrix refreshes;
      //   * if user clicks "Stop" we exit cleanly after the current call;
      //   * any 5xx or network-level error HALTS the loop so the user
      //     gets a precise message instead of 100 silent failures;
      //   * each successful pair triggers a light-weight matrix refresh
      //     every 5 cells (cheap; backend reads from DB anyway).
      let refreshCounter = 0;
      for (let i = 0; i < pairs.length; i++) {
        if (fillStopRef.current) break;
        const pair = pairs[i];
        try {
          const res = await knowledgeAPI_extra.generateOne({
            group_id: selectedGroup,
            document_id: pair.document_id,
            prompt_id: pair.prompt_id,
          });
          if (res.data?.skipped) {
            skipped += 1;
          } else {
            created += 1;
          }
        } catch (err: any) {
          const status = err?.response?.status;
          const doc = pair.document_title || pair.document_id;
          const prompt = pair.prompt_name || pair.prompt_id;
          if (status && status >= 500) {
            fillStopRef.current = true;
            setFillError(t('knowledge.haltedOnBackendError', { status: String(status), doc, prompt }));
            break;
          }
          if (!status && err?.request && !err?.response) {
            fillStopRef.current = true;
            setFillError(t('knowledge.haltedOnNetworkError', { doc, prompt }));
            break;
          }
          // 4xx: per-pair validation problem — log and keep going.
          console.error('generate-one failed for pair', pair, err);
        }
        setFillProgress({ done: i + 1, total });
        refreshCounter += 1;
        if (refreshCounter >= 5) {
          refreshCounter = 0;
          await fetchMatrix(selectedGroup);
        }
      }
      await fetchMatrix(selectedGroup);
      if (!fillStopRef.current) {
        setGenerateNotice(
          t('knowledge.fillReport', {
            created: String(created),
            skipped: String(skipped),
            total: String(total),
            done: String(fillProgressRef.current()),
          }),
        );
      }
    } catch (err) {
      console.error('Background fill error', err);
      setFillError(t('knowledge.generateFailed'));
    } finally {
      setFillRunning(false);
      setGenerating(false);
    }
  };

  // Live-ref handle so the final report uses the latest counter.
  const fillProgressRef = useRef<() => number>(() => fillProgress.done);
  fillProgressRef.current = () => fillProgress.done;

  const handleStopFill = () => {
    fillStopRef.current = true;
  };

  const handleRegenerateRow = async (row: MatrixRow) => {
    if (!selectedGroup || fillRunning) return;
    // Fetch the all-pairs list to map (document_title, prompt_name) -> ids.
    const pairsRes = await knowledgeAPI_extra.listAllPairs(selectedGroup);
    const pairs: Array<{ document_title?: string; prompt_name?: string; document_id: string; prompt_id: string }> =
      (pairsRes.data?.pairs as any[]) || [];
    const match = pairs.find(
      (p) => p.document_title === row.category && p.prompt_name === row.prompt_title,
    );
    if (!match) {
      setGenerateNotice(t('knowledge.regenerateRowNotFound'));
      return;
    }
    setRegeneratingId(`${row.prompt_title}::${row.category}`);
    try {
      await knowledgeAPI_extra.generateOne({
        group_id: selectedGroup,
        document_id: match.document_id,
        prompt_id: match.prompt_id,
        force: true,
      });
      await fetchMatrix(selectedGroup);
      setGenerateNotice(t('knowledge.regenerateSuccess'));
    } catch (err) {
      console.error('Regenerate row failed', err);
      setGenerateNotice(t('knowledge.regenerateFailed'));
    } finally {
      setRegeneratingId(null);
    }
  };

  const handleExportExcel = async () => {
    if (!selectedGroup) return;
    const result = await downloadFile(`/knowledge/matrix/${selectedGroup}/export/excel`, {
      fallbackName: `knowledge_matrix_${selectedGroup}.xlsx`,
      errorLabel: t('knowledge.exportError'),
    });
    if (result.ok === false) {
      setMatrixError(result.message ?? t('knowledge.exportError'));
    }
  };

  const hasGroup = !!selectedGroup;
  const hasRows = (matrix?.rows?.length || 0) > 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-end gap-4">

        <div className="flex items-center gap-3">
          {fillRunning ? (
            <>
              <button
                type="button"
                onClick={handleStopFill}
                className="flex items-center gap-2 px-4 py-2 bg-rose-600 hover:bg-rose-500 text-white text-xs font-bold rounded-xl shadow cursor-pointer transition-all"
                data-testid="knowledge-fill-stop"
              >
                <Square className="w-4 h-4" />
                {t('knowledge.stopFill')}
              </button>
              <div
                className="px-3 py-2 bg-slate-800 border border-slate-700 rounded-xl text-xs text-slate-200 font-mono"
                data-testid="knowledge-fill-progress"
              >
                {fillProgress.done}/{fillProgress.total}
              </div>
              <span
                className="text-[11px] text-amber-300 font-semibold"
                data-testid="knowledge-fill-keep-open"
              >
                {t('knowledge.keepPageOpen')}
              </span>
            </>
          ) : (
            <button
              onClick={handleGenerate}
              disabled={!hasGroup}
              data-testid="knowledge-fill-missing"
              className="flex items-center gap-2 px-4 py-2 bg-gradient-to-r from-blue-600 to-cyan-600 hover:from-blue-500 hover:to-cyan-500 disabled:opacity-50 text-white text-xs font-bold rounded-xl shadow cursor-pointer transition-all"
            >
              <Sparkles className="w-4 h-4" />
              {t('knowledge.fillMissing')}
            </button>
          )}

          <button
            onClick={handleExportExcel}
            disabled={!hasRows}
            className="flex items-center gap-2 px-4 py-2 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-bold rounded-xl shadow cursor-pointer transition-all"
          >
            <FileSpreadsheet className="w-4 h-4" />
            {t('knowledge.export')}
          </button>
        </div>
      </div>

      {/* Single-domain banner + retry. No dropdown — the page owns
          one knowledge group at a time per the master context K. */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
        <div className="flex flex-wrap items-center gap-4">
          <span className="text-xs font-bold text-slate-300">
            {t('knowledge.singleDomainLabel')}
          </span>
          <span
            data-testid="knowledge-domain-name"
            className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs text-white font-semibold"
          >
            {groupName}
          </span>
          <button
            onClick={loadGroups}
            disabled={loadingGroups}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-bold rounded-lg border border-slate-700 disabled:opacity-50"
            title={t('knowledge.retry')}
          >
            <RefreshCcw className={`w-3.5 h-3.5 ${loadingGroups ? 'animate-spin' : ''}`} />
            {t('knowledge.retry')}
          </button>
        </div>

        {groupsError && (
          <div className="flex items-start gap-2 p-3 bg-rose-500/10 border border-rose-500/30 rounded-lg text-xs text-rose-300">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{groupsError}</span>
          </div>
        )}

        {generateNotice && (
          <div className="flex items-start gap-2 p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-lg text-xs text-emerald-300">
            <Sparkles className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{generateNotice}</span>
          </div>
        )}
      </div>

      {/* Matrix Table View */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="p-4 border-b border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Database className="w-4 h-4 text-cyan-400" />
            <h3
              data-testid="knowledge-grid-heading"
              className="text-xs font-bold text-white uppercase tracking-wider"
            >
              {t('knowledge.gridHeading', { group: t('knowledge.singleDomainName') })}
            </h3>
          </div>
          <span className="text-[11px] text-slate-400">
            {matrix?.rows?.length || 0} {t('knowledge.loggedSuffix')}
          </span>
        </div>

        {matrixError && (
          <div className="m-4 flex items-start gap-2 p-3 bg-rose-500/10 border border-rose-500/30 rounded-lg text-xs text-rose-300">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{matrixError}</span>
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold w-1/4">{t('knowledge.colPrompt')}</th>
                <th className="p-4 font-semibold w-1/4">{t('knowledge.colTarget')}</th>
                <th className="p-4 font-semibold w-[42%]">{t('knowledge.colContent')}</th>
                <th className="p-4 font-semibold w-[6%] text-right">{t('knowledge.colAction')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loadingMatrix && !matrix ? (
                <tr>
                  <td colSpan={4} className="p-8 text-center text-slate-400">
                    {t('knowledge.loadingMatrix')}
                  </td>
                </tr>
              ) : !matrix || matrix.rows.length === 0 ? (
                <tr>
                  <td colSpan={4} className="p-8 text-center text-slate-500">
                    {hasGroup ? t('knowledge.empty') : t('knowledge.selectDomainFirst')}
                  </td>
                </tr>
              ) : (
                matrix.rows.map((row, idx) => (
                  <tr key={`${row.prompt_title}-${idx}`} className="hover:bg-slate-800/40 align-top">
                    <td className="p-4 font-bold text-white">{row.prompt_title}</td>
                    <td className="p-4">
                      <span className="bg-blue-500/10 text-blue-400 border border-blue-500/20 px-2 py-0.5 rounded font-mono text-[11px]">
                        {row.category}
                      </span>
                    </td>
                    <td className="p-4 text-slate-300 leading-relaxed whitespace-pre-line">
                      {row.content}
                    </td>
                    <td className="p-4 text-right">
                      <button
                        type="button"
                        onClick={() => handleRegenerateRow(row)}
                        disabled={fillRunning || regeneratingId === `${row.prompt_title}::${row.category}`}
                        title={t('knowledge.regenerate')}
                        className="inline-flex items-center gap-1 px-2 py-1 text-[10px] font-bold rounded border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-200 disabled:opacity-50"
                      >
                        {regeneratingId === `${row.prompt_title}::${row.category}`
                          ? <RefreshCcw className="w-3 h-3 animate-spin" />
                          : <Sparkles className="w-3 h-3" />}
                        {t('knowledge.regenerateShort')}
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Knowledge base overview tab
// ---------------------------------------------------------------------------
const KnowledgeBaseOverview: React.FC = () => {
  const { t } = useTranslation();
  const [overview, setOverview] = useState<KBOverviewResponse | null>(null);
  const [capacity, setCapacity] = useState<KBCapacityResponse | null>(null);
  const [history, setHistory] = useState<DocxSessionSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [rebuilding, setRebuilding] = useState(false);
  const [rebuildNotice, setRebuildNotice] = useState<string | null>(null);

  const [query, setQuery] = useState('');
  const [previewing, setPreviewing] = useState(false);
  const [preview, setPreview] = useState<KBPreviewContextResponse | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ovRes, capRes] = await Promise.all([
        knowledgeBaseAPI.overview(),
        knowledgeBaseAPI.capacity(),
      ]);
      setOverview(ovRes.data);
      setCapacity(capRes.data);
      try {
        const histRes = await docxSessionsAPI.list();
        setHistory(histRes.data || []);
      } catch (e) {
        // History is informational — don't fail the whole tab.
        console.warn('Failed to load session history', e);
        setHistory([]);
      }
    } catch (e: any) {
      setError(getErrorMessage(e, t('knowledgeBase.rebuildError')));
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => { load(); }, [load]);

  const handleRebuild = async () => {
    setRebuilding(true);
    setRebuildNotice(null);
    setError(null);
    try {
      const res = await knowledgeBaseAPI.rebuild();
      setRebuildNotice(
        t('knowledgeBase.rebuildSuccess', {
          version: String(res.data?.snapshot_version ?? 0),
          tokens: String(res.data?.total_tokens ?? 0),
        }),
      );
      await load();
    } catch (e: any) {
      setError(getErrorMessage(e, t('knowledgeBase.rebuildError')));
    } finally {
      setRebuilding(false);
    }
  };

  const handlePreview = async () => {
    if (!query.trim()) return;
    setPreviewing(true);
    setPreviewError(null);
    try {
      const res = await knowledgeBaseAPI.previewContext(query.trim(), 1);
      setPreview(res.data);
    } catch (e: any) {
      setPreviewError(getErrorMessage(e, t('knowledgeBase.rebuildError')));
      setPreview(null);
    } finally {
      setPreviewing(false);
    }
  };

  if (loading && !overview) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center text-slate-400 text-sm">
        {t('common.loading')}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {error && (
        <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-xs text-rose-300">
          <AlertCircle className="inline w-4 h-4 mr-1.5" /> {error}
        </div>
      )}
      {rebuildNotice && (
        <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl text-xs text-emerald-300">
          <Sparkles className="inline w-4 h-4 mr-1.5" /> {rebuildNotice}
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <SessionSummaryCard overview={overview} />
        <CapacityCard capacity={capacity} rebuilding={rebuilding} onRebuild={handleRebuild} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <IncludedDocsCard overview={overview} />
        <ProductsByCategoryCard overview={overview} />
      </div>

      <ExcludedDocsCard overview={overview} />

      <ContextPreviewCard
        query={query}
        onQueryChange={setQuery}
        onRun={handlePreview}
        previewing={previewing}
        preview={preview}
        previewError={previewError}
      />

      <SessionHistoryCard history={history} />
    </div>
  );
};

const SessionSummaryCard: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  const { t } = useTranslation();
  if (!overview) return <InfoCard title="…">{null}</InfoCard>;
  const current = overview.current_session;
  const pending = overview.pending_session;
  return (
    <InfoCard title={t('knowledgeBase.currentSessionLabel')}>
      <div className="space-y-2 text-xs">
        <div>
          <span className="text-slate-400">{t('knowledgeBase.snapshotLabel')}: </span>
          <span className="font-mono text-cyan-300">v{overview.snapshot_version}</span>
        </div>
        {current ? (
          <SessionLine session={current} highlight />
        ) : (
          <div className="text-slate-500">—</div>
        )}
        {pending && (
          <div className="mt-2 pt-2 border-t border-slate-800">
            <div className="text-amber-300 text-[10px] font-bold uppercase tracking-wider mb-1">
              Pending
            </div>
            <SessionLine session={pending} />
          </div>
        )}
      </div>
    </InfoCard>
  );
};

const SessionLine: React.FC<{ session: DocxSessionSummary; highlight?: boolean }> = ({ session, highlight }) => (
  <div className={`text-xs ${highlight ? 'text-slate-100' : 'text-slate-300'}`}>
    <div className="font-bold">#{session.session_no} — {session.session_name || session.filename}</div>
    <div className="text-[10px] text-slate-500">
      {session.uploaded_by} · {session.uploaded_at ? new Date(session.uploaded_at).toLocaleString() : '—'}
    </div>
    <div className="text-[10px] font-mono text-slate-400">
      {Object.entries(session.counts || {}).map(([k, v]) => `${k}:${v}`).join(' · ')}
    </div>
  </div>
);

const CapacityCard: React.FC<{
  capacity: KBCapacityResponse | null;
  rebuilding: boolean;
  onRebuild: () => void;
}> = ({ capacity, rebuilding, onRebuild }) => {
  const { t } = useTranslation();
  if (!capacity) return <InfoCard title="…">{null}</InfoCard>;
  // Width is capped at 100% so the bar stays inside its frame, but the
  // numeric label still shows the real percentage so the user can see
  // when the snapshot blows past the configured context window.
  const pct = Math.min(100, Math.max(0, capacity.usage_percent));
  return (
    <InfoCard title={t('knowledgeBase.capacityLabel')}>
      <div className="space-y-2 text-xs">
        <div className="font-mono text-slate-100">
          {t('knowledgeBase.capacityTotal', {
            used: capacity.total_tokens.toLocaleString(),
            limit: capacity.configured_context_limit.toLocaleString(),
          })}
        </div>
        <div className="h-3 bg-slate-800 rounded-full overflow-hidden border border-slate-700">
          <div
            className={`h-full ${capacity.warning ? 'bg-rose-500' : 'bg-cyan-500'}`}
            style={{ width: `${pct}%` }}
          />
        </div>
        <div className="flex justify-between text-[10px] text-slate-500">
          <span>{t('knowledgeBase.capacityPercent', {
            pct: capacity.usage_percent.toFixed(1),
          })}</span>
          <span>{t('knowledgeBase.capacityModelMax', {
            max: capacity.model_max_tokens.toLocaleString(),
          })}</span>
        </div>
        {capacity.warning && (
          <div className="text-amber-300 text-[11px]">
            {t('knowledgeBase.capacityWarning')}
          </div>
        )}
        <div className="flex items-center justify-between pt-2 border-t border-slate-800">
          <div>
            <div className="text-[10px] uppercase text-slate-400">
              {t('knowledgeBase.predictedMode')}
            </div>
            <div className="font-mono text-cyan-300 text-sm">{capacity.predicted_mode}</div>
          </div>
          <button
            type="button"
            onClick={onRebuild}
            disabled={rebuilding}
            className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-700 text-white text-xs font-bold inline-flex items-center gap-1.5"
          >
            {rebuilding ? <RefreshCcw className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
            {rebuilding ? t('knowledgeBase.rebuilding') : t('knowledgeBase.rebuildButton')}
          </button>
        </div>
      </div>
    </InfoCard>
  );
};

const IncludedDocsCard: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  const { t } = useTranslation();
  if (!overview) return <InfoCard title="…">{null}</InfoCard>;
  const kinds = overview.documents_by_kind || {};
  return (
    <InfoCard title={t('knowledgeBase.includedLabel')}>
      <div className="space-y-2 text-xs">
        <div className="text-cyan-300 font-mono">
          {t('knowledgeBase.includedKindGuide', { count: String(kinds.guide ?? 0) })}
        </div>
        <div className="text-cyan-300 font-mono">
          {t('knowledgeBase.includedKindPolicy', { count: String(kinds.policy ?? 0) })}
        </div>
        <div className="text-cyan-300 font-mono">
          {t('knowledgeBase.includedKindOther', { count: String(kinds.other ?? 0) })}
        </div>
        <div className="pt-2 border-t border-slate-800 max-h-32 overflow-y-auto">
          {overview.included_documents.slice(0, 30).map((d) => (
            <div key={d.version_id} className="flex justify-between text-[10px] text-slate-400 py-0.5">
              <span className="truncate mr-2">{d.title}</span>
              <span className="font-mono text-slate-500 whitespace-nowrap">
                {d.token_count.toLocaleString()} {t('knowledgeBase.tokenUnit')}
              </span>
            </div>
          ))}
          {overview.included_documents.length === 0 && (
            <div className="text-slate-500 text-xs">—</div>
          )}
        </div>
      </div>
    </InfoCard>
  );
};

const ProductsByCategoryCard: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  const { t } = useTranslation();
  if (!overview) return <InfoCard title="…">{null}</InfoCard>;
  const grouped = overview.products_by_category || {};
  const entries = Object.entries(grouped)
    .map(([cat, value]) => [
      cat,
      typeof value === 'object' && value !== null
        ? (value as { name: string; count: number })
        : { name: String(value), count: 0 },
    ] as const)
    .sort((a, b) => b[1].count - a[1].count);
  return (
    <InfoCard title={t('knowledgeBase.productsByCategoryLabel')}>
      <div className="space-y-1 text-xs max-h-40 overflow-y-auto">
        {entries.length === 0 && <div className="text-slate-500">—</div>}
        {entries.map(([slug, info]) => (
          <div key={slug} className="flex justify-between text-slate-300">
            <span className="truncate mr-2">
              {!slug || slug === 'unknown'
                ? t('knowledgeBase.noCategory')
                : info.name || slug}
            </span>
            <span className="font-mono text-cyan-300">{info.count}</span>
          </div>
        ))}
        <div className="pt-2 mt-2 border-t border-slate-800 text-[10px] text-slate-500">
          {t('products.title')}: {overview.products_in_current_session} ({t('knowledgeBase.productsInSession')}) · {overview.products_out_of_current_session} ({t('knowledgeBase.productsOutOfSession')})
        </div>
      </div>
    </InfoCard>
  );
};

const ExcludedDocsCard: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  const { t } = useTranslation();
  if (!overview) return null;
  const excluded = overview.excluded_documents || [];
  return (
    <InfoCard title={t('knowledgeBase.excludedLabel')}>
      {excluded.length === 0 ? (
        <div className="text-xs text-slate-500">{t('knowledgeBase.excludedEmpty')}</div>
      ) : (
        <div className="space-y-1 text-xs max-h-40 overflow-y-auto">
          {excluded.slice(0, 30).map((d) => (
            <div
              key={d.version_id}
              className="grid grid-cols-[1fr_auto_auto] gap-2 items-center py-0.5 border-b border-slate-800/40 last:border-b-0"
              data-testid="excluded-doc-row"
            >
              <span className="truncate text-slate-300">
                {d.title}
                <span className="ml-1 text-[10px] text-slate-500">
                  ({t(`knowledgeBase.kind_${d.kind || 'other'}`)})
                </span>
              </span>
              <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded border whitespace-nowrap ${
                d.status === 'Superseded'
                  ? 'bg-slate-700/40 text-slate-400 border-slate-600/40'
                  : d.status === 'Rejected'
                    ? 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                    : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
              }`}>
                {t(`knowledgeBase.status_${d.status}`)}
              </span>
              <span className="text-[10px] text-slate-500 truncate max-w-[180px]" title={d.reason}>
                {d.reason}
              </span>
            </div>
          ))}
        </div>
      )}
    </InfoCard>
  );
};

const ContextPreviewCard: React.FC<{
  query: string;
  onQueryChange: (v: string) => void;
  onRun: () => void;
  previewing: boolean;
  preview: KBPreviewContextResponse | null;
  previewError: string | null;
}> = ({ query, onQueryChange, onRun, previewing, preview, previewError }) => {
  const { t } = useTranslation();
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-3 shadow-xl">
      <h3 className="text-sm font-bold text-slate-100">{t('knowledgeBase.previewContextLabel')}</h3>
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="text"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder={t('knowledgeBase.previewContextQueryPlaceholder')}
          className="flex-1 min-w-[220px] bg-slate-800 text-slate-100 text-sm rounded-lg px-3 py-2 border border-slate-700 focus:border-cyan-400 focus:outline-none"
        />
        <button
          type="button"
          onClick={onRun}
          disabled={previewing || !query.trim()}
          className="px-3 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 disabled:bg-slate-700 text-white text-xs font-bold inline-flex items-center gap-1.5"
        >
          {previewing ? <RefreshCcw className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
          {t('knowledgeBase.previewContextRun')}
        </button>
      </div>
      {previewError && (
        <div className="text-xs text-rose-300">{previewError}</div>
      )}
      {preview && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-3 text-xs text-slate-300">
            <span className="font-mono text-cyan-300">{preview.mode}</span>
            <span>
              {t('knowledgeBase.previewContextTokens', {
                used: preview.tokens_used.toLocaleString(),
                budget: preview.token_budget.toLocaleString(),
              })}
            </span>
            <span>{t('knowledgeBase.previewContextSources', { count: String(preview.segments.length) })}</span>
          </div>
          <div className="max-h-60 overflow-y-auto rounded-lg border border-slate-800">
            {preview.segments.length === 0 ? (
              <div className="p-3 text-xs text-slate-500">{t('knowledgeBase.previewContextEmpty')}</div>
            ) : (
              preview.segments.map((s, i) => (
                <div key={`${s.source_id}-${i}`} className="p-2 border-b border-slate-800 last:border-b-0 text-xs">
                  <div className="flex justify-between text-slate-400">
                    <span className="font-mono text-cyan-300">{s.source_type}</span>
                    <span className="font-mono text-slate-500">{s.token_count} tok</span>
                  </div>
                  <div className="text-slate-200 truncate">{s.title}</div>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
};

const SessionHistoryCard: React.FC<{ history: DocxSessionSummary[] }> = ({ history }) => {
  const { t } = useTranslation();
  const [dlError, setDlError] = React.useState<string | null>(null);
  const handleDownloadSession = async (sessionId: string) => {
    setDlError(null);
    const result = await downloadFile(`/docx-sessions/${sessionId}/download`, {
      fallbackName: `session_${sessionId}.docx`,
      errorLabel: t('docxSessions.downloadError'),
    });
    if (result.ok === false) {
      setDlError(result.message ?? t('docxSessions.downloadError'));
    }
  };
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-3 shadow-xl">
      <h3 className="text-sm font-bold text-slate-100">{t('knowledgeBase.sessionHistory')}</h3>
      {dlError && (
        <div className="p-2 bg-rose-500/10 border border-rose-500/30 rounded text-xs text-rose-300">
          {dlError}
        </div>
      )}
      {history.length === 0 ? (
        <div className="text-xs text-slate-500">{t('knowledgeBase.historyEmpty')}</div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-slate-400 border-b border-slate-800">
                <th className="text-left py-2 px-2">#</th>
                <th className="text-left py-2 px-2">{t('approvalQueueSession.uploadedBy')}</th>
                <th className="text-left py-2 px-2">{t('approvalQueueSession.uploadedAt')}</th>
                <th className="text-left py-2 px-2">{t('knowledgeBase.historyStatus')}</th>
                <th className="text-right py-2 px-2">{t('knowledgeBase.historyDownload')}</th>
              </tr>
            </thead>
            <tbody className="text-slate-200">
              {history.map((s) => (
                <tr key={s.id} className="border-b border-slate-800">
                  <td className="py-1.5 px-2 font-mono">#{s.session_no}</td>
                  <td className="py-1.5 px-2">{s.uploaded_by}</td>
                  <td className="py-1.5 px-2 text-slate-400">
                    {s.uploaded_at ? new Date(s.uploaded_at).toLocaleString() : '—'}
                  </td>
                  <td className="py-1.5 px-2 font-mono text-slate-400">{t(`knowledgeBase.sessionStatus_${s.status || 'Unknown'}`)}</td>
                  <td className="py-1.5 px-2 text-right">
                    <button
                      type="button"
                      onClick={() => handleDownloadSession(s.id)}
                      className="inline-flex items-center gap-1 px-2 py-1 text-[10px] font-bold rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700"
                    >
                      <Download className="w-3 h-3" /> DOCX
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

const InfoCard: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 shadow-xl">
    <h3 className="text-sm font-bold text-slate-100 mb-3">{title}</h3>
    {children}
  </div>
);

export default Knowledge;