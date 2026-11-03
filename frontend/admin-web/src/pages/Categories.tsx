import React, { useEffect, useState } from 'react';
import { Plus, FolderTree, Trash2, X, AlertCircle } from 'lucide-react';
import { categoriesAPI } from '../services/api';
import { useTranslation } from '../context/I18nContext';
import { useAuth } from '../context/AuthContext';
import { canDo } from '../permissions';

export const Categories: React.FC = () => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const canCreate = canDo(user?.role, 'categories', 'create');
  const canDelete = canDo(user?.role, 'categories', 'delete');
  const [categories, setCategories] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [description, setDescription] = useState('');
  const [saving, setSaving] = useState(false);

  const loadCategories = async () => {
    setLoading(true);
    try {
      const res = await categoriesAPI.list();
      setCategories(res.data || []);
    } catch (err) {
      console.error('Failed to load categories', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadCategories();
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await categoriesAPI.create({
        name,
        slug: slug || name.toLowerCase().replace(/[^a-z0-9]+/g, '-'),
        description,
      });
      setIsModalOpen(false);
      setName('');
      setSlug('');
      setDescription('');
      loadCategories();
    } catch (err) {
      console.error('Create category error', err);
      alert(t('categories.createFailed'));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: string) => {
    if (!window.confirm(t('categories.deleteConfirm'))) return;
    try {
      await categoriesAPI.delete(id);
      loadCategories();
    } catch (err) {
      console.error('Delete error', err);
      alert(t('categories.createFailed'));
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">{t('categories.title')}</h1>
          <p className="text-xs text-slate-400 mt-1">{t('categories.subtitle')}</p>
        </div>

        {canCreate && (
          <button
            onClick={() => setIsModalOpen(true)}
            className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow cursor-pointer"
          >
            <Plus className="w-4 h-4" /> {t('categories.addNew')}
          </button>
        )}
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <table className="w-full text-left text-xs border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
              <th className="p-4 font-semibold">{t('categories.colName')}</th>
              <th className="p-4 font-semibold">{t('categories.colSlug')}</th>
              <th className="p-4 font-semibold">{t('categories.colDescription')}</th>
              <th className="p-4 font-semibold text-right">{t('categories.colActions')}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 text-slate-300">
            {loading ? (
              <tr><td colSpan={4} className="p-6 text-center text-slate-500">{t('categories.loading')}</td></tr>
            ) : categories.map((cat) => (
              <tr key={cat.id} className="hover:bg-slate-800/40">
                <td className="p-4 font-bold text-white flex items-center gap-2.5">
                  <FolderTree className="w-4 h-4 text-cyan-400" />
                  <span>{cat.name}</span>
                </td>
                <td className="p-4 font-mono text-cyan-300">{cat.slug}</td>
                <td className="p-4 text-slate-400 max-w-sm truncate">{cat.description || t('categories.defaultDescText')}</td>
                <td className="p-4 text-right">
                  {canDelete && (
                    <button
                      onClick={() => handleDelete(cat.id)}
                      className="p-1.5 text-slate-400 hover:text-rose-400"
                      title={t('common.delete')}
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {isModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm">
          <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between pb-3 border-b border-slate-800">
              <h3 className="font-bold text-white text-sm">{t('categories.modalTitle')}</h3>
              <button onClick={() => setIsModalOpen(false)} className="text-slate-400 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleSave} className="space-y-3 text-xs">
              <div className="space-y-1">
                <label className="text-slate-300 font-semibold">{t('categories.labelName')} *</label>
                <input
                  type="text"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                  placeholder={t('categories.namePlaceholder')}
                />
              </div>

              <div className="space-y-1">
                <label className="text-slate-300 font-semibold">{t('categories.labelSlug')}</label>
                <input
                  type="text"
                  value={slug}
                  onChange={(e) => setSlug(e.target.value)}
                  className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white font-mono"
                  placeholder={t('categories.slugPlaceholder')}
                />
              </div>

              <div className="space-y-1">
                <label className="text-slate-300 font-semibold">{t('categories.labelDescription')}</label>
                <textarea
                  rows={2}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                />
              </div>

              <div className="pt-3 border-t border-slate-800 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="px-3 py-1.5 bg-slate-800 text-slate-300 rounded-lg"
                >
                  {t('common.cancel')}
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-4 py-1.5 bg-blue-600 hover:bg-blue-500 text-white font-bold rounded-lg shadow"
                >
                  {saving ? t('categories.submitting') : t('categories.submit')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
