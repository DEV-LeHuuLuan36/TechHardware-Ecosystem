/**
 * ErrorBoundary — class-based error boundary used by the protected
 * Shell so a render-time exception in any page no longer tears down
 * Header/Footer. The user sees a short localized message plus a
 * reload button instead of a blank screen.
 *
 * Placement: one instance, mounted inside <Shell> via the page slot.
 * The Header and Footer themselves render OUTSIDE the boundary, so
 * the chrome stays visible even when the page content explodes.
 */
import React from 'react';
import { AlertTriangle, RotateCw } from 'lucide-react';
import { useTranslation } from '../context/I18nContext';

interface ErrorBoundaryProps {
  children: React.ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
  message: string | null;
}

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, message: null };
  }

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    const message =
      error instanceof Error ? error.message : typeof error === 'string' ? error : null;
    return { hasError: true, message };
  }

  componentDidCatch(error: unknown, info: React.ErrorInfo): void {
    // Surface to the dev console — keeps the same behaviour as React's
    // default uncaught-error logging.
    // eslint-disable-next-line no-console
    console.error('SalesPortal route error boundary caught:', error, info);
  }

  private handleReload = () => {
    if (typeof window !== 'undefined') {
      window.location.reload();
    }
  };

  render(): React.ReactNode {
    if (!this.state.hasError) return this.props.children;
    return <ErrorFallback message={this.state.message} onReload={this.handleReload} />;
  }
}

const ErrorFallback: React.FC<{ message: string | null; onReload: () => void }> = ({
  message,
  onReload,
}) => {
  const { t } = useTranslation();
  return (
    <div
      role="alert"
      data-testid="route-error-fallback"
      className="max-w-3xl mx-auto px-4 py-12"
    >
      <div className="rounded-2xl border border-rose-500/30 bg-rose-500/10 p-6 space-y-3">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-rose-500/20 border border-rose-500/40 flex items-center justify-center text-rose-300">
            <AlertTriangle className="w-5 h-5" />
          </div>
          <h2 className="text-lg font-semibold text-rose-200">
            {t('routeError.title', 'Trang này gặp lỗi khi hiển thị')}
          </h2>
        </div>
        <p className="text-sm text-rose-100/90">
          {t('routeError.body', 'Đã xảy ra lỗi khi tải nội dung. Bạn có thể thử tải lại trang; nếu lỗi lặp lại, vui lòng liên hệ admin.')}
        </p>
        {message && (
          <pre className="text-[11px] text-rose-100/70 bg-rose-950/40 border border-rose-900/50 rounded-md p-3 overflow-x-auto whitespace-pre-wrap break-all">
            {message}
          </pre>
        )}
        <div>
          <button
            type="button"
            onClick={onReload}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-rose-500 hover:bg-rose-400 text-white text-sm font-semibold transition-colors"
          >
            <RotateCw className="w-4 h-4" />
            {t('routeError.reload', 'Tải lại trang')}
          </button>
        </div>
      </div>
    </div>
  );
};

export default ErrorBoundary;
