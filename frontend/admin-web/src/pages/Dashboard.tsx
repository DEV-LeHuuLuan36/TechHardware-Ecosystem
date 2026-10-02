import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Cpu,
  Database,
  ArrowUpRight,
  Bot,
} from 'lucide-react';
import { productsAPI, categoriesAPI, documentsAPI } from '../services/api';
import { useTranslation } from '../context/I18nContext';

export const Dashboard: React.FC = () => {
  const { t } = useTranslation();
  const [stats, setStats] = useState({
    products: 0,
    categories: 0,
    documents: 0,
  });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchDashboardData = async () => {
      try {
        const [prodRes, catRes, docRes] = await Promise.all([
          productsAPI.list({ page_size: 1 }),
          categoriesAPI.list(),
          documentsAPI.list(),
        ]);

        setStats({
          products: prodRes.data.total || 0,
          categories: catRes.data?.length || 0,
          documents: docRes.data?.length || 0,
        });
      } catch (err) {
        console.error('Failed to load dashboard metrics', err);
      } finally {
        setLoading(false);
      }
    };
    fetchDashboardData();
  }, []);

  return (
    <div className="space-y-8">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-extrabold text-white tracking-tight">
          {t('dashboard.title')}
        </h1>
        <p className="text-xs text-slate-400 mt-1">{t('dashboard.subtitle')}</p>
      </div>

      {/* Metrics Row */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.metricProducts')}
            </span>
            <div className="w-8 h-8 rounded-lg bg-blue-500/10 text-blue-400 flex items-center justify-center">
              <Cpu className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.products}</div>
          <Link to="/products" className="text-[11px] text-blue-400 hover:underline flex items-center gap-1 font-semibold">
            {t('dashboard.manageCatalog')} <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>

        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.metricCategories')}
            </span>
            <div className="w-8 h-8 rounded-lg bg-cyan-500/10 text-cyan-400 flex items-center justify-center">
              <Database className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.categories}</div>
          <Link to="/categories" className="text-[11px] text-cyan-400 hover:underline flex items-center gap-1 font-semibold">
            {t('dashboard.viewCategories')} <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>

        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.metricDocuments')}
            </span>
            <div className="w-8 h-8 rounded-lg bg-purple-500/10 text-purple-400 flex items-center justify-center">
              <Bot className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.documents}</div>
          <Link to="/documents" className="text-[11px] text-purple-400 hover:underline flex items-center gap-1 font-semibold">
            {t('dashboard.manageDocuments')} <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>
      </div>
    </div>
  );
};