import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Smartphone,
  Bot,
  Tablet,
  Laptop,
  Watch,
  Headphones,
  Package,
  ChevronRight,
  Sparkles,
  CheckCircle2,
} from 'lucide-react';
import { productsAPI, categoriesAPI } from '../services/api';
import { Product, Category } from '../types';
import { ProductCard } from '../components/ProductCard';

export const Home: React.FC = () => {
  const [featuredProducts, setFeaturedProducts] = useState<Product[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchData = async () => {
      try {
        const [prodRes, catRes] = await Promise.all([
          productsAPI.getAll({ is_featured: true, page_size: 8 }),
          categoriesAPI.getAll(),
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

  const categoryIcon = (slug: string) => {
    switch (slug) {
      case 'phone': return <Smartphone className="w-6 h-6" />;
      case 'tablet': return <Tablet className="w-6 h-6" />;
      case 'laptop': return <Laptop className="w-6 h-6" />;
      case 'watch': return <Watch className="w-6 h-6" />;
      case 'earphone': return <Headphones className="w-6 h-6" />;
      case 'accessory': return <Package className="w-6 h-6" />;
      default: return <Smartphone className="w-6 h-6" />;
    }
  };

  return (
    <div className="space-y-16 pb-16">
      <section className="relative overflow-hidden bg-gradient-to-b from-slate-900 via-slate-900/90 to-slate-950 border-b border-slate-800 py-16 lg:py-24">
        <div className="absolute top-1/4 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[600px] h-[350px] bg-blue-600/15 blur-[120px] rounded-full pointer-events-none" />
        <div className="absolute top-1/3 right-10 w-[400px] h-[250px] bg-cyan-500/10 blur-[100px] rounded-full pointer-events-none" />

        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 relative z-10">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-12 items-center">
            <div className="lg:col-span-7 space-y-6 text-center lg:text-left">
              <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
                <Sparkles className="w-3.5 h-3.5 text-cyan-400" />
                <span>Thiết bị công nghệ nguyên bộ — chính hãng, có bảo hành</span>
              </div>

              <h1 className="text-4xl sm:text-5xl lg:text-6xl font-extrabold text-white tracking-tight leading-tight">
                Tư vấn & báo giá{' '}
                <span className="bg-clip-text text-transparent bg-gradient-to-r from-blue-400 via-cyan-400 to-teal-300">
                  đơn doanh nghiệp
                </span>
              </h1>

              <p className="text-base sm:text-lg text-slate-300 max-w-2xl mx-auto lg:mx-0 leading-relaxed font-normal">
                Điện thoại, laptop, đồng hồ, tai nghe, phụ kiện. Hỗ trợ báo giá sỉ,
                tra cứu biến thể, tư vấn phụ kiện tương thích và bảo hành.
              </p>

              <div className="flex flex-wrap items-center justify-center lg:justify-start gap-4 pt-2">
                <Link
                  to="/catalog"
                  className="flex items-center gap-2 px-6 py-3.5 bg-blue-600 hover:bg-blue-500 text-white font-semibold rounded-xl shadow-lg shadow-blue-500/25 hover:shadow-blue-500/40 transition-all transform hover:-translate-y-0.5"
                >
                  Xem catalogue
                  <ChevronRight className="w-4 h-4 ml-1" />
                </Link>

                <Link
                  to="/quote"
                  className="flex items-center gap-2 px-6 py-3.5 bg-slate-800 hover:bg-slate-700 text-slate-100 font-semibold rounded-xl border border-slate-700 transition-all"
                >
                  Soạn báo giá sỉ
                </Link>

                <Link
                  to="/assistant"
                  className="flex items-center gap-2 px-5 py-3.5 bg-gradient-to-r from-cyan-600/20 to-blue-600/20 hover:from-cyan-600/30 hover:to-blue-600/30 text-cyan-300 border border-cyan-500/40 font-semibold rounded-xl transition-all"
                >
                  <Bot className="w-4 h-4 text-cyan-400" />
                  Hỏi trợ lý AI
                </Link>
              </div>

              <div className="pt-4 flex flex-wrap items-center justify-center lg:justify-start gap-6 text-xs text-slate-400">
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" /> Chính hãng 100%
                </span>
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" /> Chiết khấu theo bậc
                </span>
                <span className="flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" /> Bảo hành đến 24 tháng
                </span>
              </div>
            </div>

            <div className="lg:col-span-5 flex justify-center">
              <div className="w-full max-w-md bg-slate-900/90 border border-slate-800 p-6 rounded-2xl shadow-2xl backdrop-blur-md space-y-4">
                <div className="flex items-center justify-between pb-3 border-b border-slate-800">
                  <div className="flex items-center gap-2">
                    <Bot className="w-5 h-5 text-cyan-400" />
                    <span className="font-bold text-slate-100 text-sm">Trợ lý AI có căn cứ</span>
                  </div>
                  <span className="bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 text-[10px] font-bold px-2 py-0.5 rounded-full">
                    ACTIVE
                  </span>
                </div>

                <div className="space-y-3 text-xs">
                  <div className="p-3 rounded-lg bg-slate-950 border border-slate-800/80">
                    <div className="text-[10px] text-slate-400 uppercase font-semibold">Câu hỏi mẫu</div>
                    <div className="font-semibold text-slate-200">"Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB, có ốp chính hãng kèm không?"</div>
                  </div>
                  <div className="p-3 rounded-lg bg-slate-950 border border-slate-800/80 flex items-center justify-between">
                    <div>
                      <div className="text-[10px] text-slate-400 uppercase font-semibold">Rule Engine</div>
                      <div className="font-semibold text-emerald-400">CK 9% — bậc 20–49</div>
                    </div>
                    <span className="text-emerald-400 font-bold text-[10px]">ĐÃ TÍNH</span>
                  </div>
                  <div className="p-3 rounded-lg bg-slate-950 border border-slate-800/80 flex items-center justify-between">
                    <div>
                      <div className="text-[10px] text-slate-400 uppercase font-semibold">Bảo hành</div>
                      <div className="font-semibold text-slate-200">12 tháng ChinhHang</div>
                    </div>
                    <span className="text-cyan-400 font-bold text-[10px]">CHÍNH HÃNG</span>
                  </div>
                  <div className="p-3 rounded-lg bg-slate-950 border border-slate-800/80 flex items-center justify-between">
                    <div>
                      <div className="text-[10px] text-slate-400 uppercase font-semibold">Thành tiền 30 máy</div>
                      <div className="font-semibold text-cyan-400">819.000.000đ</div>
                    </div>
                    <span className="text-cyan-400 font-bold text-[10px]">FULL PRICING</span>
                  </div>
                </div>

                <Link
                  to="/quote"
                  className="block w-full py-2.5 bg-gradient-to-r from-blue-600 to-cyan-600 hover:from-blue-500 hover:to-cyan-500 text-white text-center text-xs font-bold rounded-lg shadow transition-all"
                >
                  Soạn báo giá →
                </Link>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between mb-8">
          <div>
            <h2 className="text-2xl font-bold text-white tracking-tight">Danh mục sản phẩm</h2>
            <p className="text-sm text-slate-400">Khám phá các nhóm thiết bị công nghệ nguyên bộ</p>
          </div>
          <Link to="/catalog" className="flex items-center gap-1 text-sm font-semibold text-cyan-400 hover:text-cyan-300 transition-colors">
            Tất cả <ChevronRight className="w-4 h-4" />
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
                {categoryIcon(cat.slug)}
              </div>
              <div>
                <h3 className="text-sm font-bold text-slate-100 group-hover:text-cyan-300 transition-colors">
                  {cat.name}
                </h3>
                <span className="text-xs text-slate-400">
                  {cat.product_count !== undefined ? `${cat.product_count} sản phẩm` : 'Xem →'}
                </span>
              </div>
            </Link>
          ))}
        </div>
      </section>

      <section className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between mb-8">
          <div>
            <div className="flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-cyan-400 animate-ping" />
              <h2 className="text-2xl font-bold text-white tracking-tight">Sản phẩm nổi bật</h2>
            </div>
            <p className="text-sm text-slate-400">Đang được quan tâm nhiều nhất</p>
          </div>
          <Link to="/catalog" className="flex items-center gap-1 text-sm font-semibold text-cyan-400 hover:text-cyan-300 transition-colors">
            Tất cả <ChevronRight className="w-4 h-4" />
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
    </div>
  );
};
