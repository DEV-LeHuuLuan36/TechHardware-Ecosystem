import React from 'react';
import { useState } from 'react';
import {
  Upload, FileSpreadsheet, FileText, Image as ImageIcon,
  AlertCircle, CheckCircle2, RefreshCw, ChevronDown, FilePlus2,
} from 'lucide-react';
import {
  docxSessionsAPI,
  ingestionAPI,
  getErrorMessage,
  getErrorCategory,
  getErrorCategoryLabel,
  type DocxPreviewResponse,
} from '../../services/api';
import { useTranslation } from '../../context/I18nContext';
import { useAuth } from '../../context/AuthContext';

                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            

type Kind = 'products' | 'document' | 'image' | 'docxSession';

interface RowError {
  row: string;
  column: string;
  message: string;
}

interface PreviewState {
  kind: Kind;
  filename: string;
  file_size_bytes: number;
  sha256: string;
  row_count: number;
  preview_rows: any[];
  row_errors: RowError[];
  detected_columns: string[];
  token_count: number;
  token_count_estimated: boolean;
  extracted_title?: string;
  extracted_text_preview?: string;
  file_path?: string; // opaque token returned by backend for /commit
}

export const Ingestion: React.FC = () => {
  const { t } = useTranslation();
  const { user: actor } = useAuth();
  // Only SALES_MANAGER + SYSTEM_ADMIN can upload a new DOCX session.
  const canUploadSession = actor?.role === 'SALES_MANAGER' || actor?.role === 'SYSTEM_ADMIN';
  const [tab, setTab] = useState<Kind>(canUploadSession ? 'docxSession' : 'products');
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const [busy, setBusy] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitDecision, setSubmitDecision] = useState<'submit_for_review' | 'approve'>('submit_for_review');
  const [error, setError] = useState<string | null>(null);
  const [commitResult, setCommitResult] = useState<any>(null);

  // For image SKU input
  const [imageSku, setImageSku] = useState('');
  const [imageFiles, setImageFiles] = useState<FileList | null>(null);

  // For document batch
  const [documentFiles, setDocumentFiles] = useState<FileList | null>(null);

  const reset = () => {
    setPreview(null);
    setError(null);
    setCommitResult(null);
  };

  /* ----- products (Excel/CSV) preview ----- */
  const handleProductsPreview = async (file: File) => {
    reset();
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append('kind', 'products');
      fd.append('file', file);
      const { data } = await ingestionAPI.preview(fd);
      setPreview({ ...data, kind: 'products' });
    } catch (e: any) {
      setError(getErrorMessage(e, t('ingestion.previewError')));
    } finally {
      setBusy(false);
    }
  };

  const handleProductsCommit = async () => {
    if (!preview) return;
    setSubmitting(true);
    try {
      const body = {
        kind: 'products',
        sha256: preview.sha256,
        filename: preview.filename,
        decision: submitDecision,
        products: preview.preview_rows.map((r: any) => ({
          sku: r.sku,
          name: r.name,
          model_family: r.model_family,
          category_slug: r.category_slug,
          brand: r.brand,
          variant_sku: r.variant_sku,
          price: r.price ? Number(r.price) : null,
          stock_qty: r.stock_qty ? Number(r.stock_qty) : null,
          accessory_fits: r.accessory_fits || [],
          warranty_months: r.warranty_months ? Number(r.warranty_months) : null,
          warranty_type: r.warranty_type || 'ChinhHang',
          status: r.status || 'Active',
          short_desc: r.short_desc,
          description: r.description,
        })),
      };
      const { data } = await ingestionAPI.commit(body);
      setCommitResult(data);
    } catch (e: any) {
      setError(getErrorMessage(e, 'Commit failed'));
    } finally {
      setSubmitting(false);
    }
  };

  /* ----- documents (PDF/DOCX) — uses /upload-document shortcut ----- */
  const handleDocumentsUpload = async () => {
    if (!documentFiles || documentFiles.length === 0) {
      setError('Chọn ít nhất 1 tài liệu');
      return;
    }
    setBusy(true);
    try {
      const fd = new FormData();
      Array.from(documentFiles).forEach(f => fd.append('files', f));
      const { data } = await ingestionAPI.uploadDocuments(fd);
      setCommitResult({ documents: data });
    } catch (e: any) {
      setError(getErrorMessage(e, t('ingestion.uploadError')));
    } finally {
      setBusy(false);
    }
  };

  /* ----- images ----- */
  const handleImagesUpload = async () => {
    if (!imageSku.trim()) {
      setError('Nhập SKU cho ảnh');
      return;
    }
    if (!imageFiles || imageFiles.length === 0) {
      setError('Chọn ít nhất 1 ảnh');
      return;
    }
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append('sku', imageSku.trim());
      Array.from(imageFiles).forEach(f => fd.append('files', f));
      const { data } = await ingestionAPI.uploadImages(fd);
      setCommitResult({ images: data.images, skipped: data.skipped });
    } catch (e: any) {
      setError(getErrorMessage(e, t('ingestion.uploadError')));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6 p-6">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-100">
            {t('ingestion.title')}
          </h1>
          <p className="text-sm text-slate-400 mt-1">{t('ingestion.subtitle')}</p>
        </div>
      </header>

      <div className="flex gap-2 border-b border-slate-700">
        {canUploadSession && (
          <TabButton active={tab === 'docxSession'} onClick={() => { setTab('docxSession'); reset(); }} icon={FilePlus2} label={t('docxSessions.sectionTitle')} />
        )}
        <TabButton active={tab === 'products'} onClick={() => { setTab('products'); reset(); }} icon={FileSpreadsheet} label={t('ingestion.tabProducts')} />
        <TabButton active={tab === 'document'} onClick={() => { setTab('document'); reset(); }} icon={FileText} label={t('ingestion.tabDocument')} />
        <TabButton active={tab === 'image'} onClick={() => { setTab('image'); reset(); }} icon={ImageIcon} label={t('ingestion.tabImage')} />
      </div>

      {error && (
        <div className="rounded-md bg-rose-500/10 border border-rose-500/40 px-4 py-3 text-sm text-rose-300">
          <AlertCircle className="inline mr-2" size={16} />
          {error}
        </div>
      )}

      {commitResult && (
        <div className="rounded-md bg-emerald-500/10 border border-emerald-500/40 px-4 py-3 text-sm text-emerald-300">
          <CheckCircle2 className="inline mr-2" size={16} />
          Hoàn tất. Xem chi tiết phía dưới.
        </div>
      )}

      {tab === 'products' && (
        <ProductsTab
          busy={busy}
          preview={preview}
          onPreview={handleProductsPreview}
          onCommit={handleProductsCommit}
          committing={submitting}
          decision={submitDecision}
          onDecisionChange={setSubmitDecision}
          commitResult={commitResult}
        />
      )}

      {tab === 'document' && (
        <DocumentTab
          busy={busy}
          onUpload={handleDocumentsUpload}
          files={documentFiles}
          onFilesChange={setDocumentFiles}
          commitResult={commitResult}
        />
      )}

      {tab === 'docxSession' && canUploadSession && (
        <DocxSessionTab />
      )}

      {tab === 'image' && (
        <ImageTab
          busy={busy}
          sku={imageSku}
          onSkuChange={setImageSku}
          files={imageFiles}
          onFilesChange={setImageFiles}
          onUpload={handleImagesUpload}
          commitResult={commitResult}
        />
      )}
    </div>
  );
};

const TabButton: React.FC<{
  active: boolean;
  onClick: () => void;
  icon: any;
  label: string;
}> = ({ active, onClick, icon: Icon, label }) => (
  <button
    onClick={onClick}
    className={
      'flex items-center gap-2 px-4 py-2 text-sm font-medium border-b-2 -mb-px ' +
      (active
        ? 'border-cyan-400 text-cyan-300'
        : 'border-transparent text-slate-400 hover:text-slate-200')
    }
  >
    <Icon size={16} />
    {label}
  </button>
);

const ProductsTab: React.FC<{
  busy: boolean;
  preview: PreviewState | null;
  onPreview: (f: File) => void;
  onCommit: () => void;
  committing: boolean;
  decision: 'submit_for_review' | 'approve';
  onDecisionChange: (d: 'submit_for_review' | 'approve') => void;
  commitResult: any;
}> = ({ busy, preview, onPreview, onCommit, committing, decision, onDecisionChange, commitResult }) => {
  const [file, setFile] = useState<File | null>(null);

  return (
    <div className="space-y-4">
      <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
        <label className="block text-sm text-slate-300">
          File Excel hoặc CSV (50–500 dòng)
        </label>
        <input
          type="file"
          accept=".xlsx,.xls,.csv"
          onChange={e => setFile(e.target.files?.[0] ?? null)}
          className="block w-full text-sm text-slate-300
            file:mr-3 file:py-2 file:px-4
            file:rounded-md file:border-0 file:text-sm file:font-medium
            file:bg-cyan-500/15 file:text-cyan-300 hover:file:bg-cyan-500/25"
        />
        <button
          disabled={!file || busy}
          onClick={() => file && onPreview(file)}
          className="rounded-md bg-cyan-600 hover:bg-cyan-500 disabled:bg-slate-700
            text-white text-sm font-medium px-4 py-2 inline-flex items-center gap-2"
        >
          {busy ? <RefreshCw size={16} className="animate-spin" /> : <Upload size={16} />}
          Xem trước (Preview)
        </button>
      </div>

      {preview && (
        <PreviewPanel preview={preview} onCommit={onCommit} committing={committing} decision={decision} onDecisionChange={onDecisionChange} />
      )}

      {commitResult && commitResult.detail && (
        <ResultTable commitResult={commitResult} />
      )}
    </div>
  );
};

const PreviewPanel: React.FC<{
  preview: PreviewState;
  onCommit: () => void;
  committing: boolean;
  decision: 'submit_for_review' | 'approve';
  onDecisionChange: (d: 'submit_for_review' | 'approve') => void;
}> = ({ preview, onCommit, committing, decision, onDecisionChange }) => (
  <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
    <div className="flex items-center justify-between">
      <h2 className="text-base font-semibold text-slate-100">
        Preview · {preview.preview_rows.length}/{preview.row_count} dòng hợp lệ
      </h2>
      <span className="text-xs text-slate-500 font-mono">
        sha256:{preview.sha256.slice(0, 12)}…
      </span>
    </div>

    {preview.row_errors.length > 0 && (
      <div className="rounded-md bg-amber-500/10 border border-amber-500/30 p-3">
        <p className="text-amber-300 text-sm font-medium">
          {preview.row_errors.length} cảnh báo (KHÔNG chặn commit)
        </p>
        <ul className="text-xs text-amber-200/80 mt-2 space-y-1 max-h-40 overflow-y-auto">
          {preview.row_errors.slice(0, 20).map((err, i) => (
            <li key={i}>
              Row {err.row} · {err.column} — {err.message}
            </li>
          ))}
        </ul>
      </div>
    )}

    {preview.preview_rows.length > 0 && (
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-slate-400 border-b border-slate-700">
              {Object.keys(preview.preview_rows[0]).slice(0, 7).map(c => (
                <th key={c} className="text-left py-2 px-2">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody className="text-slate-200">
            {preview.preview_rows.slice(0, 20).map((row, i) => (
              <tr key={i} className="border-b border-slate-800">
                {Object.values(row).slice(0, 7).map((v: any, j) => (
                  <td key={j} className="py-1.5 px-2">{String(v ?? '')}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {preview.preview_rows.length > 20 && (
          <p className="text-xs text-slate-500 mt-2">
            … and {preview.preview_rows.length - 20} more rows
          </p>
        )}
      </div>
    )}

    <div className="flex items-center gap-3 pt-2">
      <label className="text-sm text-slate-300">Sau khi import:</label>
      <select
        value={decision}
        onChange={e => onDecisionChange(e.target.value as any)}
        className="bg-slate-800 text-slate-200 text-sm rounded px-2 py-1 border border-slate-600"
      >
        <option value="submit_for_review">submit_for_review (Draft chờ duyệt)</option>
        <option value="approve">approve (chỉ SYSTEM_ADMIN)</option>
      </select>
      <button
        onClick={onCommit}
        disabled={committing}
        className="ml-auto rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-700
          text-white text-sm font-medium px-4 py-2"
      >
        {committing ? 'Đang ghi…' : 'Xác nhận & Ghi'}
      </button>
    </div>
  </div>
);

const ResultTable: React.FC<{ commitResult: any }> = ({ commitResult }) => (
  <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4">
    <h2 className="text-base font-semibold text-slate-100 mb-3">Kết quả commit</h2>
    <div className="grid grid-cols-3 gap-3 text-sm mb-4">
      <Stat label="Created" value={commitResult.detail?.filter((d: any) => d.status === 'created').length ?? 0} />
      <Stat label="Updated" value={commitResult.updated_products ?? 0} />
      <Stat label="Skipped" value={commitResult.skipped_products ?? 0} />
    </div>
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="text-slate-400 border-b border-slate-700">
            <th className="text-left py-2 px-2">SKU</th>
            <th className="text-left py-2 px-2">Status</th>
            <th className="text-left py-2 px-2">Reason</th>
          </tr>
        </thead>
        <tbody className="text-slate-200">
          {commitResult.detail?.map((d: any, i: number) => (
            <tr key={i} className="border-b border-slate-800">
              <td className="py-1.5 px-2 font-mono">{d.sku ?? d.document_id}</td>
              <td className="py-1.5 px-2">{d.status}</td>
              <td className="py-1.5 px-2 text-slate-400">{d.reason ?? ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  </div>
);

const Stat: React.FC<{ label: string; value: number }> = ({ label, value }) => (
  <div className="rounded bg-slate-800/50 p-3">
    <div className="text-xs text-slate-400">{label}</div>
    <div className="text-xl text-cyan-300 font-semibold">{value}</div>
  </div>
);

const DocumentTab: React.FC<{
  busy: boolean;
  files: FileList | null;
  onFilesChange: (files: FileList | null) => void;
  onUpload: () => void;
  commitResult: any;
}> = ({ busy, files, onFilesChange, onUpload, commitResult }) => (
  <div className="space-y-4">
    <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
      <label className="block text-sm text-slate-300">
        Chọn nhiều file PDF/DOCX — mỗi file sẽ tạo một Document với v1 Draft
      </label>
      <input
        type="file"
        multiple
        accept=".pdf,.docx"
        onChange={e => onFilesChange(e.target.files)}
        className="block w-full text-sm text-slate-300
          file:mr-3 file:py-2 file:px-4 file:rounded-md
          file:border-0 file:text-sm file:font-medium
          file:bg-cyan-500/15 file:text-cyan-300"
      />
      <button
        disabled={!files || busy}
        onClick={onUpload}
        className="rounded-md bg-cyan-600 hover:bg-cyan-500 disabled:bg-slate-700
          text-white text-sm font-medium px-4 py-2 inline-flex items-center gap-2"
      >
        <Upload size={16} />
        {busy ? 'Đang upload…' : `Upload ${files?.length ?? 0} file`}
      </button>
    </div>

    {commitResult?.documents && (
      <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4">
        <h3 className="text-sm font-medium text-slate-200 mb-2">
          Tài liệu đã tạo (Draft, chờ duyệt)
        </h3>
        <ul className="text-xs text-slate-300 space-y-1">
          {commitResult.documents.map((d: any, i: number) => (
            <li key={i} className="font-mono">
              {d.document_id} · v{d.version_no} · {d.status} ·
              tokens: {d.token_count}
            </li>
          ))}
        </ul>
      </div>
    )}
  </div>
);

const ImageTab: React.FC<{
  busy: boolean;
  sku: string;
  onSkuChange: (s: string) => void;
  files: FileList | null;
  onFilesChange: (f: FileList | null) => void;
  onUpload: () => void;
  commitResult: any;
}> = ({ busy, sku, onSkuChange, files, onFilesChange, onUpload, commitResult }) => (
  <div className="space-y-4">
    <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
      <label className="block text-sm text-slate-300">
        SKU sản phẩm
      </label>
      <input
        type="text"
        value={sku}
        onChange={e => onSkuChange(e.target.value)}
        placeholder="APPLE-IP18P"
        className="w-full bg-slate-800 text-slate-200 text-sm rounded px-3 py-2
          border border-slate-600 focus:border-cyan-400 focus:outline-none"
      />
      <label className="block text-sm text-slate-300">Hình ảnh (PNG/JPG/WebP)</label>
      <input
        type="file"
        multiple
        accept="image/png,image/jpeg,image/webp,image/gif"
        onChange={e => onFilesChange(e.target.files)}
        className="block w-full text-sm text-slate-300
          file:mr-3 file:py-2 file:px-4 file:rounded-md
          file:border-0 file:text-sm file:font-medium
          file:bg-cyan-500/15 file:text-cyan-300"
      />
      <button
        disabled={!files || busy}
        onClick={onUpload}
        className="rounded-md bg-cyan-600 hover:bg-cyan-500 disabled:bg-slate-700
          text-white text-sm font-medium px-4 py-2 inline-flex items-center gap-2"
      >
        <Upload size={16} />
        {busy ? 'Đang lưu…' : `Upload ${files?.length ?? 0} ảnh`}
      </button>
    </div>

    {commitResult?.images && (
      <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4">
        <h3 className="text-sm font-medium text-slate-200 mb-2">
          Ảnh đã lưu ({commitResult.images.length})
        </h3>
        <p className="text-xs text-slate-500 mb-2">
          Paths là chuỗi — nhúng vào <code>product.images</code> qua API products.
        </p>
        <ul className="text-xs text-slate-300 space-y-1">
          {commitResult.images.map((img: any, i: number) => (
            <li key={i} className="font-mono">
              {img.path} · {img.size_bytes}B · {img.mime_type}
            </li>
          ))}
        </ul>
        {commitResult.skipped?.length > 0 && (
          <div className="mt-3 text-rose-300">
            <strong>Bị bỏ qua:</strong>
            <ul className="mt-1 space-y-1">
              {commitResult.skipped.map((s: any, i: number) => (
                <li key={i}>{s.filename} — {s.reason}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    )}
  </div>
);

// ---------------------------------------------------------------------------
// DOCX session upload tab
// ---------------------------------------------------------------------------
const DocxSessionTab: React.FC = () => {
  const { t } = useTranslation();
  const [file, setFile] = useState<File | null>(null);
  const [sessionName, setSessionName] = useState('');
  const [preview, setPreview] = useState<DocxPreviewResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submittedNo, setSubmittedNo] = useState<number | null>(null);

  const handlePreview = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    setSubmittedNo(null);
    try {
      const { data } = await docxSessionsAPI.preview(file);
      setPreview(data);
    } catch (e: any) {
      const cat = getErrorCategory(e);
      setError(getErrorCategoryLabel(cat, t) + ' — ' + getErrorMessage(e, t('docxSessions.submitError')));
    } finally {
      setBusy(false);
    }
  };

  const handleSubmit = async () => {
    if (!file) return;
    setSubmitting(true);
    setError(null);
    try {
      const { data } = await docxSessionsAPI.submit(file, sessionName || undefined);
      if (data?.ok && data.session) {
        setSubmittedNo(data.session.session_no || 0);
        setPreview(null);
        setFile(null);
        setSessionName('');
      } else {
        setError(getErrorMessage(data, t('docxSessions.submitError')));
      }
    } catch (e: any) {
      setError(getErrorMessage(e, t('docxSessions.submitError')));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
        <h2 className="text-base font-semibold text-slate-100">
          {t('docxSessions.sectionTitle')}
        </h2>
        <p className="text-xs text-slate-400">{t('docxSessions.sectionSubtitle')}</p>
        <div className="flex flex-wrap gap-2">
          <a
            href={docxSessionsAPI.templateUrl()}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-2 px-3 py-2 rounded-md bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 border border-slate-600"
          >
            <FileText size={14} /> {t('docxSessions.downloadTemplate')}
          </a>
          <a
            href={docxSessionsAPI.downloadCurrentUrl()}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-2 px-3 py-2 rounded-md bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 border border-slate-600"
          >
            <FileText size={14} /> {t('docxSessions.downloadCurrent')}
          </a>
        </div>
        <label className="block text-xs font-medium text-slate-300 mt-2">
          {t('docxSessions.sessionNameLabel')}
        </label>
        <input
          type="text"
          value={sessionName}
          onChange={e => setSessionName(e.target.value)}
          placeholder={t('docxSessions.sessionNamePlaceholder')}
          className="w-full bg-slate-800 text-slate-200 text-sm rounded px-3 py-2 border border-slate-600 focus:border-cyan-400 focus:outline-none"
        />
        <label className="block text-xs font-medium text-slate-300 mt-2">
          {t('docxSessions.chooseFile')}
        </label>
        <input
          type="file"
          accept=".docx"
          onChange={e => { setFile(e.target.files?.[0] ?? null); setPreview(null); setSubmittedNo(null); }}
          className="block w-full text-sm text-slate-300
            file:mr-3 file:py-2 file:px-4
            file:rounded-md file:border-0 file:text-sm file:font-medium
            file:bg-cyan-500/15 file:text-cyan-300 hover:file:bg-cyan-500/25"
        />
        <button
          disabled={!file || busy}
          onClick={handlePreview}
          className="rounded-md bg-cyan-600 hover:bg-cyan-500 disabled:bg-slate-700 text-white text-sm font-medium px-4 py-2 inline-flex items-center gap-2"
        >
          {busy ? <RefreshCw size={16} className="animate-spin" /> : <Upload size={16} />}
          {t('docxSessions.preview')}
        </button>
      </div>

      {error && (
        <div className="rounded-md bg-rose-500/10 border border-rose-500/40 px-4 py-3 text-sm text-rose-300">
          <AlertCircle className="inline mr-2" size={16} /> {error}
        </div>
      )}

      {submittedNo !== null && (
        <div className="rounded-md bg-emerald-500/10 border border-emerald-500/40 px-4 py-3 text-sm text-emerald-300">
          <CheckCircle2 className="inline mr-2" size={16} />
          {t('docxSessions.submitted', { no: String(submittedNo) })}
        </div>
      )}

      {preview && (
        <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
          <h3 className="text-sm font-semibold text-slate-100">
            {preview.filename} · {preview.counts.product_groups} {t('docxSessions.countsProductGroups')}
          </h3>

          {/* Counts grid */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs">
            <DocxStat label={t('docxSessions.countsProductGroups')} value={preview.counts.product_groups} />
            <DocxStat label={t('docxSessions.countsVariants')} value={preview.counts.products} />
            <DocxStat label={t('docxSessions.countsGuides')} value={preview.counts.guides} />
            <DocxStat label={t('docxSessions.countsPolicies')} value={preview.counts.policies} />
            <DocxStat label={t('docxSessions.countsTiers')} value={preview.counts.discount_tiers} />
            <DocxStat label={t('docxSessions.countsCombos')} value={preview.counts.combos} />
            <DocxStat label={t('docxSessions.countsOthers')} value={preview.counts.others} />
            <DocxStat label="Images" value={preview.counts.images} />
          </div>

          {preview.errors.length > 0 && (
            <div className="rounded-md bg-rose-500/10 border border-rose-500/30 p-3">
              <p className="text-rose-300 text-sm font-medium">
                {t('docxSessions.errorsLabel', { count: String(preview.errors.length) })}
              </p>
              <ul className="text-xs text-rose-200/80 mt-2 space-y-1 max-h-40 overflow-y-auto">
                {preview.errors.slice(0, 20).map((e, i) => (
                  <li key={i}>Row {e.row} · {e.column} — {e.message}</li>
                ))}
              </ul>
            </div>
          )}

          {preview.warnings.length > 0 && (
            <div className="rounded-md bg-amber-500/10 border border-amber-500/30 p-3">
              <p className="text-amber-300 text-sm font-medium">
                {t('docxSessions.warningsLabel', { count: String(preview.warnings.length) })}
              </p>
              <ul className="text-xs text-amber-200/80 mt-2 space-y-1 max-h-40 overflow-y-auto">
                {preview.warnings.slice(0, 20).map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Diff block */}
          <div className="rounded-md bg-slate-950/60 border border-slate-700 p-3 space-y-2">
            <p className="text-xs font-semibold text-slate-300">
              {t('docxSessions.diffLabel')}
            </p>
            <div className="grid grid-cols-2 md:grid-cols-3 gap-2 text-xs">
              <DiffStat
                label={t('docxSessions.countsProductGroups')}
                add={preview.diff_vs_current.product_count_delta}
                remove={0}
                kind="products"
              />
              <DiffStat
                label={t('docxSessions.countsGuides')}
                add={preview.diff_vs_current.guides_count_delta}
                remove={0}
                kind="guides"
              />
              <DiffStat
                label={t('docxSessions.countsPolicies')}
                add={preview.diff_vs_current.policies_count_delta}
                remove={0}
                kind="policies"
              />
              <DiffStat
                label={t('docxSessions.countsTiers')}
                add={preview.diff_vs_current.discount_tier_count_delta}
                remove={0}
                kind="tiers"
              />
              <DiffStat
                label={t('docxSessions.countsCombos')}
                add={preview.diff_vs_current.combos_count_delta}
                remove={0}
                kind="combos"
              />
            </div>
          </div>

          <div className="flex items-center gap-2 pt-1">
            <button
              onClick={handleSubmit}
              disabled={submitting || preview.errors.length > 0}
              className="ml-auto rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-700 text-white text-sm font-medium px-4 py-2 inline-flex items-center gap-2"
            >
              {submitting ? <RefreshCw size={16} className="animate-spin" /> : <Upload size={16} />}
              {submitting ? '…' : t('docxSessions.submit')}
            </button>
          </div>
        </div>
      )}

      {!preview && !error && !file && (
        <p className="text-xs text-slate-500">{t('docxSessions.previewIdle')}</p>
      )}
    </div>
  );
};

const DocxStat: React.FC<{ label: string; value: number }> = ({ label, value }) => (
  <div className="rounded bg-slate-800/60 p-2">
    <div className="text-[10px] uppercase text-slate-400 tracking-wide">{label}</div>
    <div className="text-base font-semibold text-cyan-300">{value}</div>
  </div>
);

const DiffStat: React.FC<{
  label: string;
  add: number;
  remove: number;
  kind: 'products' | 'guides' | 'policies' | 'tiers' | 'combos';
}> = ({ label, add, remove, kind }) => {
  const { t } = useTranslation();
  const sign = (n: number) => (n > 0 ? `+${n}` : `${n}`);
  const fmtKey = `docxSessions.diff${
    kind.charAt(0).toUpperCase() + kind.slice(1)
  }`;
  return (
    <div className="rounded bg-slate-900 border border-slate-700 p-2">
      <div className="text-[10px] uppercase text-slate-400 tracking-wide">{label}</div>
      <div className="text-xs font-mono text-slate-200 mt-1">
        {sign(add)} / {sign(remove)}
      </div>
      <div className="text-[10px] text-slate-500">{t(fmtKey, { add: String(add), remove: String(remove) })}</div>
    </div>
  );
};

export default Ingestion;
