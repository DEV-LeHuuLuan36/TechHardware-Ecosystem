import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { 
  Wrench, 
  Bot, 
  Cpu, 
  HardDrive, 
  Layers, 
  Zap, 
  ChevronRight, 
  ShieldCheck, 
  ArrowRight,
  Sparkles,
  CheckCircle2,
  Box
} from 'lucide-react';
import { productsAPI, categoriesAPI } from '../services/api';
import { Product, Category } from '../types';
import { ProductCard } from '../components/ProductCard';

interface HomeProps {
  onOpenAI: () => void;
}

export const Home: React.FC<HomeProps> = ({ onOpenAI }) => {
  const [featuredProducts, setFeaturedProducts] = useState<Product[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchData = async () => {
      try {
        const [prodRes, catRes] = await Promise.all([
          productsAPI.getAll({ is_featured: true, page_size: 8 }),
          categoriesAPI.getAll()
        ]);
        setFeaturedProducts(prodRes.data.items || []);
        setCategories(catRes.data || []);
      } catch (err) {
        console.error('Failed to load homepage data', err);
      } finally {
        setLoading(false);
      }
    };
    fetchData();
  }, []);

  return (
    <div className="space-y-16 pb-16">
      {/* Hero Section */}
      <section className="relative overflow-hidden bg-gradient-to-b from-slate-900 via-slate-900/90 to-slate-950 border-b border-slate-800 py-16 lg:py-24">
        {/* Glow ambient background circles */}
        <div className="absolute top-1/4 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[600px] h-[350px] bg-blue-600/15 blur-[120px] rounded-full pointer-events-none" />
        <div className="absolute top-1/3 right-10 w-[400px] h-[250px] bg-cyan-500/10 blur-[100px] rounded-full pointer-events-none" />

        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 relative z-10">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-12 items-center">
            {/* Left Content */}
            <div className="lg:col-span-7 space-y-6 text-center lg:text-left">
              <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
                <Sparkles className="w-3.5 h-3.5 text-cyan-400" />
                <span>Next-Gen Computer Hardware & Custom PC Configurator</span>
              </div>

              <h1 className="text-4xl sm:text-5xl lg:text-6xl font-extrabold text-white tracking-tight leading-tight">
                Build Your Rig With{' '}
                <span className="bg-clip-text text-transparent bg-gradient-to-r from-blue-400 via-cyan-400 to-teal-300">
                  Zero Compatibility Errors
                </span>
              </h1>

              <p className="text-base sm:text-lg text-slate-300 max-w-2xl mx-auto lg:mx-0 leading-relaxed font-normal">
                Select your CPU, Motherboard, GPU and RAM with real-time socket matching, DDR4/DDR5 validation, and automated TDP power calculation.
              </p>

              {/* Action CTAs */}
              <div className="flex flex-wrap items-center justify-center lg:justify-start gap-4 pt-2">
                <Link
                  to="/builder"
                  className="flex items-center gap-2 px-6 py-3.5 bg-blue-600 hover:bg-blue-500 text-white font-semibold rounded-xl shadow-lg shadow-blue-500/25 hover:shadow-blue-500/40 transition-all transform hover:-translate-y-0.5"
                >
                  <Wrench className="w-4 h-4" />
                  Launch PC Builder
                  <ArrowRight className="w-4 h-4 ml-1" />
                </Link>

                <Link
                  to="/catalog"
                  className="flex items-center gap-2 px-6 py-3.5 bg-slate-800 hover:bg-slate-700 text-slate-100 font-semibold rounded-xl border border-slate-700 transition-all"
                >
                  Explore Catalog
                </Link>

                <button
                  onClick={onOpenAI}
                  type="button"
                  className="flex items-center gap-2 px-5 py-3.5 bg-gradient-to-r from-cyan-600/20 to-blue-600/20 hover:from-cyan-600/30 hover:to-blue-600/30 text-cyan-300 border border-cyan-500/40 font-semibold rounded-xl transition-all cursor-pointer"
                >
                  <Bot className="w-4 h-4 text-cyan-400" />
                  Ask AI Advisor
                </button>
              </div>

              {/* Trust micro metrics */}
              <div className="pt-4 flex flex-wrap items-center justify-center lg:justify-start gap-6 text-xs text-slate-400">
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" /> Real-time Socket Match
                </span>
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" /> Dynamic TDP Wattage
                </span>
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" /> 36-Month Warranty
                </span>
              </div>
            </div>

            {/* Right Interactive Visual Card */}
            <div className="lg:col-span-5 flex justify-center">
              <div className="w-full max-w-md bg-slate-900/90 border border-slate-800 p-6 rounded-2xl shadow-2xl backdrop-blur-md space-y-4">
                <div className="flex items-center justify-between pb-3 border-b border-slate-800">
                  <div className="flex items-center gap-2">
                    <Wrench className="w-5 h-5 text-blue-400" />
                    <span className="font-bold text-slate-100 text-sm">Automated Compatibility Engine</span>
                  </div>
                  <span className="bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 text-[10px] font-bold px-2 py-0.5 rounded-full">
                    ACTIVE
                  </span>
                </div>

                <div className="space-y-3 text-xs">
                  <div className="p-3 rounded-lg bg-slate-950 border border-slate-800/80 flex items-center justify-between">
                    <div>
                      <div className="text-[10px] text-slate-400 uppercase font-semibold">Processor Socket</div>
                      <div className="font-semibold text-slate-200">AMD Ryzen 7 7800X3D (AM5)</div>
                    </div>
                    <span className="text-emerald-400 font-bold text-[10px]">AM5</span>
                  </div>

                  <div className="p-3 rounded-lg bg-slate-950 border border-slate-800/80 flex items-center justify-between">
                    <div>
                      <div className="text-[10px] text-slate-400 uppercase font-semibold">Motherboard Socket</div>
                      <div className="font-semibold text-slate-200">ASUS ROG STRIX B650E-F</div>
                    </div>
                    <span className="text-emerald-400 font-bold text-[10px]">AM5 MATCHED</span>
                  </div>

                  <div className="p-3 rounded-lg bg-slate-950 border border-slate-800/80 flex items-center justify-between">
                    <div>
                      <div className="text-[10px] text-slate-400 uppercase font-semibold">Memory Standard</div>
                      <div className="font-semibold text-slate-200">Corsair Vengeance 32GB (2x16GB)</div>
                    </div>
                    <span className="text-cyan-400 font-bold text-[10px]">DDR5 MATCHED</span>
                  </div>

                  <div className="p-3 rounded-lg bg-slate-950 border border-slate-800/80 flex items-center justify-between">
                    <div>
                      <div className="text-[10px] text-slate-400 uppercase font-semibold">TDP & Power Sizing</div>
                      <div className="font-semibold text-slate-200">Estimated Total: 470W</div>
                    </div>
                    <span className="text-purple-400 font-bold text-[10px]">PSU 750W+ RECOMMENDED</span>
                  </div>
                </div>

                <Link
                  to="/builder"
                  className="block w-full py-2.5 bg-gradient-to-r from-blue-600 to-cyan-600 hover:from-blue-500 hover:to-cyan-500 text-white text-center text-xs font-bold rounded-lg shadow transition-all"
                >
                  Configure Your Custom PC Now →
                </Link>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Hardware Categories Grid */}
      <section className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between mb-8">
          <div>
            <h2 className="text-2xl font-bold text-white tracking-tight">Hardware Categories</h2>
            <p className="text-sm text-slate-400">Precision computer components curated by engineers</p>
          </div>
          <Link
            to="/catalog"
            className="flex items-center gap-1 text-sm font-semibold text-cyan-400 hover:text-cyan-300 transition-colors"
          >
            All Categories <ChevronRight className="w-4 h-4" />
          </Link>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-4">
          {categories.map((cat) => (
            <Link
              key={cat.id}
              to={`/catalog?category=${cat.slug}`}
              className="group p-5 bg-slate-900 border border-slate-800 hover:border-cyan-500/50 rounded-xl flex items-center gap-4 transition-all hover:shadow-lg hover:shadow-cyan-500/5"
            >
              <div className="w-12 h-12 rounded-lg bg-slate-800 group-hover:bg-cyan-500/20 text-slate-300 group-hover:text-cyan-400 flex items-center justify-center transition-colors">
                {cat.slug === 'cpu' && <Cpu className="w-6 h-6" />}
                {cat.slug === 'gpu' && <Layers className="w-6 h-6" />}
                {cat.slug === 'storage' && <HardDrive className="w-6 h-6" />}
                {cat.slug === 'psu' && <Zap className="w-6 h-6" />}
                {cat.slug === 'case' && <Box className="w-6 h-6" />}
                {cat.slug !== 'cpu' && cat.slug !== 'gpu' && cat.slug !== 'storage' && cat.slug !== 'psu' && cat.slug !== 'case' && (
                  <Cpu className="w-6 h-6" />
                )}
              </div>
              <div>
                <h3 className="text-sm font-bold text-slate-100 group-hover:text-cyan-300 transition-colors">
                  {cat.name}
                </h3>
                <span className="text-xs text-slate-400">
                  {cat.product_count !== undefined ? `${cat.product_count} Products` : 'Browse →'}
                </span>
              </div>
            </Link>
          ))}
        </div>
      </section>

      {/* Featured Hardware Section */}
      <section className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between mb-8">
          <div>
            <div className="flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-cyan-400 animate-ping" />
              <h2 className="text-2xl font-bold text-white tracking-tight">Featured Components</h2>
            </div>
            <p className="text-sm text-slate-400">Top performance hardware with verified compatibility</p>
          </div>
          <Link
            to="/catalog"
            className="flex items-center gap-1 text-sm font-semibold text-cyan-400 hover:text-cyan-300 transition-colors"
          >
            View All Components <ChevronRight className="w-4 h-4" />
          </Link>
        </div>

        {loading ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6">
            {[...Array(4)].map((_, i) => (
              <div key={i} className="h-80 bg-slate-900 border border-slate-800 rounded-xl animate-pulse" />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6">
            {featuredProducts.map((product) => (
              <ProductCard key={product.id} product={product} />
            ))}
          </div>
        )}
      </section>

      {/* PC Builder Feature Highlight Banner */}
      <section className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="relative overflow-hidden rounded-2xl bg-gradient-to-r from-blue-950 via-slate-900 to-cyan-950 border border-blue-500/30 p-8 sm:p-12 shadow-2xl">
          <div className="relative z-10 max-w-2xl space-y-4">
            <span className="text-xs font-bold uppercase tracking-wider text-cyan-400 bg-cyan-500/10 px-3 py-1 rounded-full border border-cyan-500/20">
              Interactive Hardware Configurator
            </span>
            <h2 className="text-3xl sm:text-4xl font-extrabold text-white tracking-tight">
              Test Compatibility Before You Buy
            </h2>
            <p className="text-sm sm:text-base text-slate-300 leading-relaxed">
              Don't risk purchasing incompatible motherboards and processors. Our intelligent compatibility system checks socket types (AM5, AM4, LGA1700), DDR memory speeds, cooler clearances, and power budget live.
            </p>
            <div className="pt-2">
              <Link
                to="/builder"
                className="inline-flex items-center gap-2 px-6 py-3 bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-bold rounded-xl shadow-lg transition-all"
              >
                <Wrench className="w-4 h-4" /> Start Custom Build
              </Link>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
};
