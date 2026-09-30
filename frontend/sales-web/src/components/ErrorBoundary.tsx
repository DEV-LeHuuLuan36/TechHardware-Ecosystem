                                                                                                                                                                                                                                                                                                                                                                                                                                                                           
import React from 'react';
import { AlertTriangle, RotateCw } from 'lucide-react';
import { useTranslation } from '../context/I18nContext';

interface ErrorBoundaryProps {
  children: React.ReactNode;
  /** When this value changes the boundary resets its error state. */
  resetKey?: string | number | null;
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
    // eslint-disable-next-line no-console
    console.error('SalesPortal route error boundary caught:', error, info);
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    // Reset the error state when the consumer asks for it (e.g. when
    // location.pathname changes). This prevents a stale error from one
    // route bleeding into the next.
    if (
      this.state.hasError &&
      prevProps.resetKey !== this.props.resetKey
    ) {
      // eslint-disable-next-line react/no-did-update-set-state
      this.setState({ hasError: false, message: null });
    }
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
        {import.meta.env.DEV && message && (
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
