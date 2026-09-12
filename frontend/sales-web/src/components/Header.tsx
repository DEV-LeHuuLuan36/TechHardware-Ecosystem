import React, { useState } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import { 
  Cpu, 
  ShoppingCart, 
  Scale, 
  Bot, 
  Search, 
  Menu, 
  X, 
  CheckCircle2, 
  Wrench,
  Sparkles
} from 'lucide-react';
import { useCart } from '../context/CartContext';
import { useCompare } from '../context/CompareContext';

interface HeaderProps {
  onOpenAI: () => void;
}

export const Header: React.FC<HeaderProps> = ({ onOpenAI }) => {
  const { totalItems } = useCart();
  const { compareList } = useCompare();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchTerm, setSearchTerm] = useState('');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (searchTerm.trim()) {
      navigate(`/catalog?q=${encodeURIComponent(searchTerm.trim())}`);
      setMobileMenuOpen(false);
    }
  };

  const isActive = (path: string) => location.pathname === path;

  return (
    <header className="sticky top-0 z-40 bg-slate-900/95 backdrop-blur-md border-b border-slate-800 text-slate-100">
      {/* Top micro banner */}
      <div className="bg-slate-950 px-4 py-1.5 text-xs text-slate-400 border-b border-slate-800/80">
        <div className="max-w-7xl mx-auto flex items-center justify-between">
          <div className="flex items-center gap-4">
            <span className="flex items-center gap-1 text-emerald-400">
              <CheckCircle2 className="w-3.5 h-3.5" /> 100% Genuine Hardware & 36-Month Warranty
            </span>
            <span className="hidden md:inline text-slate-500">|</span>
            <span className="hidden md:inline text-slate-400">
              Free Express Dispatch for PC Builds
            </span>
          </div>
          <div className="flex items-center gap-4">
            <a 
              href="http://127.0.0.1:5174" 
              target="_blank" 
              rel="noreferrer"
              className="text-cyan-400 hover:text-cyan-300 font-medium transition-colors"
            >
              Admin Portal →
            </a>
          </div>
        </div>
      </div>

      {/* Main Navbar */}
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between h-16 gap-4">
          {/* Logo */}
          <Link to="/" className="flex items-center gap-2.5 group">
            <div className="w-10 h-10 rounded-lg bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center shadow-lg shadow-blue-500/20 group-hover:scale-105 transition-transform">
              <Cpu className="w-6 h-6 text-white" />
            </div>
            <div>
              <span className="text-xl font-bold tracking-tight text-white flex items-center gap-1">
                Tech<span className="text-cyan-400">Hardware</span>
              </span>
              <span className="block text-[10px] uppercase tracking-wider text-slate-400 font-semibold -mt-1">
                PC Components & Ecosystem
              </span>
            </div>
          </Link>

          {/* Search Bar */}
          <form onSubmit={handleSearch} className="hidden md:flex flex-1 max-w-md mx-4">
            <div className="relative w-full">
              <input
                type="text"
                placeholder="Search CPUs, GPUs, Motherboards, RAM..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                className="w-full pl-10 pr-4 py-2 bg-slate-800/90 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
              />
              <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-3" />
            </div>
          </form>

          {/* Navigation links (Desktop) */}
          <nav className="hidden lg:flex items-center gap-6 text-sm font-medium text-slate-300">
            <Link 
              to="/catalog" 
              className={`hover:text-cyan-400 transition-colors ${isActive('/catalog') ? 'text-cyan-400 font-semibold' : ''}`}
            >
              Components Catalog
            </Link>

            <Link 
              to="/builder" 
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-blue-500/30 bg-blue-500/10 hover:bg-blue-500/20 text-blue-300 hover:text-white transition-all ${isActive('/builder') ? 'ring-2 ring-blue-500 bg-blue-500/30 text-white' : ''}`}
            >
              <Wrench className="w-4 h-4 text-blue-400" />
              PC Builder
              <span className="text-[10px] bg-blue-600 text-white px-1.5 py-0.2 rounded font-bold">LIVE CHECK</span>
            </Link>

            <Link 
              to="/compare" 
              className={`flex items-center gap-1.5 hover:text-cyan-400 transition-colors relative ${isActive('/compare') ? 'text-cyan-400 font-semibold' : ''}`}
            >
              <Scale className="w-4 h-4" />
              Compare
              {compareList.length > 0 && (
                <span className="bg-cyan-500 text-slate-950 text-xs px-1.5 py-0.5 rounded-full font-bold">
                  {compareList.length}
                </span>
              )}
            </Link>
          </nav>

          {/* Action buttons */}
          <div className="flex items-center gap-3">
            {/* AI Hardware Assistant Button */}
            <button
              onClick={onOpenAI}
              type="button"
              className="flex items-center gap-2 px-3 py-2 rounded-lg bg-gradient-to-r from-blue-600 to-cyan-600 hover:from-blue-500 hover:to-cyan-500 text-white text-xs font-semibold shadow-md shadow-blue-500/25 hover:shadow-blue-500/40 transition-all transform hover:-translate-y-0.5 cursor-pointer"
            >
              <Sparkles className="w-3.5 h-3.5 animate-pulse text-cyan-200" />
              <span className="hidden sm:inline">AI Hardware Advisor</span>
              <span className="sm:hidden">AI</span>
            </button>

            {/* Cart Icon */}
            <Link
              to="/cart"
              className="relative p-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 hover:text-white transition-colors"
              title="View Cart"
            >
              <ShoppingCart className="w-5 h-5" />
              {totalItems > 0 && (
                <span className="absolute -top-1.5 -right-1.5 bg-blue-600 text-white text-xs font-bold rounded-full w-5 h-5 flex items-center justify-center shadow-md">
                  {totalItems}
                </span>
              )}
            </Link>

            {/* Mobile menu trigger */}
            <button
              onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
              className="lg:hidden p-2 rounded-lg bg-slate-800 text-slate-300 hover:text-white"
            >
              {mobileMenuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
            </button>
          </div>
        </div>

        {/* Mobile Search bar */}
        <div className="md:hidden pb-3 pt-1">
          <form onSubmit={handleSearch} className="w-full">
            <div className="relative w-full">
              <input
                type="text"
                placeholder="Search hardware..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                className="w-full pl-9 pr-4 py-1.5 bg-slate-800 border border-slate-700 rounded-lg text-xs text-slate-100 placeholder-slate-400 focus:outline-none"
              />
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" />
            </div>
          </form>
        </div>
      </div>

      {/* Mobile Menu Dropdown */}
      {mobileMenuOpen && (
        <div className="lg:hidden bg-slate-900 border-b border-slate-800 px-4 py-3 space-y-2">
          <Link
            to="/catalog"
            onClick={() => setMobileMenuOpen(false)}
            className="block py-2 text-slate-200 hover:text-cyan-400 font-medium text-sm"
          >
            Components Catalog
          </Link>
          <Link
            to="/builder"
            onClick={() => setMobileMenuOpen(false)}
            className="flex items-center justify-between py-2 text-blue-300 hover:text-blue-200 font-medium text-sm"
          >
            <span className="flex items-center gap-2">
              <Wrench className="w-4 h-4" /> PC Builder & Compatibility Check
            </span>
            <span className="bg-blue-600 text-white text-[10px] px-1.5 py-0.5 rounded font-bold">HOT</span>
          </Link>
          <Link
            to="/compare"
            onClick={() => setMobileMenuOpen(false)}
            className="flex items-center justify-between py-2 text-slate-200 hover:text-cyan-400 font-medium text-sm"
          >
            <span className="flex items-center gap-2">
              <Scale className="w-4 h-4" /> Compare Products
            </span>
            {compareList.length > 0 && (
              <span className="bg-cyan-500 text-slate-950 text-xs px-2 py-0.5 rounded-full font-bold">
                {compareList.length}
              </span>
            )}
          </Link>
          <div className="pt-2 border-t border-slate-800">
            <a
              href="http://127.0.0.1:5174"
              target="_blank"
              rel="noreferrer"
              className="block py-2 text-cyan-400 text-sm font-semibold"
            >
              Open Admin Dashboard →
            </a>
          </div>
        </div>
      )}
    </header>
  );
};
