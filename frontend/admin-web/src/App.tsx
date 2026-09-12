import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { AdminLayout } from './components/AdminLayout';

// Pages
import { Login } from './pages/Login';
import { Dashboard } from './pages/Dashboard';
import { Products } from './pages/Products';
import { Categories } from './pages/Categories';
import { Compatibility } from './pages/Compatibility';
import { Pricing } from './pages/Pricing';
import { Warranty } from './pages/Warranty';
import { Orders } from './pages/Orders';
import { Knowledge } from './pages/Knowledge';
import { Documents } from './pages/Documents';
import { AISettings } from './pages/AISettings';
import { Users } from './pages/Users';

export const App: React.FC = () => {
  return (
    <Router>
      <Routes>
        <Route path="/login" element={<Login />} />

        <Route
          path="/dashboard"
          element={
            <AdminLayout>
              <Dashboard />
            </AdminLayout>
          }
        />

        <Route
          path="/products"
          element={
            <AdminLayout>
              <Products />
            </AdminLayout>
          }
        />

        <Route
          path="/categories"
          element={
            <AdminLayout>
              <Categories />
            </AdminLayout>
          }
        />

        <Route
          path="/compatibility"
          element={
            <AdminLayout>
              <Compatibility />
            </AdminLayout>
          }
        />

        <Route
          path="/pricing"
          element={
            <AdminLayout>
              <Pricing />
            </AdminLayout>
          }
        />

        <Route
          path="/warranty"
          element={
            <AdminLayout>
              <Warranty />
            </AdminLayout>
          }
        />

        <Route
          path="/orders"
          element={
            <AdminLayout>
              <Orders />
            </AdminLayout>
          }
        />

        <Route
          path="/knowledge"
          element={
            <AdminLayout>
              <Knowledge />
            </AdminLayout>
          }
        />

        <Route
          path="/documents"
          element={
            <AdminLayout>
              <Documents />
            </AdminLayout>
          }
        />

        <Route
          path="/ai-settings"
          element={
            <AdminLayout>
              <AISettings />
            </AdminLayout>
          }
        />

        <Route
          path="/users"
          element={
            <AdminLayout>
              <Users />
            </AdminLayout>
          }
        />

        {/* Fallback */}
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </Router>
  );
};

export default App;
