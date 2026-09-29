import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { Header } from './components/Header';
import { Footer } from './components/Footer';
import { AIAssistantModal } from './components/AIAssistantModal';
import { AuthProvider } from './context/AuthContext';
import { I18nProvider } from './context/I18nContext';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ErrorBoundary } from './components/ErrorBoundary';

// Pages
import { Assistant } from './pages/Assistant';
import { ProductLookup } from './pages/ProductLookup';
import { QuoteBuilder } from './pages/QuoteBuilder';
import { Login } from './pages/Login';
import { ContentStudio } from './pages/ContentStudio';
import { MarketingStudio } from './pages/MarketingStudio';
import { History } from './pages/History';
import { TraceView } from './pages/TraceView';

/**
 * Shell — wraps protected pages with Header/Footer + the (currently closed)
 * AI assistant modal slot. The page slot is wrapped in an ErrorBoundary so
 * a render-time exception in any single page no longer blanks out the
 * whole screen: header/footer stay visible and the page area shows a
 * localized error + reload button.
 */
const Shell: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <>
    <Header />
    <main className="flex-1">
      <ErrorBoundary>{children}</ErrorBoundary>
    </main>
    <Footer />
    <AIAssistantModal isOpen={false} onClose={() => undefined} />
  </>
);

/**
 * Sales Portal — internal portal only. There is NO public surface: every
 * route except /login is gated by ProtectedRoute. Customers DO NOT see this
 * portal at all; they talk to Sales instead.
 *
 * Roles allowed inside: SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN.
 * (External visitors get bounced to /login.)
 */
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
          <Route
            path="/lookup"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <ProductLookup />
                </Shell>
              </ProtectedRoute>
            }
          />
          <Route
            path="/quote"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <QuoteBuilder />
                </Shell>
              </ProtectedRoute>
            }
          />
          <Route
            path="/content"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <ContentStudio />
                </Shell>
              </ProtectedRoute>
            }
          />

          {/* T4.3 — marketing studio with BR-09 spec validation. */}
          <Route
            path="/marketing"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <MarketingStudio />
                </Shell>
              </ProtectedRoute>
            }
          />

          {/* T5.1 — history list (UC-L01) */}
          <Route
            path="/history"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <History />
                </Shell>
              </ProtectedRoute>
            }
          />

          {/* T5.1 — trace view (UC-L02). RBAC enforced server-side; the
              page renders an inline error if the user's role is not
              SALES_MANAGER or SYSTEM_ADMIN. */}
          <Route
            path="/history/:messageId"
            element={
              <ProtectedRoute allowedRoles={[...ALLOWED]}>
                <Shell>
                  <TraceView />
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
