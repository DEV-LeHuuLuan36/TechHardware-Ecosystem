import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { AdminLayout } from './components/AdminLayout';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ROLES, Role } from './roles';
import { canViewPage, canDo, Capability } from './permissions';
import { useAuth } from './context/AuthContext';

// Pages
import { Login } from './pages/Login';
import { Dashboard } from './pages/Dashboard';
import { Products } from './pages/Products';
import { Categories } from './pages/Categories';
// A4 — /compatibility removed entirely.
import { Knowledge } from './pages/Knowledge';
import { DocumentManager } from './pages/admin/DocumentManager';
import { ApprovalQueue } from './pages/admin/ApprovalQueue';
import { PolicyManager } from './pages/admin/PolicyManager';
import { PolicyApproval } from './pages/admin/PolicyApproval';
import { Ingestion } from './pages/admin/Ingestion';
import { DocxSessions } from './pages/admin/DocxSessions';
import { AISettings } from './pages/AISettings';
import { QualityDashboard } from './pages/QualityDashboard';
import { Users } from './pages/Users';
import { ChangePassword } from './pages/ChangePassword';

// Route gate: reads the current user's role and asks the RBAC matrix
// (permissions.ts) whether the role may view the page / perform the
// action. Unauthorised visitors get the 403 page rendered by
// <ProtectedRoute />.
const Gate: React.FC<{
  page: string;
  action?: Capability;
  children: React.ReactNode;
}> = ({ page, action, children }) => {
  const { user } = useAuth();
  const role: Role | null = (user?.role as Role | undefined) ?? null;
  const allowed = action
    ? canDo(role, page, action) && canViewPage(role, page)
    : canViewPage(role, page);
  return (
    <ProtectedRoute allowedRoles={allowed && role ? [role] : []}>
      <AdminLayout>{children}</AdminLayout>
    </ProtectedRoute>
  );
};

export const App: React.FC = () => {
  return (
    <Router>
      <Routes>
        <Route path="/login" element={<Login />} />

        {/* Auth-only, any Admin Portal role */}
        <Route
          path="/dashboard"
          element={
            <Gate page="dashboard">
              <Dashboard />
            </Gate>
          }
        />
        <Route
          path="/knowledge"
          element={
            <Gate page="knowledge">
              <Knowledge />
            </Gate>
          }
        />

        <Route
          path="/products"
          element={
            <Gate page="products">
              <Products />
            </Gate>
          }
        />
        <Route
          path="/categories"
          element={
            <Gate page="categories">
              <Categories />
            </Gate>
          }
        />

        {/* Mutation routes — Product Admin + System Admin */}
        <Route
          path="/documents"
          element={
            <Gate page="documents">
              <DocumentManager />
            </Gate>
          }
        />
        {/* Legacy ingestion (Excel/PDF/image) — SYS_ADMIN only. */}
        <Route
          path="/ingestion"
          element={
            <Gate page="ingestion">
              <Ingestion />
            </Gate>
          }
        />
        {/* DOCX session upload + view — PA sees template+current,
            SM+SYS upload. */}
        <Route
          path="/docx-sessions"
          element={
            <Gate page="docxSessions">
              <DocxSessions />
            </Gate>
          }
        />
        <Route
          path="/documents/queue"
          element={
            <Gate page="documentsQueue">
              <ApprovalQueue />
            </Gate>
          }
        />
        <Route
          path="/pricing"
          element={
            <Gate page="pricing">
              <PolicyManager />
            </Gate>
          }
        />
        <Route
          path="/policies/queue"
          element={
            <Gate page="policyApproval">
              <PolicyApproval />
            </Gate>
          }
        />
        {/* System Admin only */}
        <Route
          path="/ai-settings"
          element={
            <Gate page="aiSettings">
              <AISettings />
            </Gate>
          }
        />
        <Route
          path="/users"
          element={
            <Gate page="users">
              <Users />
            </Gate>
          }
        />

        <Route
          path="/quality"
          element={
            <Gate page="quality">
              <QualityDashboard />
            </Gate>
          }
        />

        {/* Change password — any authenticated user */}
        <Route
          path="/change-password"
          element={
            <Gate page="changePassword">
              <ChangePassword />
            </Gate>
          }
        />

        {/* Fallback */}
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </Router>
  );
};

export default App;
