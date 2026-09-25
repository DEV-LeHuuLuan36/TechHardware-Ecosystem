import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { AdminLayout } from './components/AdminLayout';
import { ProtectedRoute, ROLES, Role } from './components/ProtectedRoute';

// Pages
import { Login } from './pages/Login';
import { Dashboard } from './pages/Dashboard';
import { Products } from './pages/Products';
import { Categories } from './pages/Categories';
import { Compatibility } from './pages/Compatibility';
import { Orders } from './pages/Orders';
import { Knowledge } from './pages/Knowledge';
import { DocumentManager } from './pages/admin/DocumentManager';
import { ApprovalQueue } from './pages/admin/ApprovalQueue';
import { PolicyManager } from './pages/admin/PolicyManager';
import { PolicyApproval } from './pages/admin/PolicyApproval';
import { Ingestion } from './pages/admin/Ingestion';
import { AISettings } from './pages/AISettings';
import { QualityDashboard } from './pages/QualityDashboard';
import { Users } from './pages/Users';
import { ChangePassword } from './pages/ChangePassword';

// T1.1 RBAC: map each route to its allowed roles.
// Read-only routes (Dashboard, Compatibility, Knowledge read) are open to
// every authenticated user. Mutation routes are restricted.
const ADMIN_ONLY: Role[] = [ROLES.SYSTEM_ADMIN];
const ADMIN_OR_PRODUCT_ADMIN: Role[] = [ROLES.SYSTEM_ADMIN, ROLES.PRODUCT_ADMIN];
const SALES_OR_HIGHER: Role[] = [
  ROLES.SALES,
  ROLES.PRODUCT_ADMIN,
  ROLES.SALES_MANAGER,
  ROLES.SYSTEM_ADMIN,
];
const SM_OR_ADMIN: Role[] = [ROLES.SALES_MANAGER, ROLES.SYSTEM_ADMIN];

export const App: React.FC = () => {
  return (
    <Router>
      <Routes>
        <Route path="/login" element={<Login />} />

        {/* Auth-only, any role */}
        <Route
          path="/dashboard"
          element={
            <ProtectedRoute>
              <AdminLayout>
                <Dashboard />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/compatibility"
          element={
            <ProtectedRoute allowedRoles={SALES_OR_HIGHER}>
              <AdminLayout>
                <Compatibility />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/knowledge"
          element={
            <ProtectedRoute allowedRoles={SALES_OR_HIGHER}>
              <AdminLayout>
                <Knowledge />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/orders"
          element={
            <ProtectedRoute allowedRoles={SALES_OR_HIGHER}>
              <AdminLayout>
                <Orders />
              </AdminLayout>
            </ProtectedRoute>
          }
        />

        {/* Product knowledge management — T1.2 / T1.3 will refine */}
        <Route
          path="/products"
          element={
            <ProtectedRoute allowedRoles={SALES_OR_HIGHER}>
              <AdminLayout>
                <Products />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/categories"
          element={
            <ProtectedRoute allowedRoles={SALES_OR_HIGHER}>
              <AdminLayout>
                <Categories />
              </AdminLayout>
            </ProtectedRoute>
          }
        />

        {/* Mutation routes — Product Admin + System Admin */}
        <Route
          path="/documents"
          element={
            <ProtectedRoute allowedRoles={ADMIN_OR_PRODUCT_ADMIN}>
              <AdminLayout>
                <DocumentManager />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/ingestion"
          element={
            <ProtectedRoute allowedRoles={ADMIN_OR_PRODUCT_ADMIN}>
              <AdminLayout>
                <Ingestion />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/documents/queue"
          element={
            <ProtectedRoute allowedRoles={[ROLES.SALES_MANAGER, ROLES.SYSTEM_ADMIN]}>
              <AdminLayout>
                <ApprovalQueue />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/pricing"
          element={
            <ProtectedRoute allowedRoles={ADMIN_OR_PRODUCT_ADMIN}>
              <AdminLayout>
                <PolicyManager />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/policies/queue"
          element={
            <ProtectedRoute allowedRoles={[ROLES.SALES_MANAGER, ROLES.SYSTEM_ADMIN]}>
              <AdminLayout>
                <PolicyApproval />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        {/* System Admin only */}
        <Route
          path="/ai-settings"
          element={
            <ProtectedRoute allowedRoles={ADMIN_ONLY}>
              <AdminLayout>
                <AISettings />
              </AdminLayout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/users"
          element={
            <ProtectedRoute allowedRoles={ADMIN_ONLY}>
              <AdminLayout>
                <Users />
              </AdminLayout>
            </ProtectedRoute>
          }
        />

        {/* T5.2 — Quality Dashboard (UC-L03, UC-L04). Manager + Admin only. */}
        <Route
          path="/quality"
          element={
            <ProtectedRoute allowedRoles={SM_OR_ADMIN}>
              <AdminLayout>
                <QualityDashboard />
              </AdminLayout>
            </ProtectedRoute>
          }
        />

        {/* Change password — any authenticated user */}
        <Route
          path="/change-password"
          element={
            <ProtectedRoute>
              <AdminLayout>
                <ChangePassword />
              </AdminLayout>
            </ProtectedRoute>
          }
        />

        {/* Fallback */}
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </Router>
  );
};

export default App;
