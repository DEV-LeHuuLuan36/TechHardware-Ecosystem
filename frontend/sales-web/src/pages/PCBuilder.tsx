import React, { useState, useEffect } from 'react';
import { 
  Wrench, 
  Cpu, 
  Layers, 
  HardDrive, 
  Zap, 
  Box, 
  CheckCircle2, 
  AlertTriangle, 
  XCircle, 
  Plus, 
  Trash2, 
  ShoppingCart, 
  Bot,
  RotateCcw,
  Search,
  Sparkles
} from 'lucide-react';
import { productsAPI, compatibilityAPI } from '../services/api';
import { Product } from '../types';
import { useCart } from '../context/CartContext';

interface SlotConfig {
  key: string;
  name: string;
  categorySlug: string;
  icon: any;
}

const SLOTS: SlotConfig[] = [
  { key: 'cpu', name: 'Processor (CPU)', categorySlug: 'cpu', icon: Cpu },
  { key: 'motherboard', name: 'Motherboard', categorySlug: 'motherboard', icon: Layers },
  { key: 'ram', name: 'Memory (RAM)', categorySlug: 'ram', icon: Layers },
  { key: 'gpu', name: 'Graphics Card (GPU)', categorySlug: 'gpu', icon: Layers },
  { key: 'storage', name: 'Solid State Drive (SSD)', categorySlug: 'storage', icon: HardDrive },
  { key: 'psu', name: 'Power Supply Unit (PSU)', categorySlug: 'psu', icon: Zap },
  { key: 'case', name: 'Computer Case', categorySlug: 'case', icon: Box },
];

interface PCBuilderProps {
  onOpenAI: () => void;
}

export const PCBuilder: React.FC<PCBuilderProps> = ({ onOpenAI }) => {
  const { addToCart } = useCart();

  // Selected products mapped by slot key
  const [selectedParts, setSelectedParts] = useState<Record<string, Product>>({});
  const [pickerSlot, setPickerSlot] = useState<SlotConfig | null>(null);
  const [pickerProducts, setPickerProducts] = useState<Product[]>([]);
  const [pickerLoading, setPickerLoading] = useState(false);
  const [pickerSearch, setPickerSearch] = useState('');

  // Compatibility evaluation response from backend
  const [compatResult, setCompatResult] = useState<{
    is_compatible: boolean;
    issues: string[];
    warnings: string[];
    total_tdp_watts: number;
    recommended_psu_wattage: number;
  } | null>(null);
  const [checkingCompat, setCheckingCompat] = useState(false);

  // Trigger compatibility check whenever selected parts change
  useEffect(() => {
    const checkCompatibility = async () => {
      const productIds = Object.values(selectedParts).map((p) => p.id);
      if (productIds.length < 2) {
        setCompatResult(null);
        return;
      }

      setCheckingCompat(true);
      try {
        const res = await compatibilityAPI.check(productIds);
        setCompatResult(res.data);
      } catch (err) {
        console.error('Failed to evaluate compatibility', err);
      } finally {
        setCheckingCompat(false);
      }
    };

    checkCompatibility();
  }, [selectedParts]);

  // Open item picker modal for a slot
  const handleOpenPicker = async (slot: SlotConfig) => {
    setPickerSlot(slot);
    setPickerSearch('');
    setPickerLoading(true);
    try {
      const res = await productsAPI.getAll({ category_slug: slot.categorySlug, page_size: 50 });
      setPickerProducts(res.data.items || []);
    } catch (err) {
      console.error('Failed to load components for slot', err);
    } finally {
      setPickerLoading(false);
    }
  };

  const handleSelectProduct = (product: Product) => {
    if (!pickerSlot) return;
    setSelectedParts((prev) => ({
      ...prev,
      [pickerSlot.key]: product,
    }));
    setPickerSlot(null);
  };

  const handleRemovePart = (slotKey: string) => {
    setSelectedParts((prev) => {
      const copy = { ...prev };
      delete copy[slotKey];
      return copy;
    });
  };

  const handleClearAll = () => {
    setSelectedParts({});
    setCompatResult(null);
  };

  // Add all selected build items to cart
  const handleAddAllToCart = () => {
    const parts = Object.values(selectedParts);
    if (parts.length === 0) return;
    parts.forEach((p) => addToCart(p, 1));
    alert(`Successfully added ${parts.length} components to your shopping cart!`);
  };

  // Calculate totals
  const totalCost = Object.values(selectedParts).reduce((acc, p) => acc + p.price, 0);
  const partCount = Object.keys(selectedParts).length;

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-8">
      {/* Title & Actions */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-6 border-b border-slate-800">
        <div>
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold mb-2">
            <Wrench className="w-3.5 h-3.5" />
            <span>Interactive PC Architecture Configurator</span>
          </div>
          <h1 className="text-3xl font-extrabold text-white tracking-tight">
            PC Builder & Real-time Compatibility Engine
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Choose each component to automatically check socket compatibility, RAM standards, and power supply limits.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <button
            onClick={handleClearAll}
            disabled={partCount === 0}
            type="button"
            className="flex items-center gap-1.5 px-3.5 py-2 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-slate-300 text-xs font-semibold rounded-lg border border-slate-700 transition-colors"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Reset Configurator
          </button>
          <button
            onClick={onOpenAI}
            type="button"
            className="flex items-center gap-1.5 px-3.5 py-2 bg-gradient-to-r from-blue-600 to-cyan-600 hover:from-blue-500 hover:to-cyan-500 text-white text-xs font-bold rounded-lg shadow transition-all cursor-pointer"
          >
            <Bot className="w-4 h-4" /> Consult AI Advisor
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
        {/* Left Column: Component Slots (8 cols) */}
        <div className="lg:col-span-8 space-y-4">
          {SLOTS.map((slot) => {
            const Icon = slot.icon;
            const part = selectedParts[slot.key];

            return (
              <div
                key={slot.key}
                className={`p-4 rounded-xl border transition-all ${
                  part
                    ? 'bg-slate-900 border-slate-700'
                    : 'bg-slate-900/40 border-slate-800 hover:border-slate-700'
                }`}
              >
                <div className="flex items-center justify-between gap-4">
                  {/* Slot Icon & Title */}
                  <div className="flex items-center gap-3 min-w-[160px]">
                    <div className="w-9 h-9 rounded-lg bg-slate-800 border border-slate-700 flex items-center justify-center text-cyan-400 shrink-0">
                      <Icon className="w-4 h-4" />
                    </div>
                    <div>
                      <h4 className="text-xs font-bold text-slate-300 uppercase tracking-wider">
                        {slot.name}
                      </h4>
                      <span className="text-[11px] text-slate-500">
                        {part ? part.brand : 'Not selected'}
                      </span>
                    </div>
                  </div>

                  {/* Selected Part Details OR Choose Button */}
                  {part ? (
                    <div className="flex-1 flex items-center justify-between gap-4">
                      <div className="flex items-center gap-3">
                        <img
                          src={part.images?.[0] || part.thumbnail}
                          alt={part.name}
                          className="w-12 h-12 rounded object-contain bg-slate-950 p-1 border border-slate-800"
                        />
                        <div>
                          <div className="text-sm font-semibold text-white line-clamp-1">
                            {part.name}
                          </div>
                          <div className="flex items-center gap-2 text-xs text-slate-400">
                            {part.compatibility_tags?.socket && (
                              <span className="text-blue-400 font-bold text-[10px]">
                                {part.compatibility_tags.socket}
                              </span>
                            )}
                            {part.compatibility_tags?.memory && (
                              <span className="text-cyan-400 font-bold text-[10px]">
                                {part.compatibility_tags.memory}
                              </span>
                            )}
                            {part.compatibility_tags?.tdp_watts && (
                              <span className="text-purple-400 font-bold text-[10px]">
                                {part.compatibility_tags.tdp_watts}W
                              </span>
                            )}
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center gap-4">
                        <span className="text-sm font-bold text-cyan-400">
                          ${part.price.toFixed(2)}
                        </span>
                        <button
                          onClick={() => handleRemovePart(slot.key)}
                          type="button"
                          className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-slate-800 transition-colors"
                          title="Remove item"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    </div>
                  ) : (
                    <button
                      onClick={() => handleOpenPicker(slot)}
                      type="button"
                      className="flex items-center gap-1.5 px-4 py-2 bg-blue-600/20 hover:bg-blue-600/30 text-blue-400 border border-blue-500/30 hover:border-blue-500/50 rounded-lg text-xs font-semibold transition-all cursor-pointer"
                    >
                      <Plus className="w-3.5 h-3.5" /> Choose {slot.name.split(' ')[0]}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>

        {/* Right Column: Live Compatibility & Summary Panel (4 cols) */}
        <div className="lg:col-span-4 space-y-6 sticky top-24">
          {/* Compatibility Status Box */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
            <div className="flex items-center justify-between pb-3 border-b border-slate-800">
              <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-cyan-400" />
                Compatibility Analysis
              </h3>
              {checkingCompat && (
                <span className="text-xs text-blue-400 animate-pulse">Evaluating...</span>
              )}
            </div>

            {partCount < 2 ? (
              <div className="p-4 rounded-xl bg-slate-950 border border-slate-800/80 text-center space-y-2">
                <Wrench className="w-8 h-8 text-slate-600 mx-auto" />
                <p className="text-xs text-slate-400">
                  Select at least 2 components (e.g. CPU & Motherboard) to run live automated verification.
                </p>
              </div>
            ) : compatResult ? (
              <div className="space-y-4">
                {/* Result Alert Header */}
                <div
                  className={`p-3.5 rounded-xl border flex items-start gap-3 ${
                    compatResult.is_compatible
                      ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
                      : 'bg-rose-500/10 border-rose-500/30 text-rose-300'
                  }`}
                >
                  {compatResult.is_compatible ? (
                    <CheckCircle2 className="w-5 h-5 text-emerald-400 shrink-0 mt-0.5" />
                  ) : (
                    <XCircle className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />
                  )}
                  <div>
                    <div className="text-xs font-bold uppercase tracking-wider">
                      {compatResult.is_compatible
                        ? 'Components Compatible'
                        : 'Compatibility Conflict Detected'}
                    </div>
                    <p className="text-xs mt-0.5 opacity-90">
                      {compatResult.is_compatible
                        ? 'All selected sockets and memory standards match verified standards.'
                        : 'Action required: See conflicts below.'}
                    </p>
                  </div>
                </div>

                {/* Conflict Issues List */}
                {compatResult.issues.length > 0 && (
                  <div className="p-3 bg-rose-950/40 border border-rose-800/50 rounded-lg space-y-1.5 text-xs text-rose-200">
                    <div className="font-bold flex items-center gap-1 text-rose-400">
                      <XCircle className="w-3.5 h-3.5" /> Critical Conflicts:
                    </div>
                    <ul className="list-disc list-inside space-y-1 text-[11px]">
                      {compatResult.issues.map((iss, i) => (
                        <li key={i}>{iss}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Warnings List */}
                {compatResult.warnings.length > 0 && (
                  <div className="p-3 bg-amber-950/40 border border-amber-800/50 rounded-lg space-y-1.5 text-xs text-amber-200">
                    <div className="font-bold flex items-center gap-1 text-amber-400">
                      <AlertTriangle className="w-3.5 h-3.5" /> Advisory Warnings:
                    </div>
                    <ul className="list-disc list-inside space-y-1 text-[11px]">
                      {compatResult.warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Power & TDP Metrics */}
                <div className="p-3 bg-slate-950 border border-slate-800 rounded-xl space-y-2 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="text-slate-400">Total System TDP:</span>
                    <span className="font-bold text-white">{compatResult.total_tdp_watts} Watts</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-slate-400">Recommended PSU:</span>
                    <span className="font-bold text-cyan-400">{compatResult.recommended_psu_wattage}W+</span>
                  </div>
                  {selectedParts.psu && (
                    <div className="flex items-center justify-between pt-1 border-t border-slate-800">
                      <span className="text-slate-400">Selected PSU:</span>
                      <span className="font-bold text-purple-400">
                        {selectedParts.psu.compatibility_tags?.wattage || 0}W
                      </span>
                    </div>
                  )}
                </div>
              </div>
            ) : null}
          </div>

          {/* Pricing & Add to Cart Summary */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
            <h3 className="text-sm font-bold text-slate-100 uppercase tracking-wider">
              Build Summary
            </h3>

            <div className="space-y-2 text-xs">
              <div className="flex items-center justify-between text-slate-400">
                <span>Selected Components:</span>
                <span className="text-slate-200 font-semibold">{partCount} / {SLOTS.length}</span>
              </div>
              <div className="flex items-center justify-between text-slate-400">
                <span>Delivery:</span>
                <span className="text-emerald-400 font-semibold">Free Express Shipping</span>
              </div>
              <div className="flex items-center justify-between pt-2 border-t border-slate-800 text-base font-bold">
                <span className="text-white">Total Estimate:</span>
                <span className="text-cyan-400">${totalCost.toFixed(2)}</span>
              </div>
            </div>

            <button
              onClick={handleAddAllToCart}
              disabled={partCount === 0}
              type="button"
              className="w-full py-3 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-600 text-white text-xs font-bold rounded-xl shadow-lg transition-all cursor-pointer flex items-center justify-center gap-2"
            >
              <ShoppingCart className="w-4 h-4" /> Add Complete Build to Cart
            </button>
          </div>
        </div>
      </div>

      {/* Component Picker Modal */}
      {pickerSlot && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm animate-fadeIn">
          <div className="relative w-full max-w-2xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl flex flex-col max-h-[85vh] overflow-hidden">
            {/* Modal Header */}
            <div className="px-6 py-4 bg-slate-950 border-b border-slate-800 flex items-center justify-between">
              <div>
                <h3 className="text-base font-bold text-white">
                  Select {pickerSlot.name}
                </h3>
                <p className="text-xs text-slate-400">
                  Pick a component to integrate into your PC build
                </p>
              </div>
              <button
                onClick={() => setPickerSlot(null)}
                className="text-slate-400 hover:text-white p-1"
              >
                ✕
              </button>
            </div>

            {/* Search filter in modal */}
            <div className="p-4 bg-slate-950/60 border-b border-slate-800">
              <div className="relative">
                <input
                  type="text"
                  placeholder={`Search ${pickerSlot.name}...`}
                  value={pickerSearch}
                  onChange={(e) => setPickerSearch(e.target.value)}
                  className="w-full pl-9 pr-4 py-2 bg-slate-800 border border-slate-700 rounded-lg text-xs text-white placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-cyan-500"
                />
                <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" />
              </div>
            </div>

            {/* Product list */}
            <div className="p-6 overflow-y-auto flex-1 space-y-3">
              {pickerLoading ? (
                <div className="text-center py-8 text-xs text-slate-400">
                  Loading hardware catalog...
                </div>
              ) : pickerProducts.length === 0 ? (
                <div className="text-center py-8 text-xs text-slate-400">
                  No components found for this slot.
                </div>
              ) : (
                pickerProducts
                  .filter((p) =>
                    p.name.toLowerCase().includes(pickerSearch.toLowerCase()) ||
                    p.brand.toLowerCase().includes(pickerSearch.toLowerCase())
                  )
                  .map((product) => (
                    <div
                      key={product.id}
                      onClick={() => handleSelectProduct(product)}
                      className="p-3 bg-slate-950/80 hover:bg-slate-800 border border-slate-800 hover:border-cyan-500/50 rounded-xl flex items-center justify-between gap-4 cursor-pointer transition-all"
                    >
                      <div className="flex items-center gap-3">
                        <img
                          src={product.images?.[0] || product.thumbnail}
                          alt={product.name}
                          className="w-12 h-12 rounded object-contain bg-slate-900 p-1 border border-slate-800"
                        />
                        <div>
                          <span className="text-[10px] text-slate-400 uppercase font-semibold">
                            {product.brand}
                          </span>
                          <h4 className="text-xs font-bold text-white line-clamp-1">
                            {product.name}
                          </h4>
                          <div className="flex items-center gap-2 mt-0.5">
                            {product.compatibility_tags?.socket && (
                              <span className="text-[10px] text-blue-400 font-semibold bg-blue-500/10 px-1 rounded">
                                Socket {product.compatibility_tags.socket}
                              </span>
                            )}
                            {product.compatibility_tags?.memory && (
                              <span className="text-[10px] text-cyan-400 font-semibold bg-cyan-500/10 px-1 rounded">
                                {product.compatibility_tags.memory}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>

                      <div className="text-right shrink-0">
                        <div className="text-sm font-bold text-cyan-400">
                          ${product.price.toFixed(2)}
                        </div>
                        <button
                          type="button"
                          className="text-[11px] text-blue-400 hover:underline font-semibold"
                        >
                          Select →
                        </button>
                      </div>
                    </div>
                  ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
