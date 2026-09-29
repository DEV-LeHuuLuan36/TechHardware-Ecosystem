import React from 'react';
import { AlertCircle, RefreshCw } from 'lucide-react';
import { useTranslation } from '../context/I18nContext';

interface ErrorBoundaryProps {
  children: React.ReactNode;
}

interface ErrorBoundaryState {
  error: Error | null;
}

/**
 * Layout-scoped ErrorBoundary — A3.3.
 *
 * Catches render-time errors thrown by a page (typically an
 * unexpected data shape from the API such as the post-T2.1b product
 * schema being read by code that still expects scalar price/stock)
 * and surfaces a recoverable message inside the content slot. The
 * surrounding sidebar and shell stay mounted so the user can navigate
 * away without losing the navigation context.
 *
 * The Admin Portal only needs ONE ErrorBoundary at the layout level
 * (per A3.3 — "Chỉ thêm một component này, không refactor thêm.").
 */
export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    // Surface the error in dev; do not leak details to the UI.
    // eslint-disable-next-line no-console
    console.error('[AdminLayout ErrorBoundary]', error, info);
  }

  private handleReload = (): void => {
    if (typeof window !== 'undefined') {
      window.location.reload();
    }
  };

  render(): React.ReactNode {
    if (this.state.error) {
      // useTranslation is a hook and must run inside a function
      // component, so we delegate the actual UI to one. The class
      // component only owns the error state itself.
      return <ErrorFallback error={this.state.error} onReload={this.handleReload} />;
    }
    return this.props.children;
  }
}

interface ErrorFallbackProps {
  error: Error;
  onReload: () => void;
}

const ErrorFallback: React.FC<ErrorFallbackProps> = ({ error, onReload }) => {
  const { t } = useTranslation();
  return (
    <div className="p-8 max-w-2xl mx-auto">
      <div className="bg-slate-900 border border-rose-500/40 rounded-2xl p-6 space-y-4 shadow-xl">
        <div className="flex items-center gap-3 text-rose-400">
          <div className="w-10 h-10 rounded-xl bg-rose-500/15 border border-rose-500/30 flex items-center justify-center">
            <AlertCircle className="w-5 h-5" />
          </div>
          <h2 className="text-lg font-extrabold text-white">{t('layout.errorBoundaryTitle')}</h2>
        </div>
        <p className="text-sm text-slate-300 leading-relaxed">
          {t('layout.errorBoundaryBody')}
        </p>
        <div className="p-3 bg-slate-950 border border-slate-800 rounded-lg text-xs font-mono text-rose-300 break-words">
          {error.message || 'Unknown error'}
        </div>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={onReload}
            className="inline-flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow transition-colors"
          >
            <RefreshCw className="w-4 h-4" /> {t('layout.errorBoundaryReload')}
          </button>
        </div>
      </div>
    </div>
  );
};

export default ErrorBoundary;
