import React, { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { useTranslation } from '../context/I18nContext';

interface ModalShellProps {
  title: string;
  subtitle?: string;
  onClose: () => void;
  /** When false, the overlay click is a no-op (e.g. while submitting). */
  dismissable?: boolean;
  children: React.ReactNode;
  /** Optional initial focus selector — defaults to the first focusable
   *  element inside the dialog. */
  initialFocusSelector?: string;
  /** Extra className for the dialog box. */
  className?: string;
}

/** A11y-friendly modal dialog rendered via portal to <body>.
 *
 *  - Esc closes
 *  - Click on the overlay closes
 *  - Close (✕) button
 *  - Body scroll locked while open
 *  - Auto-focus on the first input
 *  - Vertically + horizontally centered, max-height 90dvh, internal scroll
 */
export const ModalShell: React.FC<ModalShellProps> = ({
  title,
  subtitle,
  onClose,
  dismissable = true,
  children,
  initialFocusSelector,
  className,
}) => {
  const { t } = useTranslation();
  const dialogRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && dismissable) onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [dismissable, onClose]);

  useEffect(() => {
    // Lock background scroll while open.
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  useEffect(() => {
    // Auto-focus first input (or selector-provided target).
    const root = dialogRef.current;
    if (!root) return;
    const target = initialFocusSelector
      ? (root.querySelector(initialFocusSelector) as HTMLElement | null)
      : (root.querySelector('input, select, textarea, button') as HTMLElement | null);
    if (target) {
      // Defer one frame so React commits the form before focus runs.
      requestAnimationFrame(() => target.focus());
    }
  }, [initialFocusSelector]);

  if (typeof document === 'undefined') return null;

  return createPortal(
    <div
      className="fixed inset-0 z-[1000] bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-4 overflow-y-auto"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={(e) => {
        if (dismissable && e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className={
          'w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-2xl max-h-[90dvh] overflow-y-auto ' +
          (className ?? '')
        }
      >
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-lg font-extrabold text-white">{title}</h2>
            {subtitle && <p className="text-xs text-slate-400 mt-1">{subtitle}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={!dismissable}
            aria-label={t('common.close')}
            className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  );
};

export default ModalShell;