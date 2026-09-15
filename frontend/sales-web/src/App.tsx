import React from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import { Header } from './components/Header';
import { Footer } from './components/Footer';
import { AIAssistantModal } from './components/AIAssistantModal';

// Pages
import { Home } from './pages/Home';
import { Catalog } from './pages/Catalog';
import { ProductDetail } from './pages/ProductDetail';
import { Assistant } from './pages/Assistant';
import { ProductLookup } from './pages/ProductLookup';
import { QuoteBuilder } from './pages/QuoteBuilder';

export const App: React.FC = () => {
  return (
    <Router>
      <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100 font-sans selection:bg-cyan-500 selection:text-slate-950">
        <Header />

        <main className="flex-1">
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/catalog" element={<Catalog />} />
            <Route path="/product/:id" element={<ProductDetail />} />
            <Route path="/lookup" element={<ProductLookup />} />
            <Route path="/quote" element={<QuoteBuilder />} />
            <Route path="/assistant" element={<Assistant />} />
          </Routes>
        </main>

        <Footer />

        <AIAssistantModal isOpen={false} onClose={() => undefined} />
      </div>
    </Router>
  );
};

export default App;
