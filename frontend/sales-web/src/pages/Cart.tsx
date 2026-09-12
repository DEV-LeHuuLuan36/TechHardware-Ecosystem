import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ShoppingCart, Trash2, ArrowRight, ArrowLeft, ShieldCheck, Tag } from 'lucide-react';
import { useCart } from '../context/CartContext';

export const Cart: React.FC = () => {
  const { cart, updateQuantity, removeFromCart, clearCart, totalPrice } = useCart();
  const navigate = useNavigate();
  const [coupon, setCoupon] = useState('');
  const [couponApplied, setCouponApplied] = useState(false);
  const [discountAmount, setDiscountAmount] = useState(0);

  const handleApplyCoupon = (e: React.FormEvent) => {
    e.preventDefault();
    if (coupon.trim().toUpperCase() === 'TECH10') {
      const discount = totalPrice * 0.1;
      setDiscountAmount(discount);
      setCouponApplied(true);
    } else {
      alert('Invalid promo code. Try "TECH10" for 10% off.');
    }
  };

  const finalTotal = Math.max(0, totalPrice - discountAmount);

  if (cart.length === 0) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-20 text-center space-y-4">
        <div className="w-16 h-16 rounded-2xl bg-slate-900 border border-slate-800 flex items-center justify-center mx-auto text-slate-500">
          <ShoppingCart className="w-8 h-8" />
        </div>
        <h2 className="text-2xl font-bold text-white">Your Shopping Cart is Empty</h2>
        <p className="text-sm text-slate-400 max-w-sm mx-auto">
          Explore our components catalog or launch the PC builder to assemble your desktop rig.
        </p>
        <div className="pt-2 flex justify-center gap-3">
          <Link
            to="/catalog"
            className="inline-flex items-center gap-2 px-5 py-2.5 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-lg shadow transition-all"
          >
            Browse Components
          </Link>
          <Link
            to="/builder"
            className="inline-flex items-center gap-2 px-5 py-2.5 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-bold rounded-lg border border-slate-700 transition-all"
          >
            PC Builder
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-8">
      <div>
        <h1 className="text-2xl sm:text-3xl font-extrabold text-white tracking-tight">Shopping Cart</h1>
        <p className="text-xs text-slate-400 mt-1">Review your hardware components before checkout</p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
        {/* Cart items table */}
        <div className="lg:col-span-8 bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
          <div className="p-4 sm:p-6 divide-y divide-slate-800 space-y-4">
            {cart.map((item) => (
              <div key={item.product.id} className="pt-4 first:pt-0 flex flex-col sm:flex-row items-center justify-between gap-4">
                <div className="flex items-center gap-4 w-full sm:w-auto">
                  <img
                    src={item.product.images?.[0] || item.product.thumbnail}
                    alt={item.product.name}
                    className="w-16 h-16 rounded-lg object-contain bg-slate-950 p-2 border border-slate-800 shrink-0"
                  />
                  <div>
                    <span className="text-[10px] text-slate-400 uppercase font-semibold">
                      {item.product.brand}
                    </span>
                    <Link to={`/product/${item.product.id}`}>
                      <h3 className="text-xs sm:text-sm font-bold text-white hover:text-cyan-400 line-clamp-1">
                        {item.product.name}
                      </h3>
                    </Link>
                    <div className="text-xs text-cyan-400 font-semibold mt-0.5">
                      ${item.product.price.toFixed(2)}
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between sm:justify-end gap-6 w-full sm:w-auto">
                  {/* Quantity Stepper */}
                  <div className="flex items-center border border-slate-700 bg-slate-950 rounded-lg">
                    <button
                      onClick={() => updateQuantity(item.product.id, item.quantity - 1)}
                      className="px-2.5 py-1 text-slate-400 hover:text-white text-xs font-bold"
                    >
                      -
                    </button>
                    <span className="px-3 py-1 text-xs font-semibold text-slate-100">
                      {item.quantity}
                    </span>
                    <button
                      onClick={() => updateQuantity(item.product.id, item.quantity + 1)}
                      className="px-2.5 py-1 text-slate-400 hover:text-white text-xs font-bold"
                    >
                      +
                    </button>
                  </div>

                  {/* Line total */}
                  <div className="text-sm font-bold text-white w-20 text-right">
                    ${(item.product.price * item.quantity).toFixed(2)}
                  </div>

                  {/* Remove */}
                  <button
                    onClick={() => removeFromCart(item.product.id)}
                    className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-slate-800 transition-colors"
                    title="Remove item"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              </div>
            ))}
          </div>

          <div className="p-4 bg-slate-950/80 border-t border-slate-800 flex items-center justify-between">
            <Link
              to="/catalog"
              className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-white font-semibold transition-colors"
            >
              <ArrowLeft className="w-3.5 h-3.5" /> Continue Shopping
            </Link>
            <button
              onClick={clearCart}
              className="text-xs text-rose-400 hover:underline font-semibold"
            >
              Clear Cart
            </button>
          </div>
        </div>

        {/* Order summary */}
        <div className="lg:col-span-4 bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-6 shadow-xl sticky top-24">
          <h3 className="text-base font-bold text-white">Order Summary</h3>

          {/* Promo code form */}
          <form onSubmit={handleApplyCoupon} className="flex gap-2">
            <div className="relative flex-1">
              <input
                type="text"
                placeholder="Promo Code (e.g. TECH10)"
                value={coupon}
                onChange={(e) => setCoupon(e.target.value)}
                className="w-full pl-8 pr-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-xs text-white uppercase placeholder:normal-case placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
              <Tag className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
            </div>
            <button
              type="submit"
              className="px-3 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold rounded-lg border border-slate-700 transition-colors"
            >
              Apply
            </button>
          </form>

          {couponApplied && (
            <div className="text-[11px] text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 px-2.5 py-1.5 rounded-lg font-medium">
              10% Discount Applied!
            </div>
          )}

          <div className="space-y-3 text-xs border-t border-slate-800 pt-4">
            <div className="flex items-center justify-between text-slate-400">
              <span>Subtotal:</span>
              <span className="font-semibold text-slate-200">${totalPrice.toFixed(2)}</span>
            </div>
            {discountAmount > 0 && (
              <div className="flex items-center justify-between text-emerald-400">
                <span>Discount (TECH10):</span>
                <span>-${discountAmount.toFixed(2)}</span>
              </div>
            )}
            <div className="flex items-center justify-between text-slate-400">
              <span>Shipping:</span>
              <span className="text-emerald-400 font-semibold">Free Express Courier</span>
            </div>
            <div className="flex items-center justify-between text-slate-400">
              <span>Estimated Tax:</span>
              <span className="text-slate-300 font-semibold">$0.00</span>
            </div>

            <div className="flex items-center justify-between pt-3 border-t border-slate-800 text-base font-extrabold text-white">
              <span>Total:</span>
              <span className="text-cyan-400">${finalTotal.toFixed(2)}</span>
            </div>
          </div>

          <button
            onClick={() => navigate('/checkout')}
            className="w-full py-3 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow-lg transition-all flex items-center justify-center gap-2 cursor-pointer"
          >
            Proceed to Checkout <ArrowRight className="w-4 h-4" />
          </button>

          <div className="flex items-center justify-center gap-2 text-[11px] text-slate-500 pt-2 border-t border-slate-800/80">
            <ShieldCheck className="w-4 h-4 text-emerald-500" />
            <span>Encrypted 256-bit Secure Checkout</span>
          </div>
        </div>
      </div>
    </div>
  );
};
