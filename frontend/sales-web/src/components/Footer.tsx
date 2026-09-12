import React from 'react';
import { Link } from 'react-router-dom';
import { Cpu, ShieldCheck, Truck, RefreshCcw, Headphones, Heart } from 'lucide-react';

export const Footer: React.FC = () => {
  return (
    <footer className="bg-slate-950 text-slate-400 border-t border-slate-800 text-sm">
      {/* Value props banner */}
      <div className="border-b border-slate-900 bg-slate-900/50 py-8 px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto grid grid-cols-1 md:grid-cols-4 gap-6">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 shrink-0">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">100% Genuine Components</h4>
              <p className="text-xs text-slate-400">Direct from ASUS, Intel, AMD, Corsair</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400 shrink-0">
              <Truck className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">Express Safe Shipping</h4>
              <p className="text-xs text-slate-400">Shockproof protective packaging</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-center text-emerald-400 shrink-0">
              <RefreshCcw className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">30-Day Replacement</h4>
              <p className="text-xs text-slate-400">1-to-1 immediate hardware swap</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-purple-500/10 border border-purple-500/20 flex items-center justify-center text-purple-400 shrink-0">
              <Headphones className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">AI Hardware Advisory</h4>
              <p className="text-xs text-slate-400">24/7 Socket & TDP compatibility check</p>
            </div>
          </div>
        </div>
      </div>

      {/* Main footer navigation */}
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-12 grid grid-cols-1 md:grid-cols-4 gap-8">
        <div>
          <div className="flex items-center gap-2 mb-4">
            <div className="w-8 h-8 rounded bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center text-white">
              <Cpu className="w-5 h-5" />
            </div>
            <span className="text-lg font-bold text-white tracking-tight">
              Tech<span className="text-cyan-400">Hardware</span>
            </span>
          </div>
          <p className="text-xs text-slate-400 leading-relaxed mb-4">
            High-performance computer components, custom PC architecture, and AI-driven automated hardware compatibility validation.
          </p>
          <div className="text-xs text-slate-500">
            Engineered with FastAPI, MongoDB, React & Tailwind CSS.
          </div>
        </div>

        <div>
          <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">Hardware Categories</h5>
          <ul className="space-y-2 text-xs">
            <li><Link to="/catalog?category=cpu" className="hover:text-cyan-400 transition-colors">Processors (CPUs)</Link></li>
            <li><Link to="/catalog?category=gpu" className="hover:text-cyan-400 transition-colors">Graphics Cards (GPUs)</Link></li>
            <li><Link to="/catalog?category=motherboard" className="hover:text-cyan-400 transition-colors">Motherboards (AM5 / LGA1700)</Link></li>
            <li><Link to="/catalog?category=ram" className="hover:text-cyan-400 transition-colors">Memory (DDR5 / DDR4)</Link></li>
            <li><Link to="/catalog?category=storage" className="hover:text-cyan-400 transition-colors">NVMe PCIe 4.0/5.0 SSDs</Link></li>
            <li><Link to="/catalog?category=psu" className="hover:text-cyan-400 transition-colors">Power Supplies (ATX 3.0)</Link></li>
          </ul>
        </div>

        <div>
          <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">Tools & Services</h5>
          <ul className="space-y-2 text-xs">
            <li><Link to="/builder" className="text-blue-400 hover:text-blue-300 font-semibold transition-colors">PC Compatibility Builder</Link></li>
            <li><Link to="/compare" className="hover:text-cyan-400 transition-colors">Hardware Spec Comparison Matrix</Link></li>
            <li><Link to="/cart" className="hover:text-cyan-400 transition-colors">Shopping Cart & Fast Checkout</Link></li>
            <li><a href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer" className="hover:text-cyan-400 transition-colors">FastAPI Backend Documentation</a></li>
          </ul>
        </div>

        <div>
          <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">System Management</h5>
          <p className="text-xs text-slate-400 mb-3">
            Manage inventory, technical specifications, knowledge base matrix, and AI configurations via the unified Admin portal.
          </p>
          <a
            href="http://127.0.0.1:5174"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-medium transition-colors"
          >
            Go to Admin Dashboard →
          </a>
        </div>
      </div>

      <div className="border-t border-slate-900 py-6 px-4 text-center text-xs text-slate-500">
        <p>© {new Date().getFullYear()} TechHardware Platform. Unified Enterprise Architecture. All rights reserved.</p>
      </div>
    </footer>
  );
};
