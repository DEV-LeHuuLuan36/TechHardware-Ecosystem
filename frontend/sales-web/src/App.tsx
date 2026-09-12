import React, { useState } from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import { CartProvider } from './context/CartContext';
import { CompareProvider } from './context/CompareContext';
import { Header } from './components/Header';
import { Footer } from './components/Footer';
import { AIAssistantModal } from './components/AIAssistantModal';

// Pages
import { Home } from './pages/Home';
import { Catalog } from './pages/Catalog';
import { ProductDetail } from './pages/ProductDetail';
import { PCBuilder } from './pages/PCBuilder';
import { Compare } from './pages/Compare';
import { Cart } from './pages/Cart';
import { Checkout } from './pages/Checkout';

export const App: React.FC = () => {
  const [isAIOpen, setIsAIOpen] = useState(false);

  return (
    <CartProvider>
      <CompareProvider>
        <Router>
          <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100 font-sans selection:bg-cyan-500 selection:text-slate-950">
            <Header onOpenAI={() => setIsAIOpen(true)} />

            <main className="flex-1">
              <Routes>
                <Route path="/" element={<Home onOpenAI={() => setIsAIOpen(true)} />} />
                <Route path="/catalog" element={<Catalog />} />
                <Route path="/product/:id" element={<ProductDetail />} />
                <Route path="/builder" element={<PCBuilder onOpenAI={() => setIsAIOpen(true)} />} />
                <Route path="/compatibility" element={<PCBuilder onOpenAI={() => setIsAIOpen(true)} />} />
                <Route path="/compare" element={<Compare />} />
                <Route path="/cart" element={<Cart />} />
                <Route path="/checkout" element={<Checkout />} />
              </Routes>
            </main>

            <Footer />

            {/* Global AI Assistant Floating Modal */}
            <AIAssistantModal isOpen={isAIOpen} onClose={() => setIsAIOpen(false)} />
          </div>
        </Router>
      </CompareProvider>
    </CartProvider>
  );
};

export default App;
