import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { Header } from './components/Header';
import { Footer } from './components/Footer';
import { AuthProvider } from './context/AuthContext';
import { I18nProvider } from './context/I18nContext';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ErrorBoundary } from './components/ErrorBoundary';

// Pages
import { Assistant } from './pages/Assistant';
import { Login } from './pages/Login';
// ContentStudio, MarketingStudio, History and TraceView remain in the
// source tree (the drafts they produce are still served by the
// backend) but no longer have a route in the Sales Portal — they
// were folded into the Assistant page in the T43-S0 refactor.


const Shell: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  return (
    <>
      {/* The chat surface is exactly 100dvh: header (auto) + main (1fr).
          The Footer is a SIBLING of this block, so it always starts
          below the fold and only becomes reachable by scrolling the
          document — matching the approved design where the composer is
          the last thing visible above the fold. */}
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
      <Footer />
    </>
  );
};
                                                                                                                                                                                                                                                                                                                                         
const ALLOWED = ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] as const;

export const App: React.FC = () => {
  return (
    <I18nProvider>
      <AuthProvider>
        <Router>
          <Routes>
          {/* Public: only the login screen. */}
          <Route path="/login" element={<Login />} />

          {/* Authenticated root: land on the AI assistant dashboard. */}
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

          {/* Protected: internal staff tools. */}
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

          {/*
            /content, /marketing, /history have been folded into the
            assistant page (mode selector). Old URLs are preserved as
            redirects to the matching mode so saved links do not 404.
            Content Studio & Marketing drafts still live under the
            same backend collections; only the entry page moved.
          */}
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

          {/* Catch-all: bounce unknown URLs to /login (unauthenticated) or
              /assistant (authenticated). ProtectedRoute handles the auth
              check; the Navigate inside handles the post-auth target. */}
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
