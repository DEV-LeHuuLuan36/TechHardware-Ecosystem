import React from 'react';
import { Link } from 'react-router-dom';
import { ShoppingCart, Scale, Check, Star, Zap } from 'lucide-react';
import { Product } from '../types';
import { useCart } from '../context/CartContext';
import { useCompare } from '../context/CompareContext';

interface ProductCardProps {
  product: Product;
}

export const ProductCard: React.FC<ProductCardProps> = ({ product }) => {
  const { addToCart } = useCart();
  const { isInCompare, addToCompare, removeFromCompare } = useCompare();

  const isComparing = isInCompare(product.id);

  const handleToggleCompare = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (isComparing) {
      removeFromCompare(product.id);
    } else {
      addToCompare(product);
    }
  };

  const handleAddToCart = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    addToCart(product, 1);
  };

  const discountPercent = product.original_price && product.original_price > product.price
    ? Math.round(((product.original_price - product.price) / product.original_price) * 100)
    : 0;

  // Extract key specs for high-tech badge pills
  const socket = product.compatibility_tags?.socket;
  const memory = product.compatibility_tags?.memory;
  const wattage = product.compatibility_tags?.wattage || product.compatibility_tags?.tdp_watts;

  return (
    <div className="group bg-slate-900 border border-slate-800 rounded-xl overflow-hidden hover:border-blue-500/50 hover:shadow-xl hover:shadow-blue-500/10 transition-all flex flex-col justify-between">
      {/* Top Image & Badges */}
      <div className="relative aspect-video sm:aspect-square bg-slate-950 overflow-hidden flex items-center justify-center p-4">
        <Link to={`/product/${product.id}`} className="w-full h-full flex items-center justify-center">
          <img
            src={product.images?.[0] || product.thumbnail || 'https://images.unsplash.com/photo-1591799264318-7e6ef8ddb7ea?w=600&auto=format&fit=crop&q=80'}
            alt={product.name}
            className="max-h-full max-w-full object-contain group-hover:scale-105 transition-transform duration-300"
            loading="lazy"
          />
        </Link>

        {/* Brand Badge */}
        <span className="absolute top-2.5 left-2.5 bg-slate-900/90 backdrop-blur-md text-slate-300 text-[10px] font-semibold uppercase px-2 py-0.5 rounded border border-slate-700">
          {product.brand}
        </span>

        {/* Discount Badge */}
        {discountPercent > 0 && (
          <span className="absolute top-2.5 right-2.5 bg-gradient-to-r from-rose-600 to-red-500 text-white text-[10px] font-bold px-2 py-0.5 rounded shadow">
            -{discountPercent}%
          </span>
        )}

        {/* Quick Compare Button */}
        <button
          onClick={handleToggleCompare}
          type="button"
          title={isComparing ? 'Remove from compare' : 'Add to compare'}
          className={`absolute bottom-2.5 right-2.5 p-1.5 rounded-lg backdrop-blur-md border transition-all ${
            isComparing
              ? 'bg-cyan-500 text-slate-950 border-cyan-400 font-bold'
              : 'bg-slate-900/80 text-slate-300 border-slate-700 hover:bg-slate-800 hover:text-white'
          }`}
        >
          <Scale className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* Content Section */}
      <div className="p-4 flex-1 flex flex-col justify-between space-y-3">
        <div>
          {/* Spec tags bar */}
          <div className="flex flex-wrap gap-1.5 mb-2">
            {socket && (
              <span className="text-[10px] font-medium bg-blue-500/10 text-blue-400 border border-blue-500/20 px-1.5 py-0.5 rounded">
                {socket}
              </span>
            )}
            {memory && (
              <span className="text-[10px] font-medium bg-cyan-500/10 text-cyan-400 border border-cyan-500/20 px-1.5 py-0.5 rounded">
                {memory}
              </span>
            )}
            {wattage && (
              <span className="text-[10px] font-medium bg-purple-500/10 text-purple-400 border border-purple-500/20 px-1.5 py-0.5 rounded flex items-center gap-0.5">
                <Zap className="w-2.5 h-2.5" /> {wattage}W
              </span>
            )}
            <span className="text-[10px] text-slate-400 font-medium bg-slate-800/80 px-1.5 py-0.5 rounded">
              {product.warranty_months}M Warranty
            </span>
          </div>

          {/* Title */}
          <Link to={`/product/${product.id}`}>
            <h3 className="text-sm font-semibold text-slate-100 hover:text-cyan-400 line-clamp-2 transition-colors leading-snug">
              {product.name}
            </h3>
          </Link>
        </div>

        {/* Ratings & Stock */}
        <div className="flex items-center justify-between text-xs pt-1 border-t border-slate-800/60">
          <div className="flex items-center gap-1 text-amber-400">
            <Star className="w-3.5 h-3.5 fill-amber-400 text-amber-400" />
            <span className="font-semibold text-slate-200">{product.rating.toFixed(1)}</span>
            <span className="text-slate-500 text-[10px]">({product.review_count})</span>
          </div>

          <span className={`text-[10px] font-semibold px-2 py-0.5 rounded-full ${
            product.stock > 0
              ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20'
              : 'bg-rose-500/10 text-rose-400 border border-rose-500/20'
          }`}>
            {product.stock > 0 ? `In Stock (${product.stock})` : 'Out of Stock'}
          </span>
        </div>

        {/* Pricing & CTA */}
        <div className="pt-2 flex items-center justify-between gap-2">
          <div>
            <div className="text-lg font-bold text-cyan-400 tracking-tight">
              ${product.price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </div>
            {product.original_price && product.original_price > product.price && (
              <div className="text-xs text-slate-500 line-through -mt-1">
                ${product.original_price.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
              </div>
            )}
          </div>

          <button
            onClick={handleAddToCart}
            disabled={product.stock <= 0}
            type="button"
            className="flex items-center gap-1.5 px-3 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-500 text-white rounded-lg text-xs font-semibold shadow transition-all cursor-pointer"
          >
            <ShoppingCart className="w-3.5 h-3.5" />
            <span>Add</span>
          </button>
        </div>
      </div>
    </div>
  );
};
