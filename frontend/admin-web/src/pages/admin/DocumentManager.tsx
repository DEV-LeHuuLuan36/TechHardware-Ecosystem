import React, { useEffect, useRef, useState } from 'react';
import {
  FileText, Trash2, Send, Eye, GitCompare, X, AlertCircle, RefreshCw, Upload, FileUp,
} from 'lucide-react';
import {
  documentsAPI, documentVersionsAPI, knowledgeAPI, knowledgeBaseAPI, getErrorMessage,
  type KBSessionListItem,
} from '../../services/api';
import { useAuth } from '../../context/AuthContext';
import { useTranslation } from '../../context/I18nContext';
import { canDo } from '../../permissions';
import { Link } from 'react-router-dom';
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

const STATUS_LABEL_KEY: Record<string, string> = {
  Draft: 'documents.statusDraft',
  PendingApproval: 'documents.statusPendingApproval',
  Approved: 'documents.statusApproved',
  Rejected: 'documents.statusRejected',
  Superseded: 'documents.statusSuperseded',
  Expired: 'documents.statusExpired',
};

                                                                                                                                                                                                                                                                                                                                                                                         
export const DocumentManager: React.FC = () => {
  const { user: actor } = useAuth();
  const { t } = useTranslation();
  const uploadRef = useRef<HTMLInputElement>(null);
  const newVersionRef = useRef<HTMLInputElement>(null);
  const canCreate = canDo(actor?.role, 'documents', 'create');
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [groups, setGroups] = useState<any[]>([]);
  const [selectedGroup, setSelectedGroup] = useState<string>('');
  const [sessions, setSessions] = useState<KBSessionListItem[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<string>('');
  const [sessionScope, setSessionScope] = useState<'current' | 'all'>('current');
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedDoc, setSelectedDoc] = useState<DocumentRow | null>(null);
  const [versions, setVersions] = useState<VersionRow[]>([]);
  const [loadingVersions, setLoadingVersions] = useState(false);

  const [previewVersion, setPreviewVersion] = useState<{ id: string; content: string; title: string; status?: string; versionNo?: number; createdAt?: string } | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [diffPayload, setDiffPayload] = useState<{ docId: string; v1: number; v2: number } | null>(null);
  const [diffVersionList, setDiffVersionList] = useState<{ v1: number; v2: number }>({ v1: 0, v2: 0 });

  const loadDocuments = async () => {
    setLoading(true);
    try {
      const params = sessionScope === 'current'
        ? (selectedSessionId
          ? { session_id: selectedSessionId }
          : { session_filter: 'current' })
        : {};
      const [docRes, grpRes] = await Promise.all([
        documentsAPI.list(params),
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
    const loadSessions = async () => {
      try {
        const res = await knowledgeBaseAPI.sessions();
        const list = res.data || [];
        setSessions(list);
        const current = list.find((s) => s.status === 'Current');
        if (current) setSelectedSessionId(current.id);
      } catch (err) {
        console.error('Failed to load data sessions', err);
      }
    };
    loadSessions();
  }, []);

  useEffect(() => {
    loadDocuments();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionScope, selectedSessionId]);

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
    setPreviewLoading(true);
    setPreviewVersion({ id: versionId, content: '', title: '' });
    try {
      const res = await documentVersionsAPI.get(selectedDoc.id, versionId);
      setPreviewVersion({
        id: versionId,
        title: `${selectedDoc.title} · ${t('documents.docVersionLabel')}${res.data.version_no} · ${t(STATUS_LABEL_KEY[res.data.status] || 'documents.viewContent')}`,
        content: res.data.content_text || t('documents.emptyContent'),
        status: res.data.status,
        versionNo: res.data.version_no,
        createdAt: res.data.created_at,
      });
    } catch (err) {
      console.error('View content error', err);
      setPreviewVersion(null);
      alert(getErrorMessage(err, t('documents.viewContentError', 'Không tải được nội dung.')));
    } finally {
      setPreviewLoading(false);
    }
  };

  /**
   * View the latest version of a document directly from the document
   * row. Fetches the versions list and opens the most recent one —
   * this is the entry point that the task's "Xem nội dung" button
   * needs, because the version table only appears after the row is
   * selected.
   */
  const handleViewLatest = async (doc: DocumentRow) => {
    setPreviewLoading(true);
    setPreviewVersion({ id: '', content: '', title: '' });
    try {
      const res = await documentVersionsAPI.list(doc.id);
      const list = (res.data || []) as VersionRow[];
      if (list.length === 0) {
        setPreviewVersion(null);
        alert(t('documents.viewContentEmpty', 'Tài liệu này chưa có phiên bản nào.'));
        return;
      }
      // versions are returned DESC by version_no; first row = latest.
      const latest = [...list].sort((a, b) => b.version_no - a.version_no)[0];
      const detail = await documentVersionsAPI.get(doc.id, latest.id);
      setPreviewVersion({
        id: latest.id,
        title: `${doc.title} · ${t('documents.docVersionLabel')}${detail.data.version_no} · ${t(STATUS_LABEL_KEY[detail.data.status] || 'documents.viewContent')}`,
        content: detail.data.content_text || t('documents.emptyContent'),
        status: detail.data.status,
        versionNo: detail.data.version_no,
        createdAt: detail.data.created_at,
      });
    } catch (err) {
      console.error('View latest error', err);
      setPreviewVersion(null);
      alert(getErrorMessage(err, t('documents.viewContentError', 'Không tải được nội dung.')));
    } finally {
      setPreviewLoading(false);
    }
  };

  const openDoc = (doc: DocumentRow) => {
    setSelectedDoc(doc);
    loadVersions(doc.id);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight flex items-center gap-2">
            <FileText className="w-6 h-6 text-cyan-400" /> {t('documents.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('documents.subtitle')}</p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1">
            <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
              {t('documents.sessionScopeLabel', 'Phạm vi phiên bản')}
            </span>
            <select
              value={sessionScope}
              onChange={(e) => setSessionScope(e.target.value as 'current' | 'all')}
              className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-300 focus:outline-none"
            >
              <option value="current">{t('documents.sessionScopeCurrent', 'Phiên bản hiện tại')}</option>
              <option value="all">{t('documents.sessionScopeAll', 'Tất cả phiên bản')}</option>
            </select>
          </label>
          {sessionScope === 'current' && (
            <label className="flex flex-col gap-1">
              <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                {t('documents.sessionLabel', 'Phiên bản dữ liệu')}
              </span>
              <select
                value={selectedSessionId}
                onChange={(e) => setSelectedSessionId(e.target.value)}
                className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-300 focus:outline-none"
              >
                {sessions.map((s) => (
                  <option key={s.id} value={s.id}>
                    {t('dashboard.sessionOption', {
                      no: String(s.session_no),
                      name: s.session_name || s.filename,
                    })}
                    {s.status === 'Current' ? ` — ${t('dashboard.sessionCurrent', 'Hiện tại')}` : ''}
                  </option>
                ))}
              </select>
            </label>
          )}
          {canCreate && (
            <>
              <input
                ref={uploadRef}
                type="file"
                accept=".txt,.md,.pdf,.docx"
                className="hidden"
                onChange={handleUpload}
              />
              <button
                type="button"
                onClick={() => uploadRef.current?.click()}
                disabled={uploading}
                className="px-3 py-2 bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white text-xs font-bold rounded-lg inline-flex items-center gap-1.5"
              >
                {uploading
                  ? <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  : <FileUp className="w-3.5 h-3.5" />}
                {t('documents.upload', 'Tải tài liệu')}
              </button>
            </>
          )}
        </div>
      </div>

      <div className="p-3 bg-slate-900 border border-slate-800 rounded-xl text-xs text-slate-400">
        {t('documents.docxSourcedNote')}{' '}
        <Link to="/docx-sessions" className="text-cyan-400 hover:text-cyan-300 font-semibold">
          {t('documents.docxSourcedLink')}
        </Link>
        .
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
                    className={`hover:bg-slate-800/40 ${selectedDoc?.id === doc.id ? 'bg-slate-800/30' : ''}`}
                  >
                    <td className="p-4 font-bold text-white">
                      <button
                        type="button"
                        onClick={() => openDoc(doc)}
                        className="flex items-center gap-2.5 text-left w-full"
                      >
                        <FileText className="w-4 h-4 text-cyan-400 shrink-0" />
                        <span>{doc.title}</span>
                      </button>
                    </td>
                    <td className="p-4">
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded border bg-blue-500/10 text-blue-300 border-blue-500/30">
                        {t(`documents.kind_${doc.kind || 'other'}`)}
                      </span>
                    </td>
                    <td className="p-4 text-slate-400 text-[11px]">{doc.scope || '—'}</td>
                    <td className="p-4 text-slate-400 font-mono text-[11px]">
                      {doc.docx_session_no
                        ? `${t('documents.dataVersionLabel')}${doc.docx_session_no}`
                        : '—'}
                    </td>
                    <td className="p-4 font-mono text-slate-300">
                      {t('documents.docVersionLabel')}{doc.latest_version_no}
                    </td>
                    <td className="p-4">
                      <span className={`text-[10px] font-bold px-2 py-0.5 rounded border ${STATUS_STYLE[doc.latest_status] || 'bg-slate-800 text-slate-300 border-slate-700'}`}>
                        {t(STATUS_LABEL_KEY[doc.latest_status] || 'documents.statusApproved')}
                      </span>
                    </td>
                    <td className="p-4 text-right">
                      <div className="flex justify-end items-center gap-2">
                        <button
                          type="button"
                          onClick={(e) => { e.stopPropagation(); handleViewLatest(doc); }}
                          className="px-2.5 py-1 text-[10px] bg-cyan-500/15 text-cyan-300 hover:bg-cyan-500/30 border border-cyan-500/30 rounded font-bold flex items-center gap-1"
                        >
                          <Eye className="w-3 h-3" /> {t('documents.viewContent')}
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

      {selectedDoc && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center justify-between flex-wrap gap-3">
            <div>
              <h2 className="font-extrabold text-white text-lg">{selectedDoc.title}</h2>
              <p className="text-[10px] text-slate-500 mt-0.5">Document ID: {selectedDoc.id}</p>
            </div>
            {canCreate && (
              <>
                <input
                  ref={newVersionRef}
                  type="file"
                  accept=".txt,.md,.pdf,.docx"
                  className="hidden"
                  onChange={handleUploadNewVersion}
                />
                <button
                  type="button"
                  onClick={() => newVersionRef.current?.click()}
                  disabled={uploading}
                  className="px-3 py-1.5 bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white text-xs font-bold rounded-lg inline-flex items-center gap-1.5"
                >
                  {uploading
                    ? <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                    : <Upload className="w-3.5 h-3.5" />}
                  {t('documents.uploadNewVersion', 'Tải bản mới')}
                </button>
              </>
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
                        {t(STATUS_LABEL_KEY[v.status] || 'documents.viewContent')}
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
                          className="px-2 py-0.5 text-[10px] bg-cyan-500/15 text-cyan-300 hover:bg-cyan-500/30 border border-cyan-500/30 rounded font-bold flex items-center gap-1"
                        >
                          <Eye className="w-3 h-3" /> {t('documents.viewContent')}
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
            <div className="px-6 py-4 bg-slate-950 border-b border-slate-800 flex items-center justify-between gap-3">
              <div className="flex items-center gap-2 min-w-0">
                <FileText className="w-4 h-4 text-cyan-400 shrink-0" />
                <h3 className="font-bold text-white text-sm truncate">{previewVersion.title || t('documents.viewContent')}</h3>
              </div>
              <button
                type="button"
                onClick={() => setPreviewVersion(null)}
                aria-label={t('common.close')}
                className="text-slate-400 hover:text-white p-1 rounded transition-colors"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="px-6 py-2 bg-slate-900/50 border-b border-slate-800 text-[11px] text-slate-400 flex items-center gap-3 flex-wrap">
              {previewVersion.versionNo != null && (
                <span>
                  {t('documents.colVersion')}: {t('documents.docVersionLabel')}{previewVersion.versionNo}
                </span>
              )}
              {previewVersion.status && (
                <span>
                  {t('documents.colStatus')}: {t(STATUS_LABEL_KEY[previewVersion.status] || 'documents.viewContent')}
                </span>
              )}
              {previewVersion.createdAt && (
                <span>
                  {t('documents.colCreatedAt')}: {new Date(previewVersion.createdAt).toLocaleString('vi-VN')}
                </span>
              )}
            </div>
            <div className="p-6 overflow-y-auto flex-1 bg-slate-950/50">
              {previewLoading ? (
                <div className="flex items-center justify-center py-12 text-slate-400 text-sm">
                  <RefreshCw className="w-4 h-4 mr-2 animate-spin" /> {t('common.loading')}
                </div>
              ) : previewVersion.content ? (
                <pre className="text-xs text-slate-300 font-mono whitespace-pre-wrap leading-relaxed">
                  {previewVersion.content}
                </pre>
              ) : (
                <div className="text-sm text-slate-500 italic">{t('documents.emptyContent')}</div>
              )}
            </div>
            <div className="px-6 py-3 bg-slate-950 border-t border-slate-800 flex justify-end">
              <button
                type="button"
                onClick={() => setPreviewVersion(null)}
                className="px-4 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded text-xs font-semibold transition-colors"
              >
                {t('common.close')}
              </button>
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
