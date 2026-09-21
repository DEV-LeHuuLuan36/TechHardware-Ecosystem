import React from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import { Header } from './components/Header';
import { Footer } from './components/Footer';
import { AIAssistantModal } from './components/AIAssistantModal';
import { AuthProvider } from './context/AuthContext';
import { ProtectedRoute } from './components/ProtectedRoute';

// Pages
import { Home } from './pages/Home';
import { Catalog } from './pages/Catalog';
import { ProductDetail } from './pages/ProductDetail';
import { Assistant } from './pages/Assistant';
import { ProductLookup } from './pages/ProductLookup';
import { QuoteBuilder } from './pages/QuoteBuilder';
import { Login } from './pages/Login';

/**
 * Shell — wraps protected pages with Header/Footer.
 * Public pages (home, catalog, product detail) get Header/Footer too.
 * Login page does not.
 */
const Shell: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <>
    <Header />
    <main className="flex-1">{children}</main>
    <Footer />
    <AIAssistantModal isOpen={false} onClose={() => undefined} />
  </>
);

export const App: React.FC = () => {
  return (
    <AuthProvider>
      <Router>
        <Routes>
          {/* Public routes — no auth required, no Header on /login */}
          <Route path="/login" element={<Login />} />

          {/* Protected routes — require authentication + SALES role */}
          <Route
            path="/assistant"
            element={
              <ProtectedRoute allowedRoles={['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN']}>
                <Shell>
                  <Assistant />
                </Shell>
              </ProtectedRoute>
            }
          />
          <Route
            path="/lookup"
            element={
              <ProtectedRoute allowedRoles={['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN']}>
                <Shell>
                  <ProductLookup />
                </Shell>
              </ProtectedRoute>
            }
          />
          <Route
            path="/quote"
            element={
              <ProtectedRoute allowedRoles={['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN']}>
                <Shell>
                  <QuoteBuilder />
                </Shell>
              </ProtectedRoute>
            }
          />

          {/* Public routes */}
          <Route
            path="/"
            element={
              <Shell>
                <Home />
              </Shell>
            }
          />
          <Route
            path="/catalog"
            element={
              <Shell>
                <Catalog />
              </Shell>
            }
          />
          <Route
            path="/product/:id"
            element={
              <Shell>
                <ProductDetail />
              </Shell>
            }
          />
        </Routes>
      </Router>
    </AuthProvider>
  );
};

export default App;
