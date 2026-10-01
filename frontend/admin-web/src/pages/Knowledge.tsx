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
import { api, knowledgeAPI } from '../services/api';
import { useTranslation } from '../context/I18nContext';

// A5 + K — the page renders the single knowledge domain "Tech devices"
// (slug: hardware-sales-knowledge). The dropdown was removed because
// the system owns exactly one group at a time; the page just labels
// it and reloads the matrix on mount. We also stop interpolating the
// group name through i18n (the previous `({GROUP})` literal leaked
// because the key was looked up with a placeholder substitution that
// was stripped at runtime) and switch the grid heading to use the
// stored group.name directly.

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

  const handleExportExcel = () => {
    if (!selectedGroup) return;
    const url = knowledgeAPI.getExcelExportUrl(selectedGroup);
    window.open(url, '_blank');
  };

  const hasGroup = !!selectedGroup;
  const hasRows = (matrix?.rows?.length || 0) > 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">
            {t('knowledge.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('knowledge.subtitle')}</p>
        </div>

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

export default Knowledge;