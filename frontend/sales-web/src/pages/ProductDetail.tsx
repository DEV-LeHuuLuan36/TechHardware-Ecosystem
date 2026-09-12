import React, { useEffect, useState } from 'react';
import { useParams, Link, useNavigate } from 'react-router-dom';
import { 
  ShoppingCart, 
  Scale, 
  ShieldCheck, 
  Truck, 
  RotateCcw, 
  Cpu, 
  Zap, 
  Star, 
  CheckCircle2, 
  AlertCircle,
  Wrench,
  Layers
} from 'lucide-react';
import { productsAPI } from '../services/api';
import { Product } from '../types';
import { useCart } from '../context/CartContext';
import { useCompare } from '../context/CompareContext';
import { ProductCard } from '../components/ProductCard';

export const ProductDetail: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { addToCart } = useCart();
  const { isInCompare, addToCompare, removeFromCompare } = useCompare();

  const [product, setProduct] = useState<Product | null>(null);
  const [related, setRelated] = useState<Product[]>([]);
  const [selectedImage, setSelectedImage] = useState<string>('');
  const [quantity, setQuantity] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchDetail = async () => {
      if (!id) return;
      setLoading(true);
      setError(null);
      try {
        const res = await productsAPI.getById(id);
        const prod = res.data;
        setProduct(prod);
        setSelectedImage(prod.images?.[0] || prod.thumbnail || '');

        // Fetch related products in same category
        if (prod.category_id) {
          const relRes = await productsAPI.getAll({ category_id: prod.category_id, page_size: 4 });
          setRelated(relRes.data.items?.filter((p: Product) => p.id !== prod.id) || []);
        }
      } catch (err: any) {
        console.error('Failed to load product detail', err);
        setError('Hardware component not found or server unreachable.');
      } finally {
        setLoading(false);
      }
    };
    fetchDetail();
    window.scrollTo(0, 0);
  }, [id]);

  if (loading) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-16 text-center">
        <div className="w-12 h-12 border-4 border-blue-500 border-t-transparent rounded-full animate-spin mx-auto mb-4" />
        <p className="text-slate-400 text-sm">Loading technical specifications...</p>
      </div>
    );
  }

  if (error || !product) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-16 text-center space-y-4">
        <AlertCircle className="w-12 h-12 text-rose-500 mx-auto" />
        <h2 className="text-xl font-bold text-white">Component Not Found</h2>
        <p className="text-slate-400 text-sm">{error || 'The requested product does not exist.'}</p>
        <Link to="/catalog" className="inline-block px-4 py-2 bg-blue-600 text-white text-xs font-semibold rounded-lg">
          Back to Catalog
        </Link>
      </div>
    );
  }

  const isComparing = isInCompare(product.id);

  const handleAddToCart = () => {
    addToCart(product, quantity);
  };

  const handleBuyNow = () => {
    addToCart(product, quantity);
    navigate('/checkout');
  };

  const handleToggleCompare = () => {
    if (isComparing) {
      removeFromCompare(product.id);
    } else {
      addToCompare(product);
    }
  };

  const discountPercent = product.original_price && product.original_price > product.price
    ? Math.round(((product.original_price - product.price) / product.original_price) * 100)
    : 0;

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-12">
      {/* Breadcrumb */}
      <nav className="flex items-center gap-2 text-xs text-slate-400">
        <Link to="/" className="hover:text-slate-200">Home</Link>
        <span>/</span>
        <Link to="/catalog" className="hover:text-slate-200">Catalog</Link>
        <span>/</span>
        <span className="text-slate-200 font-medium truncate max-w-xs">{product.name}</span>
      </nav>

      {/* Main product view */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-10">
        {/* Left: Gallery */}
        <div className="lg:col-span-6 space-y-4">
          <div className="aspect-square bg-slate-950 border border-slate-800 rounded-2xl p-6 flex items-center justify-center overflow-hidden relative shadow-lg">
            <img
              src={selectedImage || 'https://images.unsplash.com/photo-1591799264318-7e6ef8ddb7ea?w=800&auto=format&fit=crop&q=80'}
              alt={product.name}
              className="max-h-full max-w-full object-contain"
            />
            {discountPercent > 0 && (
              <span className="absolute top-4 left-4 bg-rose-600 text-white text-xs font-bold px-2.5 py-1 rounded shadow">
                Save {discountPercent}%
              </span>
            )}
          </div>

          {/* Thumbnail list */}
          {product.images && product.images.length > 1 && (
            <div className="flex gap-3 overflow-x-auto pb-2">
              {product.images.map((img, idx) => (
                <button
                  key={idx}
                  onClick={() => setSelectedImage(img)}
                  className={`w-20 h-20 rounded-xl bg-slate-950 border p-2 shrink-0 transition-all ${
                    selectedImage === img ? 'border-cyan-400 ring-2 ring-cyan-500/30' : 'border-slate-800 hover:border-slate-700'
                  }`}
                >
                  <img src={img} alt="" className="w-full h-full object-contain" />
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Right: Info & Pricing */}
        <div className="lg:col-span-6 space-y-6">
          <div>
            <div className="flex items-center gap-2 mb-2">
              <span className="bg-slate-800 text-slate-300 text-xs font-semibold uppercase px-2.5 py-0.5 rounded border border-slate-700">
                {product.brand}
              </span>
              <div className="flex items-center gap-1 text-amber-400 text-xs">
                <Star className="w-4 h-4 fill-amber-400" />
                <span className="font-bold text-slate-200">{product.rating.toFixed(1)}</span>
                <span className="text-slate-500">({product.review_count} verified reviews)</span>
              </div>
            </div>

            <h1 className="text-2xl sm:text-3xl font-bold text-white tracking-tight leading-snug">
              {product.name}
            </h1>
          </div>

          {/* Price Block */}
          <div className="p-4 rounded-xl bg-slate-900 border border-slate-800 flex items-center justify-between">
            <div>
              <div className="text-3xl font-extrabold text-cyan-400">
                ${product.price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
              </div>
              {product.original_price && product.original_price > product.price && (
                <div className="text-sm text-slate-500 line-through">
                  ${product.original_price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                </div>
              )}
            </div>

            <div className="text-right">
              <span className={`inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-1 rounded-full ${
                product.stock > 0 ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20' : 'bg-rose-500/10 text-rose-400 border border-rose-500/20'
              }`}>
                <CheckCircle2 className="w-3.5 h-3.5" />
                {product.stock > 0 ? `In Stock (${product.stock} units)` : 'Out of Stock'}
              </span>
              <p className="text-[11px] text-slate-400 mt-1">Ready for immediate dispatch</p>
            </div>
          </div>

          {/* Compatibility Highlights Box */}
          <div className="p-4 rounded-xl bg-blue-950/30 border border-blue-500/30 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-blue-400 uppercase tracking-wider flex items-center gap-1.5">
                <Wrench className="w-3.5 h-3.5" /> Compatibility & Architecture Tags
              </span>
              <Link to="/builder" className="text-xs text-cyan-400 hover:underline font-medium">
                Test in PC Builder →
              </Link>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
              {product.compatibility_tags?.socket && (
                <div className="p-2 rounded bg-slate-900 border border-slate-800">
                  <div className="text-[10px] text-slate-400">Socket</div>
                  <div className="font-bold text-slate-200">{product.compatibility_tags.socket}</div>
                </div>
              )}
              {product.compatibility_tags?.memory && (
                <div className="p-2 rounded bg-slate-900 border border-slate-800">
                  <div className="text-[10px] text-slate-400">Memory Support</div>
                  <div className="font-bold text-slate-200">{product.compatibility_tags.memory}</div>
                </div>
              )}
              {(product.compatibility_tags?.tdp_watts || product.compatibility_tags?.wattage) && (
                <div className="p-2 rounded bg-slate-900 border border-slate-800">
                  <div className="text-[10px] text-slate-400">Power / TDP</div>
                  <div className="font-bold text-purple-400">
                    {product.compatibility_tags.tdp_watts || product.compatibility_tags.wattage} Watts
                  </div>
                </div>
              )}
              {product.compatibility_tags?.interface && (
                <div className="p-2 rounded bg-slate-900 border border-slate-800">
                  <div className="text-[10px] text-slate-400">Interface</div>
                  <div className="font-bold text-slate-200">{product.compatibility_tags.interface}</div>
                </div>
              )}
              {product.compatibility_tags?.form_factor && (
                <div className="p-2 rounded bg-slate-900 border border-slate-800">
                  <div className="text-[10px] text-slate-400">Form Factor</div>
                  <div className="font-bold text-slate-200">{product.compatibility_tags.form_factor}</div>
                </div>
              )}
              <div className="p-2 rounded bg-slate-900 border border-slate-800">
                <div className="text-[10px] text-slate-400">Warranty</div>
                <div className="font-bold text-emerald-400">{product.warranty_months} Months</div>
              </div>
            </div>
          </div>

          {/* Quantity & CTA Buttons */}
          <div className="space-y-3 pt-2">
            <div className="flex items-center gap-4">
              <div className="flex items-center border border-slate-700 bg-slate-900 rounded-lg overflow-hidden">
                <button
                  type="button"
                  onClick={() => setQuantity(Math.max(1, quantity - 1))}
                  className="px-3 py-2 text-slate-300 hover:bg-slate-800 text-sm font-bold"
                >
                  -
                </button>
                <span className="px-4 py-2 text-slate-100 text-sm font-semibold">{quantity}</span>
                <button
                  type="button"
                  onClick={() => setQuantity(quantity + 1)}
                  className="px-3 py-2 text-slate-300 hover:bg-slate-800 text-sm font-bold"
                >
                  +
                </button>
              </div>

              <button
                onClick={handleAddToCart}
                disabled={product.stock <= 0}
                className="flex-1 flex items-center justify-center gap-2 py-3 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-500 text-white text-sm font-bold rounded-xl shadow-lg transition-all cursor-pointer"
              >
                <ShoppingCart className="w-4 h-4" /> Add to Cart
              </button>

              <button
                onClick={handleToggleCompare}
                className={`p-3 rounded-xl border transition-all ${
                  isComparing
                    ? 'bg-cyan-500 text-slate-950 border-cyan-400 font-bold'
                    : 'bg-slate-900 border-slate-700 text-slate-300 hover:bg-slate-800'
                }`}
                title={isComparing ? 'Remove from compare' : 'Add to compare'}
              >
                <Scale className="w-5 h-5" />
              </button>
            </div>

            <button
              onClick={handleBuyNow}
              disabled={product.stock <= 0}
              className="w-full py-3 bg-cyan-500 hover:bg-cyan-400 text-slate-950 text-sm font-bold rounded-xl shadow transition-all cursor-pointer"
            >
              Buy Now with Express Checkout
            </button>
          </div>

          {/* Hardware Assurances */}
          <div className="grid grid-cols-3 gap-3 pt-4 border-t border-slate-800 text-xs text-slate-400">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
              <span>{product.warranty_months}M Official Warranty</span>
            </div>
            <div className="flex items-center gap-2">
              <Truck className="w-4 h-4 text-cyan-400 shrink-0" />
              <span>Fast Track Shipping</span>
            </div>
            <div className="flex items-center gap-2">
              <RotateCcw className="w-4 h-4 text-blue-400 shrink-0" />
              <span>30-Day Guarantee</span>
            </div>
          </div>
        </div>
      </div>

      {/* Specifications Table */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 sm:p-8 space-y-6">
        <h2 className="text-xl font-bold text-white tracking-tight flex items-center gap-2">
          <Layers className="w-5 h-5 text-cyan-400" />
          Technical Specifications & Hardware Architecture
        </h2>

        {product.specifications && Object.keys(product.specifications).length > 0 ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {Object.entries(product.specifications).map(([key, val]) => (
              <div
                key={key}
                className="flex items-center justify-between p-3 rounded-lg bg-slate-950/60 border border-slate-800/80 text-xs"
              >
                <span className="font-semibold text-slate-400 capitalize">
                  {key.replace(/_/g, ' ')}
                </span>
                <span className="font-medium text-slate-200 text-right">
                  {typeof val === 'object' ? JSON.stringify(val) : String(val)}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs text-slate-400">Standard specifications apply.</p>
        )}

        {/* Product Description */}
        {product.description && (
          <div className="pt-6 border-t border-slate-800 space-y-2">
            <h3 className="text-sm font-bold text-slate-200 uppercase tracking-wider">Product Overview</h3>
            <p className="text-sm text-slate-300 leading-relaxed whitespace-pre-line">
              {product.description}
            </p>
          </div>
        )}
      </div>

      {/* Related Products */}
      {related.length > 0 && (
        <div className="space-y-6">
          <h2 className="text-xl font-bold text-white tracking-tight">Related Components</h2>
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
