import React, { useEffect, useState } from 'react';
import { ShoppingBag, CheckCircle2, Clock, Truck, XCircle, AlertCircle } from 'lucide-react';
import { ordersAPI } from '../services/api';

export const Orders: React.FC = () => {
  const [orders, setOrders] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  const loadOrders = async () => {
    setLoading(true);
    try {
      const res = await ordersAPI.list();
      setOrders(res.data || []);
    } catch (err) {
      console.error('Failed to load orders', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadOrders();
  }, []);

  const handleStatusChange = async (orderId: string, newStatus: string) => {
    try {
      await ordersAPI.updateStatus(orderId, newStatus);
      loadOrders();
    } catch (err) {
      console.error('Failed to update status', err);
      alert('Could not update order status.');
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">Customer Orders & Fulfillment</h1>
          <p className="text-xs text-slate-400 mt-1">
            Track hardware dispatches, payment verification, and order statuses
          </p>
        </div>

        <button
          onClick={loadOrders}
          className="px-3.5 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-xs font-semibold border border-slate-700"
        >
          Refresh Orders
        </button>
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold">Order ID</th>
                <th className="p-4 font-semibold">Customer & Shipping</th>
                <th className="p-4 font-semibold">Items Ordered</th>
                <th className="p-4 font-semibold">Total Price</th>
                <th className="p-4 font-semibold">Payment</th>
                <th className="p-4 font-semibold">Status Action</th>
                <th className="p-4 font-semibold">Date</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loading ? (
                <tr><td colSpan={7} className="p-8 text-center text-slate-500">Loading orders...</td></tr>
              ) : orders.length === 0 ? (
                <tr><td colSpan={7} className="p-8 text-center text-slate-500">No customer orders placed yet.</td></tr>
              ) : (
                orders.map((order) => (
                  <tr key={order.id} className="hover:bg-slate-800/40">
                    <td className="p-4 font-mono font-bold text-cyan-400">{order.id}</td>
                    <td className="p-4">
                      <div className="font-semibold text-white max-w-xs">{order.shipping_address}</div>
                      {order.notes && (
                        <p className="text-[11px] text-slate-400 italic">Note: {order.notes}</p>
                      )}
                    </td>
                    <td className="p-4">
                      <div className="space-y-1 max-w-xs">
                        {order.items?.map((item: any, idx: number) => (
                          <div key={idx} className="text-[11px] text-slate-300">
                            • <span className="font-semibold text-white">{item.product_name}</span> × {item.quantity}
                          </div>
                        ))}
                      </div>
                    </td>
                    <td className="p-4 font-extrabold text-cyan-400 text-sm">
                      ${order.total_amount?.toFixed(2)}
                    </td>
                    <td className="p-4 uppercase font-semibold text-slate-300">
                      {order.payment_method}
                    </td>
                    <td className="p-4">
                      <select
                        value={order.status}
                        onChange={(e) => handleStatusChange(order.id, e.target.value)}
                        className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1 text-xs font-semibold text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
                      >
                        <option value="pending">Pending</option>
                        <option value="confirmed">Confirmed</option>
                        <option value="shipping">Shipping</option>
                        <option value="completed">Completed</option>
                        <option value="cancelled">Cancelled</option>
                      </select>
                    </td>
                    <td className="p-4 text-slate-400">
                      {new Date(order.created_at).toLocaleString()}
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
