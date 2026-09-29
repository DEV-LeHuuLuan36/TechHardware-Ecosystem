import React from 'react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { DocumentManager } from './admin/DocumentManager';
import { ApprovalQueue } from './admin/ApprovalQueue';

                                                                                                                                                                                                                                                                                                                                                                                                                                                                          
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
