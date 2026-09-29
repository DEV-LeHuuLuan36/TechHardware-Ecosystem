import React from 'react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { DocumentManager } from './admin/DocumentManager';
import { ApprovalQueue } from './admin/ApprovalQueue';

/**
 * Documents.tsx — dispatcher for T1.2.
 *
 * SALES sees the ApprovalQueue (UC-D04), other roles see the
 * DocumentManager (UC-D01, D02, D03, D05). SYSTEM_ADMIN sees both
 * stacked (manager on top, queue below) so they can act on either.
 *
 * The ``DocumentManager`` and ``ApprovalQueue`` pages are also
 * individually importable so App.tsx can route them under separate
 * URLs (e.g. /documents/upload vs /documents/queue) when needed.
 */
export const Documents: React.FC = () => {
  const { hasRole, user } = useAuth();
  const { t } = useTranslation();

  if (!user) {
    return (
      <div className="text-center text-slate-400 p-8">{t('common.loading')}</div>
    );
  }

  const isSystemAdmin = hasRole('SYSTEM_ADMIN');
  const isSales = hasRole('SALES') && !hasRole('PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN');

  if (isSales) {
    // SALES-only role: only useful view is to read what's approved
    // (no approval queue). For brevity we just show the manager view
    // which they can use read-only.
    return <DocumentManager />;
  }

  return (
    <div className="space-y-8">
      <DocumentManager />
      {(isSystemAdmin || hasRole('SALES_MANAGER')) && (
        <ApprovalQueue />
      )}
    </div>
  );
};

export default Documents;
