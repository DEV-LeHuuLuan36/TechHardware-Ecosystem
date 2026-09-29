import React, { useEffect, useState, useCallback } from 'react';
import {
  Database,
  FileSpreadsheet,
  Sparkles,
  Download,
  RefreshCcw,
  AlertCircle,
} from 'lucide-react';
import { knowledgeAPI } from '../services/api';
import { useTranslation } from '../context/I18nContext';

// A5 — the previous version set ``selectedGroup`` from ``grps[0].id``
// only if the user hadn't already picked one, but it never surfaced
// the load failure. Whenever /knowledge/groups returned an empty list
// or an error, the <select> was empty and both Generate / Export were
// muted forever with no visible cause. This rewrite:
//
//   * Keeps track of a "load error" state and a manual retry button.
//   * Auto-selects the first group as soon as a non-empty list arrives.
//   * Translates the matrix response into rows the existing table can
//     render — backend's ``KnowledgeMatrixResponse`` returns
//     { records, prompts, matrix: { doc_title -> { prompt_name -> answer } } }
//     while the table UI expects { group_name, rows: [...] }. Flatten
//     it so the user actually sees generated content.
//   * Enables Generate as soon as a group is selected; enables Export
//     when there is at least one flattened row.
//
// We do NOT modify the matrix-generation logic itself — per A5.3
// the deeper change of swapping PC-component categories for finished-
// device ones is flagged as [CẦN XÁC NHẬN: ...] in the final report.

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

export const Knowledge: React.FC = () => {
  const { t } = useTranslation();
  const [groups, setGroups] = useState<KnowledgeGroup[]>([]);
  const [selectedGroup, setSelectedGroup] = useState<string>('');
  const [matrix, setMatrix] = useState<FlatMatrix | null>(null);
  const [loadingGroups, setLoadingGroups] = useState(true);
  const [loadingMatrix, setLoadingMatrix] = useState(false);
  const [groupsError, setGroupsError] = useState<string | null>(null);
  const [matrixError, setMatrixError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [generateNotice, setGenerateNotice] = useState<string | null>(null);

  const loadGroups = useCallback(async () => {
    setLoadingGroups(true);
    setGroupsError(null);
    try {
      const res = await knowledgeAPI.listGroups();
      const grps: KnowledgeGroup[] = (res.data as KnowledgeGroup[]) || [];
      setGroups(grps);
      if (grps.length > 0 && !selectedGroup) {
        setSelectedGroup(grps[0].id);
      }
    } catch (err: any) {
      console.error('Failed to load knowledge groups', err);
      setGroupsError(
        err?.response?.status
          ? t('knowledge.loadGroupsErrorWithStatus', { status: String(err.response.status) })
          : t('knowledge.loadGroupsError'),
      );
      setGroups([]);
    } finally {
      setLoadingGroups(false);
    }
  }, [selectedGroup]);

  useEffect(() => {
    loadGroups();
    // intentionally omit selectedGroup from deps — auto-pick happens
    // inside loadGroups only on first successful load.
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
      const grp = groups.find((g) => g.id === groupId);
      const groupName = grp?.name || 'Hardware';
      setMatrix(flattenMatrix(groupName, res.data));
    } catch (err: any) {
      console.error('Failed to load matrix', err);
      setMatrixError(t('knowledge.loadMatrixError'));
      setMatrix(null);
    } finally {
      setLoadingMatrix(false);
    }
  }, [groups]);

  useEffect(() => {
    fetchMatrix(selectedGroup);
  }, [selectedGroup, fetchMatrix]);

  const handleGenerate = async () => {
    if (!selectedGroup) return;
    setGenerating(true);
    setGenerateNotice(null);
    try {
      const res = await knowledgeAPI.generateKnowledge(selectedGroup);
      const generated = res.data?.total_generated ?? res.data?.message;
      setGenerateNotice(
        generated !== undefined
          ? t('knowledge.generateSuccess', { n: String(generated) })
          : t('knowledge.generateSuccessPlain'),
      );
      await fetchMatrix(selectedGroup);
    } catch (err) {
      console.error('Generation error', err);
      setGenerateNotice(t('knowledge.generateFailed'));
    } finally {
      setGenerating(false);
    }
  };

  const handleExportExcel = () => {
    if (!selectedGroup) return;
    const url = knowledgeAPI.getExcelExportUrl(selectedGroup);
    window.open(url, '_blank');
  };

  const hasGroup = groups.length > 0;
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
          <button
            onClick={handleGenerate}
            disabled={generating || !hasGroup || !selectedGroup}
            className="flex items-center gap-2 px-4 py-2 bg-gradient-to-r from-blue-600 to-cyan-600 hover:from-blue-500 hover:to-cyan-500 disabled:opacity-50 text-white text-xs font-bold rounded-xl shadow cursor-pointer transition-all"
          >
            <Sparkles className="w-4 h-4" />
            {generating ? t('knowledge.generating') : t('knowledge.generate')}
          </button>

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

      {/* Group selector with explicit error + retry */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
        <div className="flex flex-wrap items-center gap-4">
          <span className="text-xs font-bold text-slate-300">{t('knowledge.domainLabel')}:</span>
          <select
            value={selectedGroup}
            onChange={(e) => setSelectedGroup(e.target.value)}
            disabled={loadingGroups || !hasGroup}
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none focus:ring-1 focus:ring-cyan-500 disabled:opacity-50"
          >
            {loadingGroups ? (
              <option value="">{t('knowledge.loadingDomains')}</option>
            ) : hasGroup ? (
              groups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name} ({g.slug})
                </option>
              ))
            ) : (
              <option value="">{t('knowledge.noDomainsAvailable')}</option>
            )}
          </select>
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
            <h3 className="text-xs font-bold text-white uppercase tracking-wider">
              {t('knowledge.gridHeading', { group: matrix?.group_name || t('knowledge.defaultGroup') })}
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
                <th className="p-4 font-semibold w-1/2">{t('knowledge.colContent')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loadingMatrix && !matrix ? (
                <tr>
                  <td colSpan={3} className="p-8 text-center text-slate-400">
                    {t('knowledge.loadingMatrix')}
                  </td>
                </tr>
              ) : !matrix || matrix.rows.length === 0 ? (
                <tr>
                  <td colSpan={3} className="p-8 text-center text-slate-500">
                    {hasGroup ? t('knowledge.empty') : t('knowledge.selectDomainFirst')}
                  </td>
                </tr>
              ) : (
                matrix.rows.map((row, idx) => (
                  <tr key={`${row.prompt_title}-${idx}`} className="hover:bg-slate-800/40 align-top">
                    <td className="p-4 font-bold text-white">{row.prompt_title}</td>
                    <td className="p-4">
                      <span className="bg-blue-500/10 text-blue-400 border border-blue-500/20 px-2 py-0.5 rounded font-mono text-[11px]">
                        {row.category || 'Architecture'}
                      </span>
                    </td>
                    <td className="p-4 text-slate-300 leading-relaxed whitespace-pre-line">
                      {row.content}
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
