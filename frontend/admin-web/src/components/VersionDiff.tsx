import React, { useEffect, useState } from 'react';
import { GitCompare, X, Loader2 } from 'lucide-react';
import { documentVersionsAPI, VersionDiffResponse, getErrorMessage } from '../services/api';

interface VersionDiffProps {
  documentId: string;
  v1No: number;
  v2No: number;
  onClose?: () => void;
}

                                                                                                                                                                                                                                                                                                                                        
export const VersionDiff: React.FC<VersionDiffProps> = ({
  documentId,
  v1No,
  v2No,
  onClose,
}) => {
  const [diff, setDiff] = useState<VersionDiffResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await documentVersionsAPI.diff(documentId, v1No, v2No);
        if (!cancelled) setDiff(res.data);
      } catch (err: any) {
        if (!cancelled) {
          setError(getErrorMessage(err, 'Không thể tải diff.'));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [documentId, v1No, v2No]);

  const renderLine = (line: string, idx: number) => {
    let cls = 'text-slate-300';
    let prefix = '  ';
    if (line.startsWith('- ')) {
      cls = 'bg-rose-500/15 text-rose-300 line-through';
      prefix = '- ';
    } else if (line.startsWith('+ ')) {
      cls = 'bg-emerald-500/15 text-emerald-300';
      prefix = '+ ';
    } else if (line.startsWith('? ')) {
      cls = 'text-slate-500 italic';
      prefix = '? ';
    }
    return (
      <div key={idx} className={`font-mono text-xs whitespace-pre-wrap leading-relaxed px-2 ${cls}`}>
        <span className="select-none opacity-50 mr-2">{prefix}</span>
        {line.slice(2) || '\u00A0'}
      </div>
    );
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm">
      <div className="relative w-full max-w-4xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl flex flex-col max-h-[85vh] overflow-hidden">
        <div className="px-6 py-4 bg-slate-950 border-b border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <GitCompare className="w-4 h-4 text-cyan-400" />
            <h3 className="font-bold text-white text-sm">
              So sánh v{v1No} ↔ v{v2No}
            </h3>
            {diff && (
              <span className="text-[10px] text-slate-500 ml-2">
                <span className="text-emerald-400">+{diff.added_lines}</span>{' / '}
                <span className="text-rose-400">-{diff.removed_lines}</span>
              </span>
            )}
          </div>
          {onClose && (
            <button onClick={onClose} className="text-slate-400 hover:text-white">
              <X className="w-5 h-5" />
            </button>
          )}
        </div>

        <div className="p-4 overflow-y-auto flex-1 bg-slate-950/50">
          {loading && (
            <div className="flex items-center gap-2 text-slate-400 text-sm">
              <Loader2 className="w-4 h-4 animate-spin" /> Đang tải diff...
            </div>
          )}
          {error && (
            <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-lg text-rose-400 text-sm">
              {error}
            </div>
          )}
          {diff && diff.diff && (
            <div className="space-y-px">
              {diff.diff.split('\n').map((line, idx) => renderLine(line, idx))}
            </div>
          )}
          {diff && !diff.diff && (
            <div className="text-slate-500 text-sm italic">Không có nội dung để so sánh.</div>
          )}
        </div>
      </div>
    </div>
  );
};

export default VersionDiff;
