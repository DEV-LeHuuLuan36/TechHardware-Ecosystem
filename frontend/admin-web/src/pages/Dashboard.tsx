import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { 
  Cpu, 
  ShoppingBag, 
  Database, 
  Users, 
  ArrowUpRight, 
  CheckCircle2, 
  Clock, 
  Truck, 
  Activity,
  Bot
} from 'lucide-react';
import { productsAPI, categoriesAPI, ordersAPI, knowledgeAPI, documentsAPI } from '../services/api';

export const Dashboard: React.FC = () => {
  const [stats, setStats] = useState({
    products: 0,
    categories: 0,
    orders: 0,
    documents: 0,
  });
  const [recentOrders, setRecentOrders] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchDashboardData = async () => {
      try {
        const [prodRes, catRes, orderRes, docRes] = await Promise.all([
          productsAPI.list({ page_size: 1 }),
          categoriesAPI.list(),
          ordersAPI.list(),
          documentsAPI.list(),
        ]);

        setStats({
          products: prodRes.data.total || 0,
          categories: catRes.data?.length || 0,
          orders: orderRes.data?.length || 0,
          documents: docRes.data?.length || 0,
        });

        setRecentOrders((orderRes.data || []).slice(0, 5));
      } catch (err) {
        console.error('Failed to load dashboard metrics', err);
      } finally {
        setLoading(false);
      }
    };
    fetchDashboardData();
  }, []);

  return (
    <div className="space-y-8">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-extrabold text-white tracking-tight">System Overview & Dashboard</h1>
        <p className="text-xs text-slate-400 mt-1">
          Real-time metrics for inventory, orders, knowledge base matrices, and AI operations
        </p>
      </div>

      {/* Metrics Row */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-5">
        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Hardware Products</span>
            <div className="w-8 h-8 rounded-lg bg-blue-500/10 text-blue-400 flex items-center justify-center">
              <Cpu className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.products}</div>
          <Link to="/products" className="text-[11px] text-blue-400 hover:underline flex items-center gap-1 font-semibold">
            Manage Catalog <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>

        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Hardware Categories</span>
            <div className="w-8 h-8 rounded-lg bg-cyan-500/10 text-cyan-400 flex items-center justify-center">
              <Database className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.categories}</div>
          <Link to="/categories" className="text-[11px] text-cyan-400 hover:underline flex items-center gap-1 font-semibold">
            View Categories <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>

        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Customer Orders</span>
            <div className="w-8 h-8 rounded-lg bg-emerald-500/10 text-emerald-400 flex items-center justify-center">
              <ShoppingBag className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.orders}</div>
          <Link to="/orders" className="text-[11px] text-emerald-400 hover:underline flex items-center gap-1 font-semibold">
            Review Orders <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>

        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Knowledge Documents</span>
            <div className="w-8 h-8 rounded-lg bg-purple-500/10 text-purple-400 flex items-center justify-center">
              <Bot className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.documents}</div>
          <Link to="/documents" className="text-[11px] text-purple-400 hover:underline flex items-center gap-1 font-semibold">
            Manage Documents <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>
      </div>

      {/* System Status Banner */}
      <div className="p-4 rounded-xl bg-slate-900 border border-slate-800 flex flex-wrap items-center justify-between gap-4 text-xs">
        <div className="flex items-center gap-6">
          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full bg-emerald-400 animate-pulse" />
            <span className="text-slate-300 font-semibold">MongoDB:</span>
            <span className="text-slate-400">Connected (tech_hardware_db)</span>
          </div>

          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full bg-cyan-400 animate-pulse" />
            <span className="text-slate-300 font-semibold">FastAPI:</span>
            <span className="text-slate-400">127.0.0.1:8000</span>
          </div>

          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full bg-purple-400 animate-pulse" />
            <span className="text-slate-300 font-semibold">AI Assistant:</span>
            <span className="text-slate-400">Ollama + Rule-based Advisory</span>
          </div>
        </div>

        <Link
          to="/ai-settings"
          className="text-cyan-400 hover:text-cyan-300 font-semibold transition-colors"
        >
          Configure AI Engine →
        </Link>
      </div>

      {/* Recent Orders Table */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="p-5 border-b border-slate-800 flex items-center justify-between">
          <h3 className="text-sm font-bold text-white flex items-center gap-2">
            <ShoppingBag className="w-4 h-4 text-emerald-400" />
            Recent Hardware Orders
          </h3>
          <Link to="/orders" className="text-xs text-blue-400 hover:underline font-semibold">
            All Orders →
          </Link>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-3.5 font-semibold">Order ID</th>
                <th className="p-3.5 font-semibold">Items</th>
                <th className="p-3.5 font-semibold">Total Amount</th>
                <th className="p-3.5 font-semibold">Payment</th>
                <th className="p-3.5 font-semibold">Status</th>
                <th className="p-3.5 font-semibold">Date</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {recentOrders.length === 0 ? (
                <tr>
                  <td colSpan={6} className="p-6 text-center text-slate-500">
                    No orders logged yet. Orders placed on the Sales Web will appear here immediately.
                  </td>
                </tr>
              ) : (
                recentOrders.map((order) => (
                  <tr key={order.id} className="hover:bg-slate-800/40">
                    <td className="p-3.5 font-mono text-cyan-400 font-semibold">{order.id}</td>
                    <td className="p-3.5">
                      {order.items?.length || 0} component(s)
                    </td>
                    <td className="p-3.5 font-bold text-white">
                      ${order.total_amount?.toFixed(2)}
                    </td>
                    <td className="p-3.5 uppercase text-slate-400 font-semibold">
                      {order.payment_method}
                    </td>
                    <td className="p-3.5">
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        order.status === 'completed' ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20' :
                        order.status === 'shipping' ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/20' :
                        order.status === 'confirmed' ? 'bg-blue-500/10 text-blue-400 border border-blue-500/20' :
                        'bg-amber-500/10 text-amber-400 border border-amber-500/20'
                      }`}>
                        {order.status}
                      </span>
                    </td>
                    <td className="p-3.5 text-slate-400">
                      {new Date(order.created_at).toLocaleDateString()}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
