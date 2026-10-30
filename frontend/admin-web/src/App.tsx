import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { AdminLayout } from './components/AdminLayout';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ROLES, Role } from './roles';
import { canViewPage, canDo, Capability } from './permissions';
import { useAuth } from './context/AuthContext';

import { Login } from './pages/Login';
import { Dashboard } from './pages/Dashboard';
import { Products } from './pages/Products';
import { Categories } from './pages/Categories';
import { Knowledge } from './pages/Knowledge';
import { DocumentManager } from './pages/admin/DocumentManager';
import { ApprovalQueue } from './pages/admin/ApprovalQueue';
import { PolicyManager } from './pages/admin/PolicyManager';
import { DocxSessions } from './pages/admin/DocxSessions';
import { AISettings } from './pages/AISettings';
import { QualityDashboard } from './pages/QualityDashboard';
import { HistoryAssistant } from './pages/HistoryAssistant';
import { HistoryAssistantTrace } from './pages/HistoryAssistantTrace';
import { Users } from './pages/Users';
import { ChangePassword } from './pages/ChangePassword';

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

        {}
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

        {}
        <Route
          path="/documents"
          element={
            <Gate page="documents">
              <DocumentManager />
            </Gate>
          }
        />
        {}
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
        {}
        {}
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

        <Route
          path="/history-assistant"
          element={
            <Gate page="historyAssistant">
              <HistoryAssistant />
            </Gate>
          }
        />
        <Route
          path="/history-assistant/:messageId"
          element={
            <Gate page="historyAssistant">
              <HistoryAssistantTrace />
            </Gate>
          }
        />

        {}
        <Route
          path="/change-password"
          element={
            <Gate page="changePassword">
              <ChangePassword />
            </Gate>
          }
        />

        {}
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </Router>
  );
};

export default App;
