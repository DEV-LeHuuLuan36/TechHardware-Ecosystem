import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Plus,
  Search,
  Edit2,
  X,
  Cpu,
  AlertCircle,
  Wrench,
  Image as ImageIcon,
  Layers,
  Lock,
} from 'lucide-react';
import {
  productsAPI, categoriesAPI, ingestionAPI,
  getErrorMessage,
} from '../services/api';
import { useTranslation } from '../context/I18nContext';
import { useAuth } from '../context/AuthContext';
import { canDo } from '../permissions';
import { ROLES } from '../roles';
import { formatVND, productImageUrl } from '../utils/format';




interface VariantSpec {
  variant_sku: string;
  storage?: string | null;
  color?: string | null;
  region?: string | null;
  price: number;
  stock_qty: number;
  image_url?: string | null;
}

interface ProductSpec {
  key: string;
  value: string;
  unit?: string | null;
  normalized_value?: string | null;
}

interface WarrantySpec {
  months: number;
  type: 'ChinhHang' | 'NhapKhau';
  conditions_doc_id?: string | null;
}

interface AdminProduct {
  id: string;
  name: string;
  slug: string;
  brand: string;
  sku: string;
  model_family: string;
  category_id: string;
  status: 'Active' | 'Discontinued';
  variants: VariantSpec[];
  accessory_fits: string[];
  specs: ProductSpec[];
  short_desc?: string | null;
  description?: string | null;
  images: string[];
  thumbnail?: string | null;
  warranty?: WarrantySpec | null;
  is_featured: boolean;
  rating: number;
  review_count: number;
  created_at?: string;
  current_session_id?: string | null;
}

function totalStock(p: AdminProduct): number {
  if (!p.variants) return 0;
  return p.variants.reduce((sum, v) => sum + (v.stock_qty || 0), 0);
}

/** True when the row was written by an approved DOCX session.
 *
 * Such rows are locked in the API (409 PRODUCT_MANAGED_BY_SESSION) so the
 * catalogue can only change through a reviewed session.
 */
function isSessionManaged(p: AdminProduct): boolean {
  return !!p.current_session_id;
}

function priceRangeLabel(p: AdminProduct): string {
  const prices = (p.variants || []).map((v) => Number(v.price) || 0);
  if (prices.length === 0) return '—';
  const min = Math.min(...prices);
  const max = Math.max(...prices);
  if (min === max) return formatVND(min);
  return `${formatVND(min)} – ${formatVND(max)}`;
}

function specsToMap(specs: ProductSpec[] | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  (specs || []).forEach((s) => {
    if (s.key) out[s.key] = s.value;
  });
  return out;
}

function mapToSpecs(obj: Record<string, string>): ProductSpec[] {
  return Object.entries(obj)
    .filter(([k]) => k.trim().length > 0)
    .map(([k, v]) => ({ key: k, value: v }));
}

export const Products: React.FC = () => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const canCreate = canDo(user?.role, 'products', 'create');
  const canEdit = canDo(user?.role, 'products', 'edit');
  // SYSTEM_ADMIN holds full catalogue authority, so session-owned rows
  // stay editable for that role even though the API locks them for
  // everyone else.
  const isSysAdmin = user?.role === ROLES.SYSTEM_ADMIN;
  const [products, setProducts] = useState<AdminProduct[]>([]);
  const [totalProducts, setTotalProducts] = useState(0);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [categories, setCategories] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('');
  const [sessionFilter, setSessionFilter] = useState<'current' | 'out_of_session' | 'all'>('current');
  const [page, setPage] = useState(1);
  const PAGE_SIZE = 24;

  const [isModalOpen, setIsModalOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingVariants, setEditingVariants] = useState<VariantSpec[]>([]);
  const [expandedRows, setExpandedRows] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const [imageBusy, setImageBusy] = useState(false);
  const [imageError, setImageError] = useState<string | null>(null);
  const [zoomImage, setZoomImage] = useState<{ src: string; alt: string } | null>(null);
  const imageInputRef = useRef<HTMLInputElement | null>(null);

                                          
  const [formData, setFormData] = useState({
    name: '',
    slug: '',
    brand: '',
    category_id: '',
    sku: '',
    model_family: '',
    status: 'Active' as 'Active' | 'Discontinued',
    is_featured: false,
    short_desc: '',
    description: '',
    images_text: '',
    warranty_months: 12,
    warranty_type: 'ChinhHang' as 'ChinhHang' | 'NhapKhau',
    variant_sku: '',
    variant_storage: '',
    variant_color: '',
    variant_region: 'VN',
    variant_price: 199.99,
    variant_stock_qty: 10,
    specs_text: 'screen_size=6.1"\nbattery_mah=3200\nweight_g=180',
  });

  const loadData = async () => {
    setLoading(true);
    try {
      const res = await productsAPI.list({
        limit: 100,
        skip: 0,
        session_filter: sessionFilter,
      });
      const items = (res.data as any)?.items ?? [];
      const total = (res.data as any)?.total ?? items.length;
      const session = (res.data as any)?.current_session_id ?? null;
      setProducts(items as AdminProduct[]);
      setTotalProducts(total);
      setCurrentSessionId(session);
      const catRes = await categoriesAPI.list();
      setCategories(catRes.data || []);
    } catch (err) {
      console.error('Failed to load products', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionFilter]);

  const handleOpenAdd = () => {
    setEditingId(null);
    setEditingVariants([]);
    setFormData({
      name: '',
      slug: '',
      brand: '',
      category_id: categories[0]?.id || '',
      sku: '',
      model_family: '',
      status: 'Active',
      is_featured: false,
      short_desc: '',
      description: '',
      images_text: '',
      warranty_months: 12,
      warranty_type: 'ChinhHang',
      variant_sku: '',
      variant_storage: '',
      variant_color: '',
      variant_region: 'VN',
      variant_price: 199.99,
      variant_stock_qty: 10,
      specs_text: 'screen_size=6.1"\nbattery_mah=3200\nweight_g=180',
    });
    setModalError(null);
    setIsModalOpen(true);
  };

  const handleOpenEdit = (p: AdminProduct) => {
    const firstVariant = (p.variants && p.variants[0]) || null;
    setEditingVariants((p.variants || []).map((v) => ({ ...v })));
    const variantImage =
      (p.variants || []).find((v) => (v as any).image_url)
        ?.image_url || '';
    const representative =
      p.thumbnail ||
      (p.images && p.images.length > 0 ? p.images[0] : '') ||
      variantImage ||
      '';
    setEditingId(p.id);
    setFormData({
      name: p.name,
      slug: p.slug,
      brand: p.brand,
      category_id: p.category_id,
      sku: p.sku,
      model_family: p.model_family,
      status: p.status,
      is_featured: !!p.is_featured,
      short_desc: p.short_desc ?? '',
      description: p.description ?? '',
      images_text: representative,
      warranty_months: p.warranty?.months ?? 12,
      warranty_type: p.warranty?.type ?? 'ChinhHang',
      variant_sku: firstVariant?.variant_sku ?? '',
      variant_storage: firstVariant?.storage ?? '',
      variant_color: firstVariant?.color ?? '',
      variant_region: firstVariant?.region ?? 'VN',
      variant_price: firstVariant?.price ?? 0,
      variant_stock_qty: firstVariant?.stock_qty ?? 0,
      specs_text: (p.specs || [])
        .map((s) => (s.unit ? `${s.key}=${s.value} (${s.unit})` : `${s.key}=${s.value}`))
        .join('\n'),
    });
    setModalError(null);
    setIsModalOpen(true);
  };


  const parseSpecs = (raw: string): ProductSpec[] => {
    const out: ProductSpec[] = [];
    raw.split('\n').forEach((line) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      const eq = trimmed.indexOf('=');
      if (eq <= 0) return;
      const key = trimmed.slice(0, eq).trim();
      let value = trimmed.slice(eq + 1).trim();
      let unit: string | null = null;
      const unitMatch = value.match(/^(.*?)\s*\(([^)]+)\)\s*$/);
      if (unitMatch) {
        value = unitMatch[1].trim();
        unit = unitMatch[2].trim();
      }
      out.push({ key, value, unit });
    });
    return out;
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setModalError(null);

    const specs = parseSpecs(formData.specs_text);
    // Preserve all stored variants: update the edited row in place,
    // keep every other variant (SKU, price, stock, specs, image).
    let variants: VariantSpec[] = [];
    if (editingId) {
      const base = (editingVariants || []).map((v) => ({ ...v }));
      const idx = base.findIndex((v) => v.variant_sku === formData.variant_sku);
      const patched: VariantSpec = {
        variant_sku: formData.variant_sku,
        storage: formData.variant_storage || null,
        color: formData.variant_color || null,
        region: formData.variant_region || null,
        price: Number(formData.variant_price),
        stock_qty: Number(formData.variant_stock_qty),
        image_url: (base[idx] as any)?.image_url ?? (base[0] as any)?.image_url ?? null,
      };
      if (formData.variant_sku) {
        if (idx >= 0) base[idx] = { ...base[idx], ...patched };
        else base.unshift(patched);
      }
      variants = base.filter((v) => v.variant_sku);
    } else if (formData.variant_sku) {
      variants.push({
        variant_sku: formData.variant_sku,
        storage: formData.variant_storage || null,
        color: formData.variant_color || null,
        region: formData.variant_region || null,
        price: Number(formData.variant_price),
        stock_qty: Number(formData.variant_stock_qty),
      });
    }

    const payload = {
      name: formData.name,
      slug: formData.slug || formData.name.toLowerCase().replace(/[^a-z0-9]+/g, '-'),
      brand: formData.brand,
      sku: formData.sku,
      model_family: formData.model_family,
      category_id: formData.category_id,
      status: formData.status,
      is_featured: formData.is_featured,
      short_desc: formData.short_desc || formData.name,
      description: formData.description,
      thumbnail: (() => {
        const seen = new Set<string>();
        for (const raw of formData.images_text.split('\n')) {
          const s = raw.trim();
          if (!s) continue;
          if (seen.has(s)) continue;
          seen.add(s);
          return s;
        }
        return '';
      })(),
      images: (() => {
        const seen = new Set<string>();
        for (const raw of formData.images_text.split('\n')) {
          const s = raw.trim();
          if (!s || seen.has(s)) continue;
          seen.add(s);
          return [s];
        }
        return [];
      })(),
      accessory_fits: [],
      specs,
      warranty: {
        months: Number(formData.warranty_months),
        type: formData.warranty_type,
        conditions_doc_id: null,
      },
      variants,
    };

    try {
      if (editingId) {
        await productsAPI.update(editingId, payload);
      } else {
        await productsAPI.create(payload);
      }
      setIsModalOpen(false);
      loadData();
      } catch (err: any) {
      console.error('Save product error', err);
      setModalError(getErrorMessage(err, t('products.saveFailed')));
    } finally {
      setSaving(false);
    }
  };

  const currentImageList = useMemo(
    () => {
      const seen = new Set<string>();
      const out: string[] = [];
      for (const raw of (formData.images_text || '').split('\n')) {
        const s = raw.trim();
        if (!s || seen.has(s)) continue;
        seen.add(s);
        out.push(s);
      }
      return out;
    },
    [formData.images_text],
  );

  const handleImageFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const sku = formData.variant_sku || formData.sku;
    if (!sku) {
      setImageError(t('products.imageNeedSku'));
      return;
    }
    setImageBusy(true);
    setImageError(null);
    try {
      const fd = new FormData();
      fd.append('sku', sku);
      Array.from(files).forEach((file) => {
        if (!/^image\/(jpeg|jpg|png|webp)$/i.test(file.type)) {
          throw new Error('jpg/png/webp only');
        }
        if (file.size > 5 * 1024 * 1024) {
          throw new Error('5 MB limit per image');
        }
        fd.append('files', file);
      });
      const res = await ingestionAPI.uploadImages(fd);
      const saved = (res.data as any)?.images ?? [];
      const newPaths = saved.map((i: { path?: string }) => i.path).filter(Boolean) as string[];
      if (newPaths.length === 0) {
        setImageError(t('products.imageSaveFailed'));
        return;
      }
      const combined = [...currentImageList, ...newPaths];
      setFormData({ ...formData, images_text: combined.join('\n') });
    } catch (err: any) {
      console.error('Image upload error', err);
      setImageError(getErrorMessage(err, t('products.imageSaveFailed')));
    } finally {
      setImageBusy(false);
      if (imageInputRef.current) imageInputRef.current.value = '';
    }
  };

  const handleRemoveImage = (index: number) => {
    const next = currentImageList.slice();
    next.splice(index, 1);
    setFormData({ ...formData, images_text: next.join('\n') });
  };

  const filteredProducts = useMemo(() => products.filter((p) => {
    const matchSearch =
      p.name?.toLowerCase().includes(search.toLowerCase()) ||
      p.brand?.toLowerCase().includes(search.toLowerCase()) ||
      p.sku?.toLowerCase().includes(search.toLowerCase()) ||
      p.model_family?.toLowerCase().includes(search.toLowerCase());
    let matchCat = true;
    if (selectedCategory) {
      const cat = categories.find((c) => c.id === selectedCategory);
      const wanted = new Set<string>([selectedCategory]);
      if (cat) {
        if (cat.slug) wanted.add(cat.slug);
        if (cat.name) wanted.add(cat.name);
      }
      matchCat = wanted.has(p.category_id);
    }
    return matchSearch && matchCat;
  }), [products, search, selectedCategory, categories]);

  const displayedTotal = !search && !selectedCategory
    ? totalProducts
    : filteredProducts.length;
  const totalPages = Math.max(1, Math.ceil(filteredProducts.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pageRows = filteredProducts.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);
  useEffect(() => { setPage(1); }, [search, selectedCategory]);

  return (
    <div className="space-y-6">
      {}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">
            {t('products.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('products.subtitle')}</p>
        </div>

        {canCreate && (
          <button
            onClick={handleOpenAdd}
            className="flex items-center gap-2 px-4 py-2.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow-lg transition-colors cursor-pointer"
          >
            <Plus className="w-4 h-4" /> {t('products.addNew')}
          </button>
        )}
      </div>

      {}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3 flex-1 max-w-md">
          <div className="relative w-full">
            <input
              type="text"
              placeholder={t('products.searchPlaceholder')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full pl-9 pr-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs text-white placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
            />
            <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
          </div>
        </div>

        <div className="flex items-center gap-3">
          <select
            value={selectedCategory}
            onChange={(e) => setSelectedCategory(e.target.value)}
            className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-300 focus:outline-none"
          >
            <option value="">{t('products.allCategories')}</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
          <select
            value={sessionFilter}
            onChange={(e) => setSessionFilter(e.target.value as 'current' | 'out_of_session' | 'all')}
            title={t('products.sessionFilterLabel')}
            className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-300 focus:outline-none"
          >
            <option value="current">{t('products.sessionFilterCurrent')}</option>
            <option value="out_of_session">{t('products.sessionFilterOut')}</option>
            <option value="all">{t('products.sessionFilterAll')}</option>
          </select>
          <span className="text-xs text-slate-400">
            {displayedTotal} {t('products.foundSuffix')}
          </span>
        </div>
      </div>

      {}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold">{t('products.colDevice')}</th>
                <th className="p-4 font-semibold">{t('products.colBrand')}</th>
                <th className="p-4 font-semibold">{t('products.colPrice')}</th>
                <th className="p-4 font-semibold">{t('products.colStock')}</th>
                <th className="p-4 font-semibold">{t('products.colSaleStatus')}</th>
                <th className="p-4 font-semibold">{t('products.colStockStatus')}</th>
                <th className="p-4 font-semibold">{t('products.colWarranty')}</th>
                <th className="p-4 font-semibold text-right">{t('products.actions')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loading ? (
                <tr>
                  <td colSpan={8} className="p-8 text-center text-slate-400">
                    {t('products.loading')}
                  </td>
                </tr>
              ) : pageRows.length === 0 ? (
                <tr>
                  <td colSpan={8} className="p-8 text-center text-slate-500">
                    {t('products.empty')}
                  </td>
                </tr>
              ) : (
                pageRows.map((p) => {
                  const stock = totalStock(p);
                  const expanded = expandedRows.has(p.id);
                  const toggleRow = () => {
                    setExpandedRows((prev) => {
                      const next = new Set(prev);
                      if (next.has(p.id)) next.delete(p.id);
                      else next.add(p.id);
                      return next;
                    });
                  };
                  return (
                    <React.Fragment key={p.id}>
                    <tr className="hover:bg-slate-800/40">
                      <td className="p-4">
                        <div className="flex items-center gap-3">
                          <ProductImageCell product={p} onZoom={(src, alt) => setZoomImage({ src, alt })} />
                          <div>
                            <div className="font-bold text-white line-clamp-1 max-w-xs">
                              {p.name}
                            </div>
                            <span className="text-[10px] text-slate-500 font-mono">
                              {p.sku}
                            </span>
                          </div>
                        </div>
                      </td>
                      <td className="p-4">
                        <div className="font-semibold text-slate-200 uppercase">
                          {p.brand}
                        </div>
                        <div className="text-[10px] text-slate-500">{p.model_family}</div>
                      </td>
                      <td className="p-4 font-extrabold text-cyan-400">
                        {priceRangeLabel(p)}
                        <div className="text-[10px] text-slate-500 font-normal mt-0.5">
                          {(p.variants?.length || 0) > 1
                            ? t('products.priceFromHint', 'Giá từ biến thể rẻ nhất trong phạm vi đang chọn')
                            : t('products.singlePriceHint', 'Giá niêm yết biến thể duy nhất')}
                        </div>
                        {(p.variants?.length || 0) > 1 && (
                          <button
                            type="button"
                            onClick={toggleRow}
                            className="mt-1 text-[10px] text-slate-400 hover:text-cyan-300 font-semibold"
                            aria-expanded={expanded}
                          >
                            {expanded
                              ? t('products.hideVariants', 'Ẩn {n} biến thể').replace('{n}', String(p.variants.length))
                              : t('products.showVariants', 'Xem {n} biến thể').replace('{n}', String(p.variants.length))}
                          </button>
                        )}
                      </td>
                      <td className="p-4">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                            stock > 0
                              ? 'bg-emerald-500/10 text-emerald-400'
                              : 'bg-rose-500/10 text-rose-400'
                          }`}
                          title={t('products.totalStockHint', 'Tổng tồn các biến thể trong phạm vi đang chọn')}
                        >
                          {stock} {t('products.inStockSuffix')}
                        </span>
                      </td>
                      <td className="p-4">
                        <span
                          className={`inline-flex px-2 py-0.5 rounded-full text-[10px] font-bold ${
                            (p as any).current_session_id && currentSessionId && (p as any).current_session_id === currentSessionId
                              ? 'bg-cyan-500/10 text-cyan-300 border border-cyan-500/30'
                              : 'bg-amber-500/10 text-amber-300 border border-amber-500/30'
                          }`}
                        >
                          {(p as any).current_session_id && currentSessionId && (p as any).current_session_id === currentSessionId
                            ? t('products.statusActive')
                            : t('products.statusOutOfSession', 'Không thuộc phiên hiện tại')}
                        </span>
                      </td>
                      <td className="p-4">
                        <span
                          className={`inline-flex px-2 py-0.5 rounded-full text-[10px] font-bold ${
                            stock > 0
                              ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30'
                              : 'bg-rose-500/10 text-rose-400 border border-rose-500/30'
                          }`}
                        >
                          {stock > 0
                            ? t('products.stockStatusInStock')
                            : t('products.stockStatusOutOfStock')}
                        </span>
                      </td>
                      <td className="p-4 text-emerald-400 font-semibold">
                        {p.warranty ? `${p.warranty.months}M` : '—'}
                        {p.warranty && (
                          <div className="text-[10px] text-slate-500 font-normal">
                            {p.warranty.type === 'ChinhHang'
                              ? t('products.warrantyTypeChinhHang')
                              : t('products.warrantyTypeNhapKhau')}
                          </div>
                        )}
                      </td>
                      <td className="p-4 text-right">
                        {!canEdit ? (
                          <span
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/50 px-2 py-1 text-[10px] font-medium text-slate-400"
                            title={t('products.editNotAllowed')}
                          >
                            <Lock size={12} /> {t('products.editLockedBadge')}
                          </span>
                        ) : isSessionManaged(p) && !isSysAdmin ? (
                          <span
                            className="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-[10px] font-medium text-amber-300"
                            title={t('products.editLockedBySession')}
                          >
                            <Lock size={12} /> {t('products.editLockedBadge')}
                          </span>
                        ) : (
                          <button
                            onClick={() => handleOpenEdit(p)}
                            className="p-1.5 rounded-lg text-slate-400 hover:text-cyan-400 hover:bg-slate-800 transition-colors"
                            title={t('products.editTitle')}
                          >
                            <Edit2 className="w-4 h-4" />
                          </button>
                        )}
                      </td>
                    </tr>
                    {expanded && (p.variants?.length || 0) > 1 && (
                      <tr className="bg-slate-950/60">
                        <td colSpan={8} className="px-6 pb-4">
                          <div className="text-[11px] text-slate-400 font-semibold mb-1">
                            {t('products.colVariants', 'Biến thể')} · {t('products.sessionFilterLabel', 'Phạm vi')}: {sessionFilter === 'current' ? t('products.sessionFilterCurrent') : sessionFilter === 'all' ? t('products.sessionFilterAll') : t('products.sessionFilterOut')}
                          </div>
                          <div className="overflow-x-auto border border-slate-800 rounded-lg">
                            <table className="w-full text-[11px]">
                              <tbody className="divide-y divide-slate-800/60">
                                {(p.variants || []).map((v) => (
                                  <tr key={v.variant_sku}>
                                    <td className="px-3 py-1.5 font-mono text-slate-300">{v.variant_sku}</td>
                                    <td className="px-3 py-1.5 text-slate-400">{[v.storage, v.color, v.region].filter(Boolean).join(' · ') || '—'}</td>
                                    <td className="px-3 py-1.5 text-cyan-300 font-semibold whitespace-nowrap">{formatVND(Number(v.price) || 0)}</td>
                                    <td className="px-3 py-1.5 text-slate-300 whitespace-nowrap">{v.stock_qty} {t('products.inStockSuffix')}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </td>
                      </tr>
                    )}
                    </React.Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {}
      {isModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm animate-fadeIn">
          <div className="relative w-full max-w-3xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl flex flex-col max-h-[90vh] overflow-hidden">
            <div className="px-6 py-4 bg-slate-950 border-b border-slate-800 flex items-center justify-between">
              <h3 className="text-base font-bold text-white">
                {editingId ? t('products.editModalTitle') : t('products.addModalTitle')}
              </h3>
              <button
                onClick={() => setIsModalOpen(false)}
                className="text-slate-400 hover:text-white p-1"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleSave} className="p-6 overflow-y-auto space-y-5 text-xs">
              {modalError && (
                <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400 flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{modalError}</span>
                </div>
              )}

              {}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div className="sm:col-span-2 space-y-1.5">
                  <label className="text-slate-300 font-semibold">{t('products.labelName')} *</label>
                  <input
                    type="text"
                    required
                    value={formData.name}
                    onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">{t('products.labelBrand')} *</label>
                  <input
                    type="text"
                    required
                    value={formData.brand}
                    onChange={(e) => setFormData({ ...formData, brand: e.target.value })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">{t('products.labelCategory')} *</label>
                  <select
                    value={formData.category_id}
                    onChange={(e) =>
                      setFormData({ ...formData, category_id: e.target.value })
                    }
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
                  >
                    {categories.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">{t('products.labelSku')} *</label>
                  <input
                    type="text"
                    required
                    value={formData.sku}
                    onChange={(e) => setFormData({ ...formData, sku: e.target.value })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">{t('products.labelModelFamily')} *</label>
                  <input
                    type="text"
                    required
                    value={formData.model_family}
                    onChange={(e) =>
                      setFormData({ ...formData, model_family: e.target.value })
                    }
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">{t('products.labelStatus')}</label>
                  <select
                    value={formData.status}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        status: e.target.value as 'Active' | 'Discontinued',
                      })
                    }
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                  >
                    <option value="Active">{t('products.statusActive')}</option>
                    <option value="Discontinued">{t('products.statusDiscontinued')}</option>
                  </select>
                </div>
              </div>

              {}
              <div className="p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-3">
                <div className="font-bold text-cyan-400 flex items-center gap-1.5">
                  <Layers className="w-3.5 h-3.5" /> {t('products.variantHeader')}
                </div>
                {editingId && editingVariants.length > 1 && (
                  <div className="overflow-x-auto border border-slate-800 rounded-lg">
                    <table className="w-full text-[11px]">
                      <thead>
                        <tr className="text-slate-500 text-left">
                          <th className="px-2 py-1.5 font-semibold">{t('products.colVariants', 'Biến thể')}</th>
                          <th className="px-2 py-1.5 font-semibold">{t('products.variantPrice')}</th>
                          <th className="px-2 py-1.5 font-semibold">{t('products.variantStock')}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {editingVariants.map((v) => (
                          <tr key={v.variant_sku}>
                            <td className="px-2 py-1.5 font-mono text-slate-200">{v.variant_sku}</td>
                            <td className="px-2 py-1.5">
                              <input
                                type="number"
                                step="1000"
                                value={v.price}
                                onChange={(e) => {
                                  const price = Number(e.target.value);
                                  setEditingVariants((prev) => prev.map((x) => (x.variant_sku === v.variant_sku ? { ...x, price } : x)));
                                  if (v.variant_sku === formData.variant_sku) setFormData((f) => ({ ...f, variant_price: price }));
                                }}
                                className="w-28 px-2 py-1 bg-slate-900 border border-slate-700 rounded text-white"
                              />
                            </td>
                            <td className="px-2 py-1.5">
                              <input
                                type="number"
                                value={v.stock_qty}
                                onChange={(e) => {
                                  const stock_qty = Number(e.target.value);
                                  setEditingVariants((prev) => prev.map((x) => (x.variant_sku === v.variant_sku ? { ...x, stock_qty } : x)));
                                  if (v.variant_sku === formData.variant_sku) setFormData((f) => ({ ...f, variant_stock_qty: stock_qty }));
                                }}
                                className="w-20 px-2 py-1 bg-slate-900 border border-slate-700 rounded text-white"
                              />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                  <div className="space-y-1">
                    <label className="text-slate-400">{t('products.variantSku')}</label>
                    <input
                      type="text"
                      required
                      value={formData.variant_sku}
                      onChange={(e) =>
                        setFormData({ ...formData, variant_sku: e.target.value })
                      }
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white font-mono"
                      placeholder={t('products.variantSkuPlaceholder')}
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">{t('products.variantStorage')}</label>
                    <input
                      type="text"
                      value={formData.variant_storage}
                      onChange={(e) =>
                        setFormData({ ...formData, variant_storage: e.target.value })
                      }
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                      placeholder={t('products.variantStoragePlaceholder')}
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">{t('products.variantColor')}</label>
                    <input
                      type="text"
                      value={formData.variant_color}
                      onChange={(e) =>
                        setFormData({ ...formData, variant_color: e.target.value })
                      }
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                      placeholder={t('products.variantColorPlaceholder')}
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">{t('products.variantRegion')}</label>
                    <input
                      type="text"
                      value={formData.variant_region}
                      onChange={(e) =>
                        setFormData({ ...formData, variant_region: e.target.value })
                      }
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">{t('products.variantPrice')}</label>
                    <input
                      type="number"
                      step="1000"
                      required
                      value={formData.variant_price}
                      onChange={(e) =>
                        setFormData({
                          ...formData,
                          variant_price: Number(e.target.value),
                        })
                      }
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">{t('products.variantStock')}</label>
                    <input
                      type="number"
                      required
                      value={formData.variant_stock_qty}
                      onChange={(e) =>
                        setFormData({
                          ...formData,
                          variant_stock_qty: Number(e.target.value),
                        })
                      }
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    />
                  </div>
                </div>
              </div>

              {}
              <div className="p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-3">
                <div className="font-bold text-cyan-400 flex items-center gap-1.5">
                  <Wrench className="w-3.5 h-3.5" /> {t('products.warrantyHeader')}
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <label className="text-slate-400">{t('products.warrantyMonths')}</label>
                    <input
                      type="number"
                      min={0}
                      max={120}
                      value={formData.warranty_months}
                      onChange={(e) =>
                        setFormData({
                          ...formData,
                          warranty_months: Number(e.target.value),
                        })
                      }
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">{t('products.warrantyType')}</label>
                    <select
                      value={formData.warranty_type}
                      onChange={(e) =>
                        setFormData({
                          ...formData,
                          warranty_type: e.target.value as 'ChinhHang' | 'NhapKhau',
                        })
                      }
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    >
                      <option value="ChinhHang">{t('products.warrantyOfficial')}</option>
                      <option value="NhapKhau">{t('products.warrantyImported')}</option>
                    </select>
                  </div>
                </div>
              </div>

              {}
              <div className="space-y-1.5">
                <label className="text-slate-300 font-semibold">
                  {t('products.specsLabel')}
                </label>
                <p className="text-[11px] text-slate-500">
                  {t('products.specsHelp')}
                </p>
                <textarea
                  rows={4}
                  value={formData.specs_text}
                  onChange={(e) => setFormData({ ...formData, specs_text: e.target.value })}
                  className="w-full p-2.5 bg-slate-950 border border-slate-700 rounded-lg text-cyan-300 font-mono text-xs"
                />
              </div>

              {}
              <div className="space-y-2">
                <label className="text-slate-300 font-semibold">
                  {t('products.imagesLabel')}
                </label>
                <p className="text-[11px] text-slate-500">
                  {t('products.imagesHelp')}
                </p>
                <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
                  {currentImageList.map((path, idx) => (
                    <div
                      key={`${path}-${idx}`}
                      className="relative aspect-square bg-slate-950 border border-slate-800 rounded-lg overflow-hidden group"
                    >
                      <img
                        src={productImageUrl(path)}
                        alt={`image-${idx}`}
                        className="w-full h-full object-cover"
                      />
                      <button
                        type="button"
                        onClick={() => handleRemoveImage(idx)}
                        className="absolute top-1 right-1 p-1 rounded bg-slate-900/80 text-rose-300 opacity-0 group-hover:opacity-100 transition-opacity"
                        title={t('products.imageRemove')}
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    onClick={() => imageInputRef.current?.click()}
                    disabled={imageBusy}
                    className="aspect-square border border-dashed border-slate-700 rounded-lg flex flex-col items-center justify-center text-slate-400 hover:text-cyan-300 hover:border-cyan-500/50 transition-colors text-[11px] font-semibold disabled:opacity-50"
                  >
                    <Plus className="w-4 h-4" />
                    {imageBusy ? t('products.imageUploading') : t('products.imageAdd')}
                  </button>
                </div>
                <input
                  ref={imageInputRef}
                  type="file"
                  accept="image/jpeg,image/jpg,image/png,image/webp"
                  multiple
                  className="hidden"
                  onChange={(e) => handleImageFiles(e.target.files)}
                />
                {imageError && (
                  <p className="text-[11px] text-rose-400 flex items-center gap-1">
                    <AlertCircle className="w-3 h-3" /> {imageError}
                  </p>
                )}
              </div>

              {}
              <div className="pt-4 border-t border-slate-800 flex items-center justify-end gap-3">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 font-semibold rounded-lg"
                >
                  {t('common.cancel')}
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-5 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-lg shadow cursor-pointer"
                >
                  {saving ? t('products.saving') : t('products.save')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {zoomImage && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/85 backdrop-blur-sm"
          onClick={() => setZoomImage(null)}
          role="dialog"
          aria-modal="true"
          aria-label={`Ảnh lớn ${zoomImage.alt}`}
        >
          <div className="relative max-w-3xl w-full" onClick={(e) => e.stopPropagation()}>
            <img
              src={zoomImage.src}
              alt={zoomImage.alt}
              className="w-full max-h-[80vh] object-contain rounded-2xl bg-slate-950 border border-slate-800"
            />
            <p className="mt-2 text-xs text-slate-400 truncate">{zoomImage.alt}</p>
            <button
              type="button"
              onClick={() => setZoomImage(null)}
              className="absolute top-2 right-2 p-2 rounded-lg bg-slate-900/85 text-slate-200 hover:text-white border border-slate-700"
              aria-label="Đóng ảnh lớn"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {}
      {totalPages > 1 && (
        <div className="flex items-center justify-end gap-3 text-xs text-slate-400">
          <span>
            {t('products.pageOf', {
              page: String(safePage),
              total: String(totalPages),
            })}
          </span>
          <button
            type="button"
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            disabled={safePage <= 1}
            className="px-3 py-1.5 bg-slate-900 border border-slate-700 rounded text-slate-200 hover:bg-slate-800 disabled:opacity-40"
          >
            ‹
          </button>
          <button
            type="button"
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            disabled={safePage >= totalPages}
            className="px-3 py-1.5 bg-slate-900 border border-slate-700 rounded text-slate-200 hover:bg-slate-800 disabled:opacity-40"
          >
            ›
          </button>
        </div>
      )}
    </div>
  );
};

/** Small image cell that renders the first image (or thumbnail)
 *  cropped with object-cover. If no image is set we show a
 *  deterministic placeholder so the row never goes solid black. */
const ProductImageCell: React.FC<{ product: AdminProduct; onZoom?: (src: string, alt: string) => void }> = ({ product, onZoom }) => {
  const variantImage =
    (product.variants || []).find((v) => (v as any).image_url)
      ?.image_url || '';
  const candidate = product.thumbnail
    || (product.images && product.images.length > 0 ? product.images[0] : '')
    || variantImage;
  const [failed, setFailed] = useState(false);
  if (!candidate || failed) {
    return (
      <div
        className="w-10 h-10 rounded bg-slate-900 border border-slate-800 flex flex-col items-center justify-center text-slate-600"
        data-testid="product-image-placeholder"
        title="Chưa có ảnh"
      >
        <ImageIcon className="w-5 h-5" />
        <span className="text-[8px] mt-0.5">Chưa có ảnh</span>
      </div>
    );
  }
  const src = productImageUrl(candidate);
  return (
    <button
      type="button"
      onClick={() => onZoom?.(src, product.name)}
      title="Xem ảnh lớn"
      aria-label={`Xem ảnh lớn ${product.name}`}
      className="shrink-0 rounded focus:outline-none focus:ring-2 focus:ring-cyan-500"
    >
      <img
        src={src}
        alt={product.name}
        loading="lazy"
        onError={() => setFailed(true)}
        className="w-10 h-10 rounded bg-slate-950 border border-slate-800 object-cover hover:border-cyan-500/60 transition-colors"
      />
    </button>
  );
};
