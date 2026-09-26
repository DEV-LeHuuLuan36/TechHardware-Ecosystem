import React, { useEffect, useState } from 'react';
import { 
  Plus, 
  Search, 
  Edit2, 
  Trash2, 
  X, 
  Cpu, 
  Check, 
  AlertCircle,
  Wrench,
  Layers
} from 'lucide-react';
import { productsAPI, categoriesAPI, getErrorMessage } from '../services/api';

export const Products: React.FC = () => {
  const [products, setProducts] = useState<any[]>([]);
  const [categories, setCategories] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('');

  // Modal states
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);

  // Form states
  const [formData, setFormData] = useState({
    name: '',
    slug: '',
    brand: '',
    category_id: '',
    price: 0,
    original_price: 0,
    stock: 10,
    warranty_months: 36,
    images: '',
    socket: '',
    memory: '',
    tdp_watts: 65,
    interface: '',
    form_factor: '',
    description: '',
    specifications_raw: '{\n  "cores": "8",\n  "threads": "16"\n}',
  });

  const loadData = async () => {
    setLoading(true);
    try {
      const [prodRes, catRes] = await Promise.all([
        productsAPI.list({ page_size: 100 }),
        categoriesAPI.list(),
      ]);
      setProducts(prodRes.data.items || []);
      setCategories(catRes.data || []);
    } catch (err) {
      console.error('Failed to load products', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleOpenAdd = () => {
    setEditingId(null);
    setFormData({
      name: '',
      slug: '',
      brand: 'ASUS',
      category_id: categories[0]?.id || '',
      price: 199.99,
      original_price: 249.99,
      stock: 15,
      warranty_months: 36,
      images: 'https://images.unsplash.com/photo-1591799264318-7e6ef8ddb7ea?w=600&auto=format&fit=crop&q=80',
      socket: 'AM5',
      memory: 'DDR5',
      tdp_watts: 120,
      interface: 'PCIe 5.0',
      form_factor: 'ATX',
      description: 'High performance enthusiast computer hardware with official warranty.',
      specifications_raw: '{\n  "architecture": "Zen 4",\n  "lithography": "5nm"\n}',
    });
    setModalError(null);
    setIsModalOpen(true);
  };

  const handleOpenEdit = (p: any) => {
    setEditingId(p.id);
    setFormData({
      name: p.name,
      slug: p.slug,
      brand: p.brand,
      category_id: p.category_id,
      price: p.price,
      original_price: p.original_price || 0,
      stock: p.stock,
      warranty_months: p.warranty_months,
      images: p.images?.join('\n') || '',
      socket: p.compatibility_tags?.socket || '',
      memory: p.compatibility_tags?.memory || '',
      tdp_watts: p.compatibility_tags?.tdp_watts || p.compatibility_tags?.wattage || 0,
      interface: p.compatibility_tags?.interface || '',
      form_factor: p.compatibility_tags?.form_factor || '',
      description: p.description || '',
      specifications_raw: JSON.stringify(p.specifications || {}, null, 2),
    });
    setModalError(null);
    setIsModalOpen(true);
  };

  const handleDelete = async (id: string) => {
    if (!window.confirm('Are you sure you want to delete this hardware component?')) return;
    try {
      await productsAPI.delete(id);
      loadData();
    } catch (err) {
      console.error('Delete error', err);
      alert('Failed to delete product.');
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setModalError(null);

    let parsedSpecs = {};
    try {
      parsedSpecs = JSON.parse(formData.specifications_raw);
    } catch {
      setModalError('Invalid JSON in Specifications field.');
      setSaving(false);
      return;
    }

    const payload = {
      name: formData.name,
      slug: formData.slug || formData.name.toLowerCase().replace(/[^a-z0-9]+/g, '-'),
      brand: formData.brand,
      category_id: formData.category_id,
      price: Number(formData.price),
      original_price: formData.original_price ? Number(formData.original_price) : undefined,
      stock: Number(formData.stock),
      warranty_months: Number(formData.warranty_months),
      images: formData.images.split('\n').map((s) => s.trim()).filter(Boolean),
      short_desc: formData.name,
      description: formData.description,
      compatibility_tags: {
        socket: formData.socket || undefined,
        memory: formData.memory || undefined,
        tdp_watts: formData.tdp_watts ? Number(formData.tdp_watts) : undefined,
        interface: formData.interface || undefined,
        form_factor: formData.form_factor || undefined,
      },
      specifications: parsedSpecs,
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
      setModalError(getErrorMessage(err, 'Failed to save product.'));
    } finally {
      setSaving(false);
    }
  };

  const filteredProducts = products.filter((p) => {
    const matchSearch = p.name?.toLowerCase().includes(search.toLowerCase()) ||
      p.brand?.toLowerCase().includes(search.toLowerCase());
    const matchCat = !selectedCategory || p.category_id === selectedCategory;
    return matchSearch && matchCat;
  });

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">Hardware Products Management</h1>
          <p className="text-xs text-slate-400 mt-1">
            Maintain technical specs, compatibility socket tags, inventory, and pricing
          </p>
        </div>

        <button
          onClick={handleOpenAdd}
          className="flex items-center gap-2 px-4 py-2.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow-lg transition-colors cursor-pointer"
        >
          <Plus className="w-4 h-4" /> Add New Component
        </button>
      </div>

      {/* Toolbar */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3 flex-1 max-w-md">
          <div className="relative w-full">
            <input
              type="text"
              placeholder="Search components or brands..."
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
            <option value="">All Categories</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
          <span className="text-xs text-slate-400">
            {filteredProducts.length} components found
          </span>
        </div>
      </div>

      {/* Products Table */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold">Component</th>
                <th className="p-4 font-semibold">Brand</th>
                <th className="p-4 font-semibold">Price</th>
                <th className="p-4 font-semibold">Stock</th>
                <th className="p-4 font-semibold">Compatibility Tags</th>
                <th className="p-4 font-semibold">Warranty</th>
                <th className="p-4 font-semibold text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loading ? (
                <tr>
                  <td colSpan={7} className="p-8 text-center text-slate-400">
                    Loading components catalog...
                  </td>
                </tr>
              ) : filteredProducts.length === 0 ? (
                <tr>
                  <td colSpan={7} className="p-8 text-center text-slate-500">
                    No hardware components found matching criteria.
                  </td>
                </tr>
              ) : (
                filteredProducts.map((p) => (
                  <tr key={p.id} className="hover:bg-slate-800/40">
                    <td className="p-4">
                      <div className="flex items-center gap-3">
                        <img
                          src={p.images?.[0] || p.thumbnail}
                          alt=""
                          className="w-10 h-10 rounded bg-slate-950 p-1 border border-slate-800 object-contain"
                        />
                        <div>
                          <div className="font-bold text-white line-clamp-1 max-w-xs">{p.name}</div>
                          <span className="text-[10px] text-slate-500">{p.slug}</span>
                        </div>
                      </div>
                    </td>
                    <td className="p-4 font-semibold text-slate-200 uppercase">{p.brand}</td>
                    <td className="p-4 font-extrabold text-cyan-400">${p.price.toFixed(2)}</td>
                    <td className="p-4">
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        p.stock > 0 ? 'bg-emerald-500/10 text-emerald-400' : 'bg-rose-500/10 text-rose-400'
                      }`}>
                        {p.stock} in stock
                      </span>
                    </td>
                    <td className="p-4">
                      <div className="flex flex-wrap gap-1">
                        {p.compatibility_tags?.socket && (
                          <span className="bg-blue-500/10 text-blue-400 text-[10px] px-1.5 py-0.5 rounded border border-blue-500/20">
                            {p.compatibility_tags.socket}
                          </span>
                        )}
                        {p.compatibility_tags?.memory && (
                          <span className="bg-cyan-500/10 text-cyan-400 text-[10px] px-1.5 py-0.5 rounded border border-cyan-500/20">
                            {p.compatibility_tags.memory}
                          </span>
                        )}
                        {p.compatibility_tags?.tdp_watts && (
                          <span className="bg-purple-500/10 text-purple-400 text-[10px] px-1.5 py-0.5 rounded border border-purple-500/20">
                            {p.compatibility_tags.tdp_watts}W
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="p-4 text-emerald-400 font-semibold">{p.warranty_months}M</td>
                    <td className="p-4 text-right">
                      <div className="flex items-center justify-end gap-2">
                        <button
                          onClick={() => handleOpenEdit(p)}
                          className="p-1.5 rounded-lg text-slate-400 hover:text-cyan-400 hover:bg-slate-800 transition-colors"
                          title="Edit product"
                        >
                          <Edit2 className="w-4 h-4" />
                        </button>
                        <button
                          onClick={() => handleDelete(p.id)}
                          className="p-1.5 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-slate-800 transition-colors"
                          title="Delete product"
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

      {/* Add / Edit Modal */}
      {isModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm animate-fadeIn">
          <div className="relative w-full max-w-3xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl flex flex-col max-h-[90vh] overflow-hidden">
            {/* Modal Header */}
            <div className="px-6 py-4 bg-slate-950 border-b border-slate-800 flex items-center justify-between">
              <h3 className="text-base font-bold text-white">
                {editingId ? 'Edit Hardware Component' : 'Add New Hardware Component'}
              </h3>
              <button
                onClick={() => setIsModalOpen(false)}
                className="text-slate-400 hover:text-white p-1"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Modal Form */}
            <form onSubmit={handleSave} className="p-6 overflow-y-auto space-y-5 text-xs">
              {modalError && (
                <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400 flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{modalError}</span>
                </div>
              )}

              {/* Basic Details */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div className="sm:col-span-2 space-y-1.5">
                  <label className="text-slate-300 font-semibold">Component Name *</label>
                  <input
                    type="text"
                    required
                    value={formData.name}
                    onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">Brand *</label>
                  <input
                    type="text"
                    required
                    value={formData.brand}
                    onChange={(e) => setFormData({ ...formData, brand: e.target.value })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">Category *</label>
                  <select
                    value={formData.category_id}
                    onChange={(e) => setFormData({ ...formData, category_id: e.target.value })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
                  >
                    {categories.map((c) => (
                      <option key={c.id} value={c.id}>{c.name}</option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">Price ($) *</label>
                  <input
                    type="number"
                    step="0.01"
                    required
                    value={formData.price}
                    onChange={(e) => setFormData({ ...formData, price: Number(e.target.value) })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className="text-slate-300 font-semibold">Stock Quantity *</label>
                  <input
                    type="number"
                    required
                    value={formData.stock}
                    onChange={(e) => setFormData({ ...formData, stock: Number(e.target.value) })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                  />
                </div>
              </div>

              {/* Compatibility Tags Section */}
              <div className="p-4 rounded-xl bg-slate-950 border border-slate-800 space-y-3">
                <div className="font-bold text-cyan-400 flex items-center gap-1.5">
                  <Wrench className="w-3.5 h-3.5" /> Hardware Compatibility Tags
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <div className="space-y-1">
                    <label className="text-slate-400">Socket (e.g. AM5, LGA1700)</label>
                    <input
                      type="text"
                      value={formData.socket}
                      onChange={(e) => setFormData({ ...formData, socket: e.target.value })}
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">Memory (e.g. DDR5, DDR4)</label>
                    <input
                      type="text"
                      value={formData.memory}
                      onChange={(e) => setFormData({ ...formData, memory: e.target.value })}
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">TDP / Power (Watts)</label>
                    <input
                      type="number"
                      value={formData.tdp_watts}
                      onChange={(e) => setFormData({ ...formData, tdp_watts: Number(e.target.value) })}
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-slate-400">Form Factor (ATX, ITX)</label>
                    <input
                      type="text"
                      value={formData.form_factor}
                      onChange={(e) => setFormData({ ...formData, form_factor: e.target.value })}
                      className="w-full px-2.5 py-1.5 bg-slate-900 border border-slate-700 rounded text-white"
                    />
                  </div>
                </div>
              </div>

              {/* Technical Specifications JSON */}
              <div className="space-y-1.5">
                <label className="text-slate-300 font-semibold">Technical Specifications (JSON format)</label>
                <textarea
                  rows={4}
                  value={formData.specifications_raw}
                  onChange={(e) => setFormData({ ...formData, specifications_raw: e.target.value })}
                  className="w-full p-2.5 bg-slate-950 border border-slate-700 rounded-lg text-cyan-300 font-mono text-xs"
                />
              </div>

              {/* Images & Description */}
              <div className="space-y-1.5">
                <label className="text-slate-300 font-semibold">Image URLs (one per line)</label>
                <textarea
                  rows={2}
                  value={formData.images}
                  onChange={(e) => setFormData({ ...formData, images: e.target.value })}
                  className="w-full p-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                />
              </div>

              {/* Actions */}
              <div className="pt-4 border-t border-slate-800 flex items-center justify-end gap-3">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 font-semibold rounded-lg"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-5 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-lg shadow cursor-pointer"
                >
                  {saving ? 'Saving...' : 'Save Component'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
