import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { 
  CheckCircle2, 
  CreditCard, 
  Truck, 
  ShieldCheck, 
  ArrowLeft, 
  AlertCircle,
  PackageCheck
} from 'lucide-react';
import { useCart } from '../context/CartContext';
import { ordersAPI } from '../services/api';

export const Checkout: React.FC = () => {
  const { cart, totalPrice, clearCart } = useCart();
  const navigate = useNavigate();

  // Form states
  const [formData, setFormData] = useState({
    fullName: 'Alex Johnson',
    email: 'alex.hardware@example.com',
    phone: '+1 (555) 349-2819',
    address: '742 Evergreen Terrace',
    city: 'San Jose',
    paymentMethod: 'cod', // cod | bank | card
    notes: 'Please double check shockproof packaging for graphics card.',
  });

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [placedOrder, setPlacedOrder] = useState<any>(null);

  if (cart.length === 0 && !placedOrder) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-20 text-center space-y-4">
        <h2 className="text-2xl font-bold text-white">Your Cart is Empty</h2>
        <p className="text-xs text-slate-400">Add components before proceeding to checkout.</p>
        <Link to="/catalog" className="inline-block px-4 py-2 bg-blue-600 text-white text-xs font-semibold rounded-lg">
          Browse Catalog
        </Link>
      </div>
    );
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);

    try {
      const orderPayload = {
        shipping_address: `${formData.fullName} - ${formData.phone} - ${formData.address}, ${formData.city}`,
        payment_method: formData.paymentMethod,
        items: cart.map((c) => ({
          product_id: c.product.id,
          product_name: c.product.name,
          quantity: c.quantity,
          unit_price: c.product.price,
        })),
        notes: formData.notes,
      };

      const res = await ordersAPI.create(orderPayload);
      setPlacedOrder(res.data);
      clearCart();
    } catch (err: any) {
      console.error('Order creation error:', err);
      setError('Failed to submit order. Please check backend connection.');
    } finally {
      setLoading(false);
    }
  };

  // Order Confirmed Screen
  if (placedOrder) {
    return (
      <div className="max-w-2xl mx-auto px-4 py-16 text-center space-y-6 animate-fadeIn">
        <div className="w-16 h-16 rounded-full bg-emerald-500/10 border border-emerald-500/30 flex items-center justify-center mx-auto text-emerald-400 shadow-lg shadow-emerald-500/10">
          <PackageCheck className="w-8 h-8" />
        </div>

        <div className="space-y-2">
          <span className="text-xs font-bold text-emerald-400 uppercase tracking-wider">
            Order Confirmed & Logged
          </span>
          <h1 className="text-3xl font-extrabold text-white">
            Thank You For Your Order!
          </h1>
          <p className="text-xs text-slate-400">
            We have received your hardware order and our technicians are preparing the components for inspection and dispatch.
          </p>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 text-left space-y-4 text-xs">
          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <span className="text-slate-400">Order Reference:</span>
            <span className="font-mono font-bold text-cyan-400">{placedOrder.id}</span>
          </div>

          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <span className="text-slate-400">Payment Method:</span>
            <span className="font-semibold text-white uppercase">{placedOrder.payment_method}</span>
          </div>

          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <span className="text-slate-400">Shipping Destination:</span>
            <span className="font-semibold text-slate-200 text-right">{placedOrder.shipping_address}</span>
          </div>

          <div className="flex items-center justify-between pt-1 font-bold text-sm">
            <span className="text-white">Total Amount Paid:</span>
            <span className="text-cyan-400 font-extrabold">${placedOrder.total_amount?.toFixed(2)}</span>
          </div>
        </div>

        <div className="pt-4 flex justify-center gap-4">
          <Link
            to="/catalog"
            className="px-6 py-2.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow transition-colors"
          >
            Continue Hardware Shopping
          </Link>
          <a
            href="http://127.0.0.1:5174/orders"
            target="_blank"
            rel="noreferrer"
            className="px-6 py-2.5 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-semibold rounded-xl border border-slate-700 transition-colors"
          >
            View in Admin Dashboard →
          </a>
        </div>
      </div>
    );
  }

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-8">
      <div>
        <h1 className="text-2xl sm:text-3xl font-extrabold text-white tracking-tight">Checkout</h1>
        <p className="text-xs text-slate-400 mt-1">Provide shipping details to finalize your hardware delivery</p>
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300 flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <form onSubmit={handleSubmit} className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
        {/* Left: Customer & Shipping details */}
        <div className="lg:col-span-8 bg-slate-900 border border-slate-800 rounded-2xl p-6 sm:p-8 space-y-6 shadow-xl">
          <h2 className="text-base font-bold text-white flex items-center gap-2">
            <Truck className="w-4 h-4 text-cyan-400" /> Shipping & Delivery Information
          </h2>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
            <div className="space-y-1.5">
              <label className="text-slate-300 font-semibold">Full Name *</label>
              <input
                type="text"
                required
                value={formData.fullName}
                onChange={(e) => setFormData({ ...formData, fullName: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-slate-300 font-semibold">Email Address *</label>
              <input
                type="email"
                required
                value={formData.email}
                onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-slate-300 font-semibold">Phone Number *</label>
              <input
                type="tel"
                required
                value={formData.phone}
                onChange={(e) => setFormData({ ...formData, phone: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-slate-300 font-semibold">City / Region *</label>
              <input
                type="text"
                required
                value={formData.city}
                onChange={(e) => setFormData({ ...formData, city: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>

            <div className="sm:col-span-2 space-y-1.5">
              <label className="text-slate-300 font-semibold">Street Address *</label>
              <input
                type="text"
                required
                value={formData.address}
                onChange={(e) => setFormData({ ...formData, address: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>

            <div className="sm:col-span-2 space-y-1.5">
              <label className="text-slate-300 font-semibold">Assembly / Delivery Notes</label>
              <textarea
                rows={2}
                value={formData.notes}
                onChange={(e) => setFormData({ ...formData, notes: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>
          </div>

          {/* Payment Method */}
          <div className="pt-4 border-t border-slate-800 space-y-3">
            <h2 className="text-base font-bold text-white flex items-center gap-2">
              <CreditCard className="w-4 h-4 text-cyan-400" /> Payment Selection
            </h2>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
              <label
                className={`p-3.5 rounded-xl border flex items-center gap-3 cursor-pointer transition-all ${
                  formData.paymentMethod === 'cod'
                    ? 'bg-blue-600/20 border-blue-500 text-white font-semibold'
                    : 'bg-slate-950 border-slate-800 text-slate-300 hover:border-slate-700'
                }`}
              >
                <input
                  type="radio"
                  name="paymentMethod"
                  value="cod"
                  checked={formData.paymentMethod === 'cod'}
                  onChange={() => setFormData({ ...formData, paymentMethod: 'cod' })}
                  className="hidden"
                />
                <Truck className="w-4 h-4 text-cyan-400" />
                <div>
                  <div className="font-bold">Cash on Delivery</div>
                  <div className="text-[10px] text-slate-400">Pay upon package inspection</div>
                </div>
              </label>

              <label
                className={`p-3.5 rounded-xl border flex items-center gap-3 cursor-pointer transition-all ${
                  formData.paymentMethod === 'bank'
                    ? 'bg-blue-600/20 border-blue-500 text-white font-semibold'
                    : 'bg-slate-950 border-slate-800 text-slate-300 hover:border-slate-700'
                }`}
              >
                <input
                  type="radio"
                  name="paymentMethod"
                  value="bank"
                  checked={formData.paymentMethod === 'bank'}
                  onChange={() => setFormData({ ...formData, paymentMethod: 'bank' })}
                  className="hidden"
                />
                <CreditCard className="w-4 h-4 text-blue-400" />
                <div>
                  <div className="font-bold">Direct Bank QR</div>
                  <div className="text-[10px] text-slate-400">Instant 24/7 bank transfer</div>
                </div>
              </label>

              <label
                className={`p-3.5 rounded-xl border flex items-center gap-3 cursor-pointer transition-all ${
                  formData.paymentMethod === 'card'
                    ? 'bg-blue-600/20 border-blue-500 text-white font-semibold'
                    : 'bg-slate-950 border-slate-800 text-slate-300 hover:border-slate-700'
                }`}
              >
                <input
                  type="radio"
                  name="paymentMethod"
                  value="card"
                  checked={formData.paymentMethod === 'card'}
                  onChange={() => setFormData({ ...formData, paymentMethod: 'card' })}
                  className="hidden"
                />
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
                <div>
                  <div className="font-bold">Credit / Debit Card</div>
                  <div className="text-[10px] text-slate-400">Visa, Mastercard, JCB</div>
                </div>
              </label>
            </div>
          </div>
        </div>

        {/* Right: Order Summary review */}
        <div className="lg:col-span-4 bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-6 shadow-xl sticky top-24">
          <h3 className="text-base font-bold text-white">Review Hardware Order</h3>

          <div className="space-y-3 max-h-60 overflow-y-auto pr-1">
            {cart.map((item) => (
              <div key={item.product.id} className="flex items-center justify-between text-xs gap-3">
                <div className="flex items-center gap-2">
                  <img
                    src={item.product.images?.[0] || item.product.thumbnail}
                    alt=""
                    className="w-10 h-10 rounded bg-slate-950 p-1 border border-slate-800 object-contain"
                  />
                  <div>
                    <div className="font-semibold text-white line-clamp-1 max-w-[140px]">
                      {item.product.name}
                    </div>
                    <span className="text-slate-400">Qty: {item.quantity}</span>
                  </div>
                </div>
                <span className="font-bold text-slate-200">
                  ${(item.product.price * item.quantity).toFixed(2)}
                </span>
              </div>
            ))}
          </div>

          <div className="space-y-2 pt-4 border-t border-slate-800 text-xs">
            <div className="flex justify-between text-slate-400">
              <span>Subtotal:</span>
              <span className="text-slate-200 font-semibold">${totalPrice.toFixed(2)}</span>
            </div>
            <div className="flex justify-between text-slate-400">
              <span>Delivery Insurance:</span>
              <span className="text-emerald-400 font-semibold">Included (Free)</span>
            </div>
            <div className="flex justify-between pt-2 border-t border-slate-800 text-base font-extrabold text-white">
              <span>Total Payable:</span>
              <span className="text-cyan-400">${totalPrice.toFixed(2)}</span>
            </div>
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full py-3 bg-cyan-500 hover:bg-cyan-400 disabled:bg-slate-800 text-slate-950 text-xs font-bold rounded-xl shadow-lg transition-all flex items-center justify-center gap-2 cursor-pointer"
          >
            {loading ? 'Submitting Order...' : 'Confirm & Place Order'}
          </button>

          <Link
            to="/cart"
            className="block text-center text-xs text-slate-400 hover:text-white"
          >
            ← Return to Cart
          </Link>
        </div>
      </form>
    </div>
  );
};
