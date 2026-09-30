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

  const loadGroups = useCallback(async () => {
    setLoadingGroups(true);
    setGroupsError(null);
    try {
      const res = await knowledgeAPI.listGroups();
      const grps: KnowledgeGroup[] = (res.data as KnowledgeGroup[]) || [];
      setGroups(grps);
      // Auto-pick the first group and lock the page onto it. If no
      // group exists the API is the source of truth; the page just
      // shows the empty state.
      if (grps.length > 0) {
        setSelectedGroup(grps[0].id);
        setGroupName(grps[0].name || t('knowledge.defaultGroup'));
      } else {
        setSelectedGroup('');
        setGroupName(t('knowledge.defaultGroup'));
      }
    } catch (err: any) {
      console.error('Failed to load knowledge groups', err);
      setGroupsError(
        err?.response?.status
          ? t('knowledge.loadGroupsErrorWithStatus', { status: String(err.response.status) })
          : t('knowledge.loadGroupsError'),
      );
      setGroups([]);
      setSelectedGroup('');
      setGroupName(t('knowledge.defaultGroup'));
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
          <button
            onClick={handleGenerate}
            disabled={generating || !hasGroup}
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
              {t('knowledge.gridHeading', { group: matrix?.group_name || groupName })}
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
                        {row.category}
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

export default Knowledge;