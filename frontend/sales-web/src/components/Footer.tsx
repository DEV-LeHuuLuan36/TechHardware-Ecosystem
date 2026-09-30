import React from 'react';
import { Link } from 'react-router-dom';
import {
  Smartphone,
  ShieldCheck,
  Truck,
  RefreshCcw,
  Bot,
  Heart,
} from 'lucide-react';
import { useTranslation } from '../context/I18nContext';
import { useAuth } from '../context/AuthContext';

export const Footer: React.FC = () => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const showAdminLink = user !== null && user.role !== 'SALES';
  return (
    <footer className="bg-slate-950 text-slate-400 border-t border-slate-800 text-sm">
      <div className="border-b border-slate-900 bg-slate-900/50 py-8 px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto grid grid-cols-1 md:grid-cols-4 gap-6">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 shrink-0">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">{t('footer.authenticTitle')}</h4>
              <p className="text-xs text-slate-400">{t('footer.authenticDesc')}</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400 shrink-0">
              <Truck className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">{t('footer.shippingTitle')}</h4>
              <p className="text-xs text-slate-400">{t('footer.shippingDesc')}</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-center text-emerald-400 shrink-0">
              <RefreshCcw className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">{t('footer.returnsTitle')}</h4>
              <p className="text-xs text-slate-400">{t('footer.returnsDesc')}</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-purple-500/10 border border-purple-500/20 flex items-center justify-center text-purple-400 shrink-0">
              <Bot className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">{t('footer.aiTitle')}</h4>
              <p className="text-xs text-slate-400">{t('footer.aiDesc')}</p>
            </div>
          </div>
        </div>
      </div>

      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-12 grid grid-cols-1 md:grid-cols-4 gap-8">
        <div>
          <div className="flex items-center gap-2 mb-4">
            <div className="w-8 h-8 rounded bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center text-white">
              <Smartphone className="w-5 h-5" />
            </div>
            <span className="text-lg font-bold text-white tracking-tight">
              {t('common.brand').slice(0, 4)}<span className="text-cyan-400">{t('common.brand').slice(4)}</span>
            </span>
          </div>
          <p className="text-xs text-slate-400 leading-relaxed mb-4">
            {t('footer.tagline')}
          </p>
        </div>

        <div>
          <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">{t('footer.catHeading')}</h5>
          <ul className="space-y-2 text-xs">
            <li><Link to="/lookup?category=phone" className="hover:text-cyan-400 transition-colors">{t('footer.catPhone')}</Link></li>
            <li><Link to="/lookup?category=tablet" className="hover:text-cyan-400 transition-colors">{t('footer.catTablet')}</Link></li>
            <li><Link to="/lookup?category=laptop" className="hover:text-cyan-400 transition-colors">{t('footer.catLaptop')}</Link></li>
            <li><Link to="/lookup?category=watch" className="hover:text-cyan-400 transition-colors">{t('footer.catWatch')}</Link></li>
            <li><Link to="/lookup?category=earphone" className="hover:text-cyan-400 transition-colors">{t('footer.catEarphone')}</Link></li>
            <li><Link to="/lookup?category=accessory" className="hover:text-cyan-400 transition-colors">{t('footer.catAccessory')}</Link></li>
          </ul>
        </div>

        <div>
          <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">{t('footer.salesToolsHeading')}</h5>
          <ul className="space-y-2 text-xs">
            <li><Link to="/assistant" className="text-blue-400 hover:text-blue-300 font-semibold transition-colors">{t('header.navAssistant')}</Link></li>
            <li><Link to="/lookup" className="hover:text-cyan-400 transition-colors">{t('header.navLookup')} {t('footer.catPhone').toLowerCase()}</Link></li>
            <li><Link to="/quote" className="hover:text-cyan-400 transition-colors">{t('header.navQuote')}</Link></li>
            <li><Link to="/content" className="hover:text-cyan-400 transition-colors">{t('header.navContent')}</Link></li>
            <li><a href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer" className="hover:text-cyan-400 transition-colors">{t('footer.docsCta')}</a></li>
          </ul>
        </div>

        {showAdminLink && (
          <div>
            <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">{t('footer.adminHeading')}</h5>
            <p className="text-xs text-slate-400 mb-3">
              {t('footer.adminDesc')}
            </p>
            <a
              href="http://127.0.0.1:5174"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-medium transition-colors"
            >
              {t('footer.openAdminCta')}
            </a>
          </div>
        )}
      </div>

      <div className="border-t border-slate-900 py-6 px-4 text-center text-xs text-slate-500">
        <p>{t('footer.copyright').replace('{year}', String(new Date().getFullYear()))}</p>
      </div>
    </footer>
  );
};