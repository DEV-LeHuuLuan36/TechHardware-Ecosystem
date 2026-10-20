import React from 'react';
import { Link } from 'react-router-dom';
import { Cpu } from 'lucide-react';
import { useTranslation } from '../context/I18nContext';
import { useAuth } from '../context/AuthContext';

/**
 * Site footer. This is a SIBLING of the 100dvh chat block (see
 * `App.tsx` + `index.css`), so it starts at or below the bottom of the
 * first viewport and is reached by scrolling the page down. It is never
 * hidden, conditionally removed, or clipped by a locked body scroll —
 * it simply follows the first-screen block in normal document flow.
 *
 * Surfaces come from the shared Admin Web palette (`--th-header`,
 * `--th-surface-1`, `--th-border-strong`) so it reads as part of the
 * same system rather than a separate color block.
 */
export const Footer: React.FC = () => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const showAdminLink = user !== null && user.role !== 'SALES';

  return (
    <footer className="site-footer text-sm">
      <div className="max-w-[1040px] mx-auto px-4 sm:px-6 py-10 grid grid-cols-1 md:grid-cols-3 gap-8">
        <div>
          <div className="flex items-center gap-2 mb-4">
            <span className="w-8 h-8 rounded-lg bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center text-white shadow-md shadow-blue-500/20">
              <Cpu className="w-4 h-4" />
            </span>
            <span className="text-lg font-bold tracking-tight text-th-text">
              {t('common.brand')}
            </span>
          </div>
          <p className="text-xs text-th-text-muted leading-relaxed mb-4">
            {t('footer.tagline')}
          </p>
          <p className="text-xs text-th-text-faint leading-relaxed">
            {t('footer.lookupOnlyNote')}
          </p>
        </div>

        <div>
          <h5 className="font-semibold text-th-text mb-3 text-xs uppercase tracking-wider">
            {t('footer.catHeading')}
          </h5>
          <ul className="space-y-2 text-xs">
            {(
              [
                ['phone', 'footer.catPhone'],
                ['tablet', 'footer.catTablet'],
                ['laptop', 'footer.catLaptop'],
                ['watch', 'footer.catWatch'],
                ['earphone', 'footer.catEarphone'],
                ['accessory', 'footer.catAccessory'],
              ] as const
            ).map(([topic, key]) => (
              <li key={topic}>
                <Link
                  to={`/assistant?topic=${topic}`}
                  className="text-th-text-muted hover:text-th-text transition-colors"
                >
                  {t(key)}
                </Link>
              </li>
            ))}
          </ul>
        </div>

        {showAdminLink && (
          <div>
            <h5 className="font-semibold text-th-text mb-3 text-xs uppercase tracking-wider">
              {t('footer.adminHeading')}
            </h5>
            <p className="text-xs text-th-text-muted mb-3">{t('footer.adminDesc')}</p>
            <a
              href="http://127.0.0.1:5174"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-th-surface-1 hover:bg-th-surface-2 border border-th-border-strong text-th-text text-xs font-medium transition-colors"
            >
              {t('footer.openAdminCta')}
            </a>
          </div>
        )}
      </div>

      <div className="border-t border-th-border py-6 px-4 text-center text-xs text-th-text-faint">
        <p>{t('footer.copyright').replace('{year}', String(new Date().getFullYear()))}</p>
      </div>
    </footer>
  );
};

export default Footer;