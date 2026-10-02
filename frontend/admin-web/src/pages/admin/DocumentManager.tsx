import React, { useEffect, useState } from 'react';
import {
  FileText, Upload, Trash2, Send, Eye, GitCompare, X, AlertCircle,
} from 'lucide-react';
import {
  documentsAPI, documentVersionsAPI, knowledgeAPI, getErrorMessage,
} from '../../services/api';
import { useAuth } from '../../context/AuthContext';
import { useTranslation } from '../../context/I18nContext';
import { ROLES } from '../../roles';
import { VersionDiff } from '../../components/VersionDiff';

interface DocumentRow {
  id: string;
  title: string;
  file_type: string;
  group_id: string | null;
  kind?: string | null;
  scope?: string | null;
  docx_session_id?: string | null;
  docx_session_no?: number | null;
  created_at: string;
  latest_version_no: number;
  latest_status: string;
}

interface VersionRow {
  id: string;
  document_id: string;
  version_no: number;
  token_count: number;
  status: string;
  created_by: string;
  created_at: string;
  submitted_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  rejection_note: string | null;
}

const STATUS_STYLE: Record<string, string> = {
  Draft: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
  PendingApproval: 'bg-amber-500/15 text-amber-400 border-amber-500/30',
  Approved: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30',
  Rejected: 'bg-rose-500/15 text-rose-400 border-rose-500/30',
  Superseded: 'bg-slate-700/30 text-slate-400 border-slate-600/30',
  Expired: 'bg-slate-700/30 text-slate-500 border-slate-700/30',
};

                                                                                                                                                                                                                                                                                                                                                                                         
export const DocumentManager: React.FC = () => {
  const { user: actor } = useAuth();
  const { t } = useTranslation();
  const isSystemAdmin = actor?.role === ROLES.SYSTEM_ADMIN;
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [groups, setGroups] = useState<any[]>([]);
  const [selectedGroup, setSelectedGroup] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedDoc, setSelectedDoc] = useState<DocumentRow | null>(null);
  const [versions, setVersions] = useState<VersionRow[]>([]);
  const [loadingVersions, setLoadingVersions] = useState(false);

  const [previewVersion, setPreviewVersion] = useState<{ id: string; content: string; title: string } | null>(null);
  const [diffPayload, setDiffPayload] = useState<{ docId: string; v1: number; v2: number } | null>(null);
  const [diffVersionList, setDiffVersionList] = useState<{ v1: number; v2: number }>({ v1: 0, v2: 0 });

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

  const loadVersions = async (docId: string) => {
    setLoadingVersions(true);
    try {
      const res = await documentVersionsAPI.list(docId);
      setVersions(res.data || []);
      if ((res.data || []).length >= 2) {
        const sorted = [...res.data].sort((a, b) => b.version_no - a.version_no);
        setDiffVersionList({ v1: sorted[1].version_no, v2: sorted[0].version_no });
      }
    } catch (err) {
      console.error('Failed to load versions', err);
    } finally {
      setLoadingVersions(false);
    }
  };

  useEffect(() => {
    loadDocuments();
  }, []);

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setError(null);
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append('file', file);
      if (selectedGroup) fd.append('group_id', selectedGroup);
      fd.append('title', file.name);
      await documentsAPI.create(fd);
      await loadDocuments();
    } catch (err: any) {
      console.error('Upload error', err);
      setError(getErrorMessage(err, t('documents.uploadError')));
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleUploadNewVersion = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !selectedDoc) return;
    setError(null);
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append('file', file);
      await documentVersionsAPI.createNewVersion(selectedDoc.id, fd);
      await loadVersions(selectedDoc.id);
      await loadDocuments();
    } catch (err: any) {
      console.error('Upload new version error', err);
      setError(getErrorMessage(err, t('documents.uploadVersionError')));
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleSubmit = async (versionId: string) => {
    if (!selectedDoc) return;
    try {
      await documentVersionsAPI.submit(selectedDoc.id, versionId);
      await loadVersions(selectedDoc.id);
      await loadDocuments();
    } catch (err: any) {
      console.error('Submit error', err);
      alert(getErrorMessage(err, t('documents.submitError')));
    }
  };

  const handleViewContent = async (versionId: string) => {
    if (!selectedDoc) return;
    try {
      const res = await documentVersionsAPI.get(selectedDoc.id, versionId);
      setPreviewVersion({
        id: versionId,
        title: `${selectedDoc.title} v${res.data.version_no}`,
        content: res.data.content_text || t('documents.emptyContent'),
      });
    } catch (err) {
      console.error('View content error', err);
    }
  };

  const openDoc = (doc: DocumentRow) => {
    setSelectedDoc(doc);
    loadVersions(doc.id);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight flex items-center gap-2">
            <FileText className="w-6 h-6 text-cyan-400" /> {t('documents.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('documents.subtitle')}</p>
        </div>
        {isSystemAdmin ? (
          <label className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow cursor-pointer transition-colors">
            <Upload className="w-4 h-4" />
            <span>{uploading ? t('documents.uploading') : t('documents.upload')}</span>
            <input
              type="file" accept=".pdf,.docx,.txt,.md"
              onChange={handleUpload} disabled={uploading}
              className="hidden"
            />
          </label>
        ) : (
          <span className="text-[11px] text-slate-500 italic">
            {t('documents.adminOnlyUpload')}
          </span>
        )}
      </div>

      {!isSystemAdmin && (
        <div className="p-3 bg-slate-900 border border-slate-800 rounded-xl text-xs text-slate-400">
          {t('documents.docxSourcedNote')}
        </div>
      )}

      {isSystemAdmin && (
        <div className="p-4 bg-slate-900 border border-slate-800 rounded-xl flex items-center gap-4 text-xs">
          <span className="font-semibold text-slate-300">{t('documents.groupLabel')}:</span>
          <select
            value={selectedGroup}
            onChange={(e) => setSelectedGroup(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-1.5 text-white"
          >
            <option value="">{t('documents.noGroup')}</option>
            {groups.map((g) => (
              <option key={g.id} value={g.id}>{g.name}</option>
            ))}
          </select>
        </div>
      )}

      {error && (
        <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="p-4 bg-slate-900 border border-slate-800 rounded-xl flex items-center gap-4 text-xs">
        <span className="font-semibold text-slate-300">{t('documents.groupLabel')}:</span>
        <select
          value={selectedGroup}
          onChange={(e) => setSelectedGroup(e.target.value)}
          className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-1.5 text-white"
        >
          <option value="">{t('documents.noGroup')}</option>
          {groups.map((g) => (
            <option key={g.id} value={g.id}>{g.name}</option>
          ))}
        </select>
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold">{t('documents.colTitle')}</th>
                <th className="p-4 font-semibold">{t('documents.colKind')}</th>
                <th className="p-4 font-semibold">{t('documents.colScope')}</th>
                <th className="p-4 font-semibold">{t('documents.colSession')}</th>
                <th className="p-4 font-semibold">{t('documents.colLatest')}</th>
                <th className="p-4 font-semibold">{t('documents.colStatus')}</th>
                <th className="p-4 font-semibold text-right">{t('documents.colActions')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loading ? (
                <tr><td colSpan={7} className="p-8 text-center text-slate-500">{t('common.loading')}</td></tr>
              ) : documents.length === 0 ? (
                <tr>
                  <td colSpan={7} className="p-8 text-center text-slate-500">
                    {t('documents.empty')}
                  </td>
                </tr>
              ) : (
                documents.map((doc) => (
                  <tr
                    key={doc.id}
                    className={`hover:bg-slate-800/40 cursor-pointer ${selectedDoc?.id === doc.id ? 'bg-slate-800/30' : ''}`}
                    onClick={() => openDoc(doc)}
                  >
                    <td className="p-4 font-bold text-white flex items-center gap-2.5">
                      <FileText className="w-4 h-4 text-cyan-400 shrink-0" />
                      <span>{doc.title}</span>
                    </td>
                    <td className="p-4">
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded border bg-blue-500/10 text-blue-300 border-blue-500/30">
                        {t(`documents.kind_${doc.kind || 'other'}`)}
                      </span>
                    </td>
                    <td className="p-4 text-slate-400 text-[11px]">{doc.scope || '—'}</td>
                    <td className="p-4 text-slate-400 font-mono text-[11px]">
                      {doc.docx_session_no ? `#${doc.docx_session_no}` : '—'}
                    </td>
                    <td className="p-4 font-mono text-slate-300">v{doc.latest_version_no}</td>
                    <td className="p-4">
                      <span className={`text-[10px] font-bold px-2 py-0.5 rounded border ${STATUS_STYLE[doc.latest_status] || 'bg-slate-800 text-slate-300 border-slate-700'}`}>
                        {doc.latest_status}
                      </span>
                    </td>
                    <td className="p-4 text-right text-slate-500 text-[10px]">
                      {t('documents.clickToView')}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {selectedDoc && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center justify-between flex-wrap gap-3">
            <div>
              <h2 className="font-extrabold text-white text-lg">{selectedDoc.title}</h2>
              <p className="text-[10px] text-slate-500 mt-0.5">Document ID: {selectedDoc.id}</p>
            </div>
            {isSystemAdmin && (
              <label className="flex items-center gap-2 px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-lg cursor-pointer">
                <Upload className="w-3.5 h-3.5" />
                <span>{uploading ? t('documents.uploading') : t('documents.uploadVersion')}</span>
                <input
                  type="file" accept=".pdf,.docx,.txt,.md"
                  onChange={handleUploadNewVersion} disabled={uploading}
                  className="hidden"
                />
              </label>
            )}
          </div>

          {versions.length >= 2 && (
            <div className="flex items-center gap-2 text-xs text-slate-300 bg-slate-950/50 border border-slate-800 rounded-lg p-3">
              <GitCompare className="w-3.5 h-3.5 text-cyan-400" />
              <span>{t('documents.compare')}:</span>
              <select
                value={diffVersionList.v1}
                onChange={(e) => setDiffVersionList({ ...diffVersionList, v1: Number(e.target.value) })}
                className="bg-slate-950 border border-slate-700 rounded px-2 py-1 text-white"
              >
                {versions.map(v => <option key={v.id} value={v.version_no}>v{v.version_no}</option>)}
              </select>
              <span>↔</span>
              <select
                value={diffVersionList.v2}
                onChange={(e) => setDiffVersionList({ ...diffVersionList, v2: Number(e.target.value) })}
                className="bg-slate-950 border border-slate-700 rounded px-2 py-1 text-white"
              >
                {versions.map(v => <option key={v.id} value={v.version_no}>v{v.version_no}</option>)}
              </select>
              <button
                onClick={() => setDiffPayload({
                  docId: selectedDoc.id, v1: diffVersionList.v1, v2: diffVersionList.v2
                })}
                className="px-3 py-1 bg-cyan-600 hover:bg-cyan-500 text-white rounded font-bold"
              >
                Xem diff
              </button>
            </div>
          )}

          {loadingVersions ? (
            <div className="text-center text-slate-500 text-sm py-4">{t('common.loading')}</div>
          ) : (
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="text-slate-400 border-b border-slate-800">
                  <th className="py-2 font-semibold">{t('documents.colVersion')}</th>
                  <th className="py-2 font-semibold">Tokens</th>
                  <th className="py-2 font-semibold">{t('documents.colStatus')}</th>
                  <th className="py-2 font-semibold">{t('documents.colCreatedBy')}</th>
                  <th className="py-2 font-semibold">{t('documents.colApprovedBy')}</th>
                  <th className="py-2 font-semibold">{t('documents.colApprovedAt')}</th>
                  <th className="py-2 font-semibold text-right">{t('documents.colActions')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 text-slate-300">
                {versions.map(v => (
                  <tr key={v.id}>
                    <td className="py-2 font-mono text-white">v{v.version_no}</td>
                    <td className="py-2 font-mono">{v.token_count}</td>
                    <td className="py-2">
                      <span className={`text-[10px] font-bold px-2 py-0.5 rounded border ${STATUS_STYLE[v.status] || 'bg-slate-800 text-slate-300 border-slate-700'}`}>
                        {v.status}
                      </span>
                      {v.status === 'Rejected' && v.rejection_note && (
                        <div className="text-[10px] text-rose-300 mt-1 italic">"{v.rejection_note}"</div>
                      )}
                    </td>
                    <td className="py-2">{v.created_by}</td>
                    <td className="py-2">{v.approved_by || '—'}</td>
                    <td className="py-2">{v.approved_at ? new Date(v.approved_at).toLocaleString() : '—'}</td>
                    <td className="py-2 text-right">
                      <div className="flex justify-end gap-1">
                        <button
                          onClick={() => handleViewContent(v.id)}
                          className="p-1 text-slate-400 hover:text-cyan-400"
                          title={t('documents.viewContent')}
                        >
                          <Eye className="w-4 h-4" />
                        </button>
                        {v.status === 'Draft' && v.created_by === actor?.username && (
                          <button
                            onClick={() => handleSubmit(v.id)}
                            className="px-2 py-0.5 text-[10px] bg-amber-500/20 text-amber-300 hover:bg-amber-500/30 border border-amber-500/30 rounded font-bold flex items-center gap-1"
                            title={t('documents.submitForApproval')}
                          >
                            <Send className="w-3 h-3" /> {t('documents.submit')}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      {previewVersion && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm">
          <div className="relative w-full max-w-3xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl flex flex-col max-h-[85vh] overflow-hidden">
            <div className="px-6 py-4 bg-slate-950 border-b border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <FileText className="w-4 h-4 text-cyan-400" />
                <h3 className="font-bold text-white text-sm">{previewVersion.title}</h3>
              </div>
              <button onClick={() => setPreviewVersion(null)} className="text-slate-400 hover:text-white">
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="p-6 overflow-y-auto flex-1 bg-slate-950/50">
              <pre className="text-xs text-slate-300 font-mono whitespace-pre-wrap leading-relaxed">
                {previewVersion.content}
              </pre>
            </div>
          </div>
        </div>
      )}

      {diffPayload && (
        <VersionDiff
          documentId={diffPayload.docId}
          v1No={diffPayload.v1}
          v2No={diffPayload.v2}
          onClose={() => setDiffPayload(null)}
        />
      )}
    </div>
  );
};

export default DocumentManager;
