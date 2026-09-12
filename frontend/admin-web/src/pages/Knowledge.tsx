import React, { useEffect, useState } from 'react';
import { Database, FileSpreadsheet, Sparkles, Plus, Download, RefreshCcw, Layers } from 'lucide-react';
import { knowledgeAPI } from '../services/api';

export const Knowledge: React.FC = () => {
  const [groups, setGroups] = useState<any[]>([]);
  const [selectedGroup, setSelectedGroup] = useState<string>('');
  const [matrix, setMatrix] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);

  // Load groups
  const loadGroups = async () => {
    setLoading(true);
    try {
      const res = await knowledgeAPI.listGroups();
      const grps = res.data || [];
      setGroups(grps);
      if (grps.length > 0 && !selectedGroup) {
        setSelectedGroup(grps[0].id);
      }
    } catch (err) {
      console.error('Failed to load knowledge groups', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadGroups();
  }, []);

  // Load matrix for selected group
  useEffect(() => {
    const fetchMatrix = async () => {
      if (!selectedGroup) return;
      try {
        const res = await knowledgeAPI.getMatrix(selectedGroup);
        setMatrix(res.data);
      } catch (err) {
        console.error('Failed to load matrix', err);
      }
    };
    fetchMatrix();
  }, [selectedGroup]);

  const handleGenerate = async () => {
    if (!selectedGroup) return;
    setGenerating(true);
    try {
      await knowledgeAPI.generateKnowledge(selectedGroup);
      const res = await knowledgeAPI.getMatrix(selectedGroup);
      setMatrix(res.data);
      alert('Knowledge Matrix successfully computed from hardware documentation!');
    } catch (err) {
      console.error('Generation error', err);
      alert('Failed to generate matrix.');
    } finally {
      setGenerating(false);
    }
  };

  const handleExportExcel = () => {
    if (!selectedGroup) return;
    const url = knowledgeAPI.getExcelExportUrl(selectedGroup);
    window.open(url, '_blank');
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">Enterprise Knowledge Base & Matrix</h1>
          <p className="text-xs text-slate-400 mt-1">
            Structured hardware insights, prompt engineering templates, and automated Excel reporting
          </p>
        </div>

        <div className="flex items-center gap-3">
          <button
            onClick={handleGenerate}
            disabled={generating || !selectedGroup}
            className="flex items-center gap-2 px-4 py-2 bg-gradient-to-r from-blue-600 to-cyan-600 hover:from-blue-500 hover:to-cyan-500 disabled:opacity-50 text-white text-xs font-bold rounded-xl shadow cursor-pointer transition-all"
          >
            <Sparkles className="w-4 h-4" />
            {generating ? 'Processing Matrix...' : 'Generate Matrix'}
          </button>

          <button
            onClick={handleExportExcel}
            disabled={!selectedGroup}
            className="flex items-center gap-2 px-4 py-2 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-bold rounded-xl shadow cursor-pointer transition-all"
          >
            <FileSpreadsheet className="w-4 h-4" />
            Export to Excel (.xlsx)
          </button>
        </div>
      </div>

      {/* Group selector */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex items-center gap-4">
        <span className="text-xs font-bold text-slate-300">Knowledge Domain:</span>
        <select
          value={selectedGroup}
          onChange={(e) => setSelectedGroup(e.target.value)}
          className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none focus:ring-1 focus:ring-cyan-500"
        >
          {groups.map((g) => (
            <option key={g.id} value={g.id}>
              {g.name} ({g.slug})
            </option>
          ))}
        </select>
      </div>

      {/* Matrix Table View */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="p-4 border-b border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Database className="w-4 h-4 text-cyan-400" />
            <h3 className="text-xs font-bold text-white uppercase tracking-wider">
              Matrix Analysis Grid ({matrix?.group_name || 'Hardware'})
            </h3>
          </div>
          <span className="text-[11px] text-slate-400">
            {matrix?.rows?.length || 0} Knowledge Prompts Logged
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold w-1/4">Hardware Analysis Topic</th>
                <th className="p-4 font-semibold w-1/4">Target Category</th>
                <th className="p-4 font-semibold w-1/2">Synthesized Knowledge & Guidelines</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {!matrix?.rows || matrix.rows.length === 0 ? (
                <tr>
                  <td colSpan={3} className="p-8 text-center text-slate-500">
                    No matrix rows generated yet. Click "Generate Matrix" to synthesize hardware knowledge.
                  </td>
                </tr>
              ) : (
                matrix.rows.map((row: any, idx: number) => (
                  <tr key={idx} className="hover:bg-slate-800/40 align-top">
                    <td className="p-4 font-bold text-white">
                      {row.prompt_title || `Analysis Topic #${idx + 1}`}
                    </td>
                    <td className="p-4">
                      <span className="bg-blue-500/10 text-blue-400 border border-blue-500/20 px-2 py-0.5 rounded font-mono text-[11px]">
                        {row.category || 'Architecture'}
                      </span>
                    </td>
                    <td className="p-4 text-slate-300 leading-relaxed whitespace-pre-line">
                      {row.content || row.result || 'Standard specifications and verified operating frequencies.'}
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
