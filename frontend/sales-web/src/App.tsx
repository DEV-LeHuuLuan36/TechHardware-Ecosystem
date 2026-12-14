import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { Header } from './components/Header';
import { AuthProvider } from './context/AuthContext';
import { I18nProvider } from './context/I18nContext';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ErrorBoundary } from './components/ErrorBoundary';

import { Assistant } from './pages/Assistant';
import { Login } from './pages/Login';


const Shell: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  return (
    <div className="shell-viewport">
      <div className="shell-header-row">
        <Header />
      </div>
      <main className="shell-main-row">
        <ErrorBoundary>
          <div className="shell-route">{children}</div>
        </ErrorBoundary>
      </main>
    </div>
  );
};
                                                                                                                                                                                                                                                                                                                                         
const ALLOWED = ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] as const;

export const App: React.FC = () => {
  return (
    <I18nProvider>
      <AuthProvider>
        <Router>
          <Routes>
          {}
          <Route path="/login" element={<Login />} />

          {}
          <Route
            path="/"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <Navigate to="/assistant" replace />
                </Shell>
              </ProtectedRoute>
            }
          />

          {}
          <Route
            path="/assistant"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <Assistant />
                </Shell>
              </ProtectedRoute>
            }
          />

          {}
          <Route
            path="/content"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <Navigate to="/assistant?mode=content" replace />
                </Shell>
              </ProtectedRoute>
            }
          />

          <Route
            path="/marketing"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <Navigate to="/assistant?mode=marketing" replace />
                </Shell>
              </ProtectedRoute>
            }
          />

          <Route
            path="/history"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <Navigate to="/assistant" replace />
                </Shell>
              </ProtectedRoute>
            }
          />

          <Route
            path="/history/:messageId"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <Navigate to="/assistant" replace />
                </Shell>
              </ProtectedRoute>
            }
          />

          {}
          <Route
            path="*"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <Navigate to="/assistant" replace />
                </Shell>
              </ProtectedRoute>
            }
          />
        </Routes>
      </Router>
      </AuthProvider>
    </I18nProvider>
  );
};

export default App;
