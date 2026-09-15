import React, { useEffect, useMemo, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import {
  ShieldCheck,
  AlertCircle,
  Package,
  Star,
  CheckCircle2,
  Wrench,
  Layers,
} from 'lucide-react';
import { productsAPI } from '../services/api';
import { Product, Variant } from '../types';
import { ProductCard } from '../components/ProductCard';

export const ProductDetail: React.FC = () => {
  const { id } = useParams<{ id: string }>();

  const [product, setProduct] = useState<Product | null>(null);
  const [related, setRelated] = useState<Product[]>([]);
  const [selectedVariant, setSelectedVariant] = useState<Variant | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchDetail = async () => {
      if (!id) return;
      setLoading(true);
      setError(null);
      try {
        const res = await productsAPI.getById(id);
        const prod: Product = res.data;
        setProduct(prod);
        if (prod.variants && prod.variants.length > 0) setSelectedVariant(prod.variants[0]);

        if (prod.category_id) {
          const relRes = await productsAPI.getAll({ category_id: prod.category_id, page_size: 4 });
          setRelated((relRes.data.items || []).filter((p: Product) => p.id !== prod.id));
        }
      } catch (err: any) {
        console.error('Failed to load product detail', err);
        setError('Không tìm thấy sản phẩm hoặc máy chủ không phản hồi.');
      } finally {
        setLoading(false);
      }
    };
    fetchDetail();
    window.scrollTo(0, 0);
  }, [id]);

  const cheapestVariant = useMemo(() => {
    if (!product?.variants?.length) return null;
    return product.variants.reduce((min, v) => (v.price < min.price ? v : min), product.variants[0]);
  }, [product]);

  if (loading) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-16 text-center">
        <div className="w-12 h-12 border-4 border-blue-500 border-t-transparent rounded-full animate-spin mx-auto mb-4" />
        <p className="text-slate-400 text-sm">Đang tải thông tin sản phẩm...</p>
      </div>
    );
  }

  if (error || !product) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-16 text-center space-y-4">
        <AlertCircle className="w-12 h-12 text-rose-500 mx-auto" />
        <h2 className="text-xl font-bold text-white">Không tìm thấy sản phẩm</h2>
        <p className="text-slate-400 text-sm">{error || 'Sản phẩm không tồn tại.'}</p>
        <Link to="/catalog" className="inline-block px-4 py-2 bg-blue-600 text-white text-xs font-semibold rounded-lg">
          Quay lại catalogue
        </Link>
      </div>
    );
  }

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-12">
      <nav className="flex items-center gap-2 text-xs text-slate-400">
        <Link to="/" className="hover:text-slate-200">Trang chủ</Link>
        <span>/</span>
        <Link to="/catalog" className="hover:text-slate-200">Catalogue</Link>
        <span>/</span>
        <span className="text-slate-200 font-medium truncate max-w-xs">{product.name}</span>
      </nav>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-10">
        <div className="lg:col-span-6 space-y-4">
          <div className="aspect-square bg-slate-950 border border-slate-800 rounded-2xl p-12 flex items-center justify-center relative shadow-lg">
            <Package className="w-32 h-32 text-slate-700" />
            {product.status === 'Discontinued' && (
              <span className="absolute top-4 left-4 bg-rose-600 text-white text-xs font-bold px-2.5 py-1 rounded shadow">
                Discontinued
              </span>
            )}
          </div>
        </div>

        <div className="lg:col-span-6 space-y-6">
          <div>
            <div className="flex items-center gap-2 mb-2">
              <span className="bg-slate-800 text-slate-300 text-xs font-semibold uppercase px-2.5 py-0.5 rounded border border-slate-700">
                {product.brand}
              </span>
              <div className="flex items-center gap-1 text-amber-400 text-xs">
                <Star className="w-4 h-4 fill-amber-400" />
                <span className="font-bold text-slate-200">{product.rating.toFixed(1)}</span>
              </div>
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold text-white tracking-tight leading-snug">
              {product.name}
            </h1>
            <p className="text-xs text-slate-400 mt-1">Model: {product.model_family} · SKU: {product.sku}</p>
          </div>

          <div className="p-4 rounded-xl bg-slate-900 border border-slate-800">
            <div className="text-3xl font-extrabold text-cyan-400">
              {(selectedVariant?.price ?? cheapestVariant?.price ?? 0).toLocaleString('vi-VN')}đ
            </div>
            {selectedVariant && (
              <p className="text-xs text-slate-400 mt-1">
                Variant: {selectedVariant.variant_sku}
                {selectedVariant.storage ? ` · ${selectedVariant.storage}` : ''}
                {selectedVariant.color ? ` · ${selectedVariant.color}` : ''}
                {selectedVariant.region ? ` · ${selectedVariant.region}` : ''}
              </p>
            )}
            <div className="text-right mt-2">
              <span className={`inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-1 rounded-full ${
                (selectedVariant?.stock_qty ?? 0) > 0
                  ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20'
                  : 'bg-rose-500/10 text-rose-400 border border-rose-500/20'
              }`}>
                <CheckCircle2 className="w-3.5 h-3.5" />
                {selectedVariant?.stock_qty ?? 0 > 0 ? `Còn ${selectedVariant?.stock_qty} máy` : 'Hết hàng'}
              </span>
            </div>
          </div>

          {/* Variant picker */}
          {product.variants && product.variants.length > 1 && (
            <div className="space-y-2">
              <label className="text-xs font-bold text-slate-300 uppercase tracking-wider">Biến thể</label>
              <div className="grid grid-cols-2 gap-2">
                {product.variants.map((v) => (
                  <button
                    key={v.variant_sku}
                    type="button"
                    onClick={() => setSelectedVariant(v)}
                    className={`p-2 rounded-lg border text-left text-xs transition-all ${
                      selectedVariant?.variant_sku === v.variant_sku
                        ? 'bg-cyan-500/20 text-cyan-300 border-cyan-500/40 font-semibold'
                        : 'bg-slate-950 text-slate-400 border-slate-800 hover:text-slate-200'
                    }`}
                  >
                    <div className="font-mono">{v.variant_sku}</div>
                    <div className="text-[10px] text-slate-500">
                      {[v.storage, v.color, v.region].filter(Boolean).join(' · ')}
                    </div>
                    <div className="font-bold text-cyan-400 mt-1">{v.price.toLocaleString('vi-VN')}đ</div>
                  </button>
                ))}
              </div>
            </div>
          )}

          {product.warranty && (
            <div className="p-4 rounded-xl bg-emerald-950/20 border border-emerald-500/30">
              <div className="flex items-center gap-2 mb-2">
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
                <span className="text-xs font-bold text-emerald-300 uppercase tracking-wider">
                  Bảo hành {product.warranty.months} tháng {product.warranty.type === 'ChinhHang' ? 'chính hãng' : 'nhập khẩu'}
                </span>
              </div>
            </div>
          )}

          {product.accessory_fits && product.accessory_fits.length > 0 && (
            <div className="p-4 rounded-xl bg-blue-950/30 border border-blue-500/30">
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs font-bold text-blue-400 uppercase tracking-wider flex items-center gap-1.5">
                  <Wrench className="w-3.5 h-3.5" /> Tương thích phụ kiện
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {product.accessory_fits.map((family) => (
                  <span key={family} className="text-[10px] font-medium bg-blue-500/10 text-blue-300 border border-blue-500/20 px-2 py-0.5 rounded">
                    {family}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      {product.specs && product.specs.length > 0 && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 sm:p-8 space-y-6">
          <h2 className="text-xl font-bold text-white tracking-tight flex items-center gap-2">
            <Layers className="w-5 h-5 text-cyan-400" />
            Thông số kỹ thuật
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {product.specs.map((spec) => (
              <div key={spec.key} className="flex items-center justify-between p-3 rounded-lg bg-slate-950/60 border border-slate-800/80 text-xs">
                <span className="font-semibold text-slate-400">{spec.key}</span>
                <span className="font-medium text-slate-200 text-right">
                  {spec.value}{spec.unit ? ` ${spec.unit}` : ''}
                </span>
              </div>
            ))}
          </div>

          {product.description && (
            <div className="pt-6 border-t border-slate-800 space-y-2">
              <h3 className="text-sm font-bold text-slate-200 uppercase tracking-wider">Mô tả</h3>
              <p className="text-sm text-slate-300 leading-relaxed whitespace-pre-line">
                {product.description}
              </p>
            </div>
          )}
        </div>
      )}

      {related.length > 0 && (
        <div className="space-y-6">
          <h2 className="text-xl font-bold text-white tracking-tight">Sản phẩm cùng danh mục</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6">
            {related.map((p) => (
              <ProductCard key={p.id} product={p} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
