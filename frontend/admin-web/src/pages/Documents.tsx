import React, { useEffect, useState } from 'react';
import { FileText, Upload, Trash2, Eye, X, CheckCircle2, AlertCircle } from 'lucide-react';
import { documentsAPI, knowledgeAPI } from '../services/api';

export const Documents: React.FC = () => {
  const [documents, setDocuments] = useState<any[]>([]);
  const [groups, setGroups] = useState<any[]>([]);
  const [selectedGroup, setSelectedGroup] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [previewDoc, setPreviewDoc] = useState<any | null>(null);

  const loadDocuments = async () => {
    setLoading(true);
    try {
      const [docRes, grpRes] = await Promise.all([
        documentsAPI.list(),
        knowledgeAPI.listGroups(),
      ]);
      setDocuments(docRes.data || []);
      setGroups(grpRes.data || []);
      if (grpRes.data?.length > 0 && !selectedGroup) {
        setSelectedGroup(grpRes.data[0].id);
      }
    } catch (err) {
      console.error('Failed to load documents', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadDocuments();
  }, []);

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;

    setUploading(true);
    const formData = new FormData();
    formData.append('file', file);
    if (selectedGroup) {
      formData.append('group_id', selectedGroup);
    }

    try {
      await documentsAPI.upload(formData);
      alert('Document parsed and ingested successfully with MarkItDown!');
      loadDocuments();
    } catch (err) {
      console.error('Upload error', err);
      alert('Failed to parse or upload document.');
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleDelete = async (id: string) => {
    if (!window.confirm('Delete this document?')) return;
    try {
      await documentsAPI.delete(id);
      loadDocuments();
    } catch (err) {
      console.error('Delete error', err);
      alert('Failed to delete document.');
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">Technical Documents & Ingestion</h1>
          <p className="text-xs text-slate-400 mt-1">
            Automated PDF, DOCX & TXT extraction powered by Microsoft MarkItDown
          </p>
        </div>

        {/* Upload Button */}
        <label className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow cursor-pointer transition-colors">
          <Upload className="w-4 h-4" />
          <span>{uploading ? 'Parsing with MarkItDown...' : 'Upload & Parse Document'}</span>
          <input
            type="file"
            accept=".pdf,.docx,.txt,.md"
            onChange={handleFileUpload}
            disabled={uploading}
            className="hidden"
          />
        </label>
      </div>

      {/* Target group selection */}
      <div className="p-4 bg-slate-900 border border-slate-800 rounded-xl flex items-center gap-4 text-xs">
        <span className="font-semibold text-slate-300">Assign to Knowledge Domain:</span>
        <select
          value={selectedGroup}
          onChange={(e) => setSelectedGroup(e.target.value)}
          className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-1.5 text-white"
        >
          {groups.map((g) => (
            <option key={g.id} value={g.id}>{g.name}</option>
          ))}
        </select>
        <span className="text-slate-500 text-[11px]">
          Uploaded specifications are parsed into clean markdown for knowledge matrix synthesis.
        </span>
      </div>

      {/* Documents Table */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold">Document Title</th>
                <th className="p-4 font-semibold">File Type / Size</th>
                <th className="p-4 font-semibold">Parser Engine</th>
                <th className="p-4 font-semibold">Status</th>
                <th className="p-4 font-semibold text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loading ? (
                <tr><td colSpan={5} className="p-8 text-center text-slate-500">Loading documents...</td></tr>
              ) : documents.length === 0 ? (
                <tr>
                  <td colSpan={5} className="p-8 text-center text-slate-500">
                    No documents uploaded. Upload a PDF, Word or Text document to parse hardware specifications.
                  </td>
                </tr>
              ) : (
                documents.map((doc) => (
                  <tr key={doc.id} className="hover:bg-slate-800/40">
                    <td className="p-4 font-bold text-white flex items-center gap-2.5">
                      <FileText className="w-4 h-4 text-cyan-400 shrink-0" />
                      <span>{doc.title || doc.filename}</span>
                    </td>
                    <td className="p-4 text-slate-400">
                      {(doc.file_size ? `${(doc.file_size / 1024).toFixed(1)} KB` : 'Text file')}
                    </td>
                    <td className="p-4 font-mono text-[11px] text-blue-400">
                      MarkItDown v0.1
                    </td>
                    <td className="p-4">
                      <span className="bg-emerald-500/10 text-emerald-400 text-[10px] font-bold px-2 py-0.5 rounded border border-emerald-500/20">
                        PARSED
                      </span>
                    </td>
                    <td className="p-4 text-right">
                      <div className="flex items-center justify-end gap-2">
                        <button
                          onClick={() => setPreviewDoc(doc)}
                          className="p-1.5 text-slate-400 hover:text-cyan-400 hover:bg-slate-800 rounded transition-colors"
                          title="View Parsed Markdown"
                        >
                          <Eye className="w-4 h-4" />
                        </button>
                        <button
                          onClick={() => handleDelete(doc.id)}
                          className="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-slate-800 rounded transition-colors"
                          title="Delete Document"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Preview Modal */}
      {previewDoc && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm animate-fadeIn">
          <div className="relative w-full max-w-3xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl flex flex-col max-h-[85vh] overflow-hidden">
            <div className="px-6 py-4 bg-slate-950 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <FileText className="w-4 h-4 text-cyan-400" />
                <h3 className="font-bold text-white text-sm">{previewDoc.title}</h3>
              </div>
              <button onClick={() => setPreviewDoc(null)} className="text-slate-400 hover:text-white">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 overflow-y-auto flex-1 bg-slate-950/50">
              <pre className="text-xs text-slate-300 font-mono whitespace-pre-wrap leading-relaxed">
                {previewDoc.parsed_content || previewDoc.content || 'No content extracted.'}
              </pre>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
