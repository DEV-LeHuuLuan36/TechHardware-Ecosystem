import React from 'react';
import { Link } from 'react-router-dom';
import {
  Smartphone,
  ShieldCheck,
  Truck,
  RefreshCcw,
  Bot,
  Heart,
} from 'lucide-react';

export const Footer: React.FC = () => {
  return (
    <footer className="bg-slate-950 text-slate-400 border-t border-slate-800 text-sm">
      <div className="border-b border-slate-900 bg-slate-900/50 py-8 px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto grid grid-cols-1 md:grid-cols-4 gap-6">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 shrink-0">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">100% Chính hãng</h4>
              <p className="text-xs text-slate-400">Từ Apple, Samsung, Xiaomi, OPPO...</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400 shrink-0">
              <Truck className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">Giao hàng nhanh</h4>
              <p className="text-xs text-slate-400">Đóng gói cẩn thận cho thiết bị điện tử</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-center text-emerald-400 shrink-0">
              <RefreshCcw className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">Đổi trả 30 ngày</h4>
              <p className="text-xs text-slate-400">1 đổi 1 nếu lỗi nhà sản xuất</p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-purple-500/10 border border-purple-500/20 flex items-center justify-center text-purple-400 shrink-0">
              <Bot className="w-5 h-5" />
            </div>
            <div>
              <h4 className="font-semibold text-slate-200 text-sm">Trợ lý AI có căn cứ</h4>
              <p className="text-xs text-slate-400">Tư vấn phụ kiện & báo giá sỉ 24/7</p>
            </div>
          </div>
        </div>
      </div>

      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-12 grid grid-cols-1 md:grid-cols-4 gap-8">
        <div>
          <div className="flex items-center gap-2 mb-4">
            <div className="w-8 h-8 rounded bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center text-white">
              <Smartphone className="w-5 h-5" />
            </div>
            <span className="text-lg font-bold text-white tracking-tight">
              Tech<span className="text-cyan-400">Store</span>
            </span>
          </div>
          <p className="text-xs text-slate-400 leading-relaxed mb-4">
            Thiết bị công nghệ nguyên bộ — điện thoại, laptop, đồng hồ, tai nghe, phụ kiện.
            Tư vấn có căn cứ bằng Rule Engine.
          </p>
          <div className="text-xs text-slate-500">
            FastAPI · MongoDB · React · Tailwind · Ollama
          </div>
        </div>

        <div>
          <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">Danh mục</h5>
          <ul className="space-y-2 text-xs">
            <li><Link to="/lookup?category=phone" className="hover:text-cyan-400 transition-colors">Điện thoại</Link></li>
            <li><Link to="/lookup?category=tablet" className="hover:text-cyan-400 transition-colors">Máy tính bảng</Link></li>
            <li><Link to="/lookup?category=laptop" className="hover:text-cyan-400 transition-colors">Laptop</Link></li>
            <li><Link to="/lookup?category=watch" className="hover:text-cyan-400 transition-colors">Đồng hồ thông minh</Link></li>
            <li><Link to="/lookup?category=earphone" className="hover:text-cyan-400 transition-colors">Tai nghe</Link></li>
            <li><Link to="/lookup?category=accessory" className="hover:text-cyan-400 transition-colors">Phụ kiện</Link></li>
          </ul>
        </div>

        <div>
          <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">Công cụ Sales</h5>
          <ul className="space-y-2 text-xs">
            <li><Link to="/assistant" className="text-blue-400 hover:text-blue-300 font-semibold transition-colors">Trợ lý AI</Link></li>
            <li><Link to="/lookup" className="hover:text-cyan-400 transition-colors">Tra cứu sản phẩm</Link></li>
            <li><Link to="/quote" className="hover:text-cyan-400 transition-colors">Báo giá số lượng lớn</Link></li>
            <li><Link to="/content" className="hover:text-cyan-400 transition-colors">Soạn nội dung</Link></li>
            <li><a href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer" className="hover:text-cyan-400 transition-colors">Tài liệu Backend</a></li>
          </ul>
        </div>

        <div>
          <h5 className="font-semibold text-slate-200 mb-3 text-xs uppercase tracking-wider">Quản trị</h5>
          <p className="text-xs text-slate-400 mb-3">
            Quản lý kho, thông số, kho tri thức và cấu hình AI trên cổng Admin.
          </p>
          <a
            href="http://127.0.0.1:5174"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-medium transition-colors"
          >
            Admin Dashboard →
          </a>
        </div>
      </div>

      <div className="border-t border-slate-900 py-6 px-4 text-center text-xs text-slate-500">
        <p>© {new Date().getFullYear()} TechStore. All rights reserved.</p>
      </div>
    </footer>
  );
};
