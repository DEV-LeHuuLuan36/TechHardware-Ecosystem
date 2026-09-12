import React from 'react';
import { Link } from 'react-router-dom';
import { Scale, ShoppingCart, Trash2, RotateCcw, Check, X, ArrowLeft } from 'lucide-react';
import { useCompare } from '../context/CompareContext';
import { useCart } from '../context/CartContext';

export const Compare: React.FC = () => {
  const { compareList, removeFromCompare, clearCompare } = useCompare();
  const { addToCart } = useCart();

  if (compareList.length === 0) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-16 text-center space-y-4">
        <div className="w-16 h-16 rounded-2xl bg-slate-900 border border-slate-800 flex items-center justify-center mx-auto text-cyan-400">
          <Scale className="w-8 h-8" />
        </div>
        <h2 className="text-2xl font-bold text-white">Your Comparison Matrix is Empty</h2>
        <p className="text-sm text-slate-400 max-w-md mx-auto">
          Add up to 4 components from the catalog to compare technical specifications, sockets, wattage, and prices side-by-side.
        </p>
        <Link
          to="/catalog"
          className="inline-flex items-center gap-2 px-5 py-2.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-lg shadow transition-all"
        >
          <ArrowLeft className="w-4 h-4" /> Browse Hardware Components
        </Link>
      </div>
    );
  }

  // Extract all unique spec keys across all comparing products
  const allSpecKeys = Array.from(
    new Set(
      compareList.flatMap((p) =>
        p.specifications ? Object.keys(p.specifications) : []
      )
    )
  );

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-6 border-b border-slate-800">
        <div>
          <div className="flex items-center gap-2">
            <Scale className="w-5 h-5 text-cyan-400" />
            <h1 className="text-2xl font-extrabold text-white">Hardware Comparison Matrix</h1>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Evaluating {compareList.length} of 4 components side-by-side
          </p>
        </div>

        <div className="flex items-center gap-3">
          <button
            onClick={clearCompare}
            className="flex items-center gap-1.5 px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-semibold rounded-lg border border-slate-700 transition-colors"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Clear All
          </button>
          <Link
            to="/catalog"
            className="px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold rounded-lg shadow transition-colors"
          >
            Add More +
          </Link>
        </div>
      </div>

      {/* Comparison Table */}
      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900 shadow-xl">
        <table className="w-full text-left text-xs border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-950">
              <th className="p-4 font-bold text-slate-400 uppercase tracking-wider w-48 sticky left-0 bg-slate-950 z-10">
                Specification
              </th>
              {compareList.map((product) => (
                <th key={product.id} className="p-4 w-64 min-w-[220px] align-top">
                  <div className="space-y-3">
                    <div className="relative aspect-square bg-slate-900 border border-slate-800 rounded-lg p-3 flex items-center justify-center">
                      <img
                        src={product.images?.[0] || product.thumbnail}
                        alt={product.name}
                        className="max-h-full max-w-full object-contain"
                      />
                      <button
                        onClick={() => removeFromCompare(product.id)}
                        className="absolute top-2 right-2 p-1 rounded bg-slate-800/80 text-slate-400 hover:text-rose-400"
                        title="Remove from compare"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>

                    <div>
                      <span className="text-[10px] text-slate-400 uppercase font-semibold">
                        {product.brand}
                      </span>
                      <Link to={`/product/${product.id}`}>
                        <h4 className="font-bold text-white text-xs line-clamp-2 hover:text-cyan-400">
                          {product.name}
                        </h4>
                      </Link>
                    </div>

                    <div className="text-base font-extrabold text-cyan-400">
                      ${product.price.toFixed(2)}
                    </div>

                    <button
                      onClick={() => addToCart(product, 1)}
                      className="w-full py-2 bg-blue-600 hover:bg-blue-500 text-white font-bold rounded-lg text-xs shadow flex items-center justify-center gap-1.5"
                    >
                      <ShoppingCart className="w-3.5 h-3.5" /> Add to Cart
                    </button>
                  </div>
                </th>
              ))}
            </tr>
          </thead>

          <tbody className="divide-y divide-slate-800 text-slate-300">
            {/* Row: Brand */}
            <tr className="hover:bg-slate-800/40">
              <td className="p-3.5 font-semibold text-slate-400 sticky left-0 bg-slate-900">Brand</td>
              {compareList.map((p) => (
                <td key={p.id} className="p-3.5 font-bold text-white">{p.brand}</td>
              ))}
            </tr>

            {/* Row: Warranty */}
            <tr className="hover:bg-slate-800/40">
              <td className="p-3.5 font-semibold text-slate-400 sticky left-0 bg-slate-900">Warranty</td>
              {compareList.map((p) => (
                <td key={p.id} className="p-3.5 font-semibold text-emerald-400">{p.warranty_months} Months</td>
              ))}
            </tr>

            {/* Row: Socket */}
            <tr className="hover:bg-slate-800/40">
              <td className="p-3.5 font-semibold text-slate-400 sticky left-0 bg-slate-900">Socket Standard</td>
              {compareList.map((p) => (
                <td key={p.id} className="p-3.5">
                  {p.compatibility_tags?.socket ? (
                    <span className="font-bold text-blue-400 bg-blue-500/10 px-2 py-0.5 rounded border border-blue-500/20">
                      {p.compatibility_tags.socket}
                    </span>
                  ) : '-'}
                </td>
              ))}
            </tr>

            {/* Row: Memory */}
            <tr className="hover:bg-slate-800/40">
              <td className="p-3.5 font-semibold text-slate-400 sticky left-0 bg-slate-900">Memory Type</td>
              {compareList.map((p) => (
                <td key={p.id} className="p-3.5">
                  {p.compatibility_tags?.memory ? (
                    <span className="font-bold text-cyan-400 bg-cyan-500/10 px-2 py-0.5 rounded border border-cyan-500/20">
                      {p.compatibility_tags.memory}
                    </span>
                  ) : '-'}
                </td>
              ))}
            </tr>

            {/* Row: TDP / Wattage */}
            <tr className="hover:bg-slate-800/40">
              <td className="p-3.5 font-semibold text-slate-400 sticky left-0 bg-slate-900">Power / TDP</td>
              {compareList.map((p) => (
                <td key={p.id} className="p-3.5 font-bold text-purple-400">
                  {p.compatibility_tags?.tdp_watts || p.compatibility_tags?.wattage
                    ? `${p.compatibility_tags.tdp_watts || p.compatibility_tags.wattage}W`
                    : '-'}
                </td>
              ))}
            </tr>

            {/* Row: Stock */}
            <tr className="hover:bg-slate-800/40">
              <td className="p-3.5 font-semibold text-slate-400 sticky left-0 bg-slate-900">Availability</td>
              {compareList.map((p) => (
                <td key={p.id} className="p-3.5">
                  {p.stock > 0 ? (
                    <span className="text-emerald-400 font-semibold">In Stock ({p.stock})</span>
                  ) : (
                    <span className="text-rose-400 font-semibold">Out of stock</span>
                  )}
                </td>
              ))}
            </tr>

            {/* Dynamic specs rows */}
            {allSpecKeys.map((key) => (
              <tr key={key} className="hover:bg-slate-800/40">
                <td className="p-3.5 font-semibold text-slate-400 capitalize sticky left-0 bg-slate-900">
                  {key.replace(/_/g, ' ')}
                </td>
                {compareList.map((p) => {
                  const val = p.specifications?.[key];
                  return (
                    <td key={p.id} className="p-3.5 text-slate-200">
                      {val !== undefined ? String(val) : '-'}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
