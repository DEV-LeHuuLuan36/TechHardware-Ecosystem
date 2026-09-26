import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Lock, KeyRound, ShieldCheck, AlertCircle, ArrowLeft } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { getErrorMessage } from '../services/api';

/**
 * UC-A03: change the current admin's password.
 * Requires the current password for authorization (mirrors backend).
 */
export const ChangePassword: React.FC = () => {
  const { changePassword, logout } = useAuth();
  const navigate = useNavigate();

  const [current, setCurrent] = useState('');
  const [nextPwd, setNextPwd] = useState('');
  const [confirm, setConfirm] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(false);

    if (nextPwd.length < 8) {
      setError('Mật khẩu mới phải có ít nhất 8 ký tự.');
      return;
    }
    if (nextPwd !== confirm) {
      setError('Mật khẩu xác nhận không khớp.');
      return;
    }
    if (current === nextPwd) {
      setError('Mật khẩu mới phải khác mật khẩu hiện tại.');
      return;
    }

    setLoading(true);
    try {
      await changePassword(current, nextPwd);
      setSuccess(true);
      // Backend invalidates nothing automatically; we force logout so the
      // user must re-authenticate with the new password.
      setTimeout(() => {
        logout();
        navigate('/login');
      }, 1500);
    } catch (err: any) {
      console.error('Change password error:', err);
      setError(
        getErrorMessage(
          err,
          'Không thể đổi mật khẩu. Vui lòng kiểm tra mật khẩu hiện tại.'
        )
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-6 max-w-xl">
      <div>
        <button
          onClick={() => navigate('/dashboard')}
          className="flex items-center gap-1.5 text-xs text-slate-400 hover:text-cyan-400 mb-3 transition-colors"
        >
          <ArrowLeft className="w-3.5 h-3.5" /> Quay lại Dashboard
        </button>
        <h1 className="text-2xl font-extrabold text-white tracking-tight flex items-center gap-2.5">
          <KeyRound className="w-6 h-6 text-cyan-400" />
          <span>Đổi mật khẩu</span>
        </h1>
        <p className="text-xs text-slate-400 mt-1">
          Nhập mật khẩu hiện tại để xác nhận, sau đó đặt mật khẩu mới (tối thiểu 8 ký tự).
          Sau khi đổi thành công bạn sẽ được đăng xuất và cần đăng nhập lại.
        </p>
      </div>

      <form
        onSubmit={handleSubmit}
        className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl"
      >
        {error && (
          <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {success && (
          <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl flex items-center gap-2 text-xs text-emerald-400">
            <ShieldCheck className="w-4 h-4 shrink-0" />
            <span>
              Đổi mật khẩu thành công. Bạn sẽ được chuyển về trang đăng nhập trong giây lát…
            </span>
          </div>
        )}

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">Mật khẩu hiện tại</label>
          <div className="relative">
            <input
              type="password"
              required
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder="Nhập mật khẩu hiện tại"
              autoComplete="current-password"
            />
            <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">Mật khẩu mới</label>
          <div className="relative">
            <input
              type="password"
              required
              minLength={8}
              value={nextPwd}
              onChange={(e) => setNextPwd(e.target.value)}
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder="Tối thiểu 8 ký tự"
              autoComplete="new-password"
            />
            <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">Xác nhận mật khẩu mới</label>
          <div className="relative">
            <input
              type="password"
              required
              minLength={8}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder="Nhập lại mật khẩu mới"
              autoComplete="new-password"
            />
            <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          </div>
        </div>

        <button
          type="submit"
          disabled={loading || success}
          className="w-full py-3 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-xl shadow-lg shadow-blue-500/20 transition-all cursor-pointer text-xs"
        >
          {loading ? 'Đang đổi mật khẩu…' : success ? 'Đổi mật khẩu thành công' : 'Xác nhận đổi mật khẩu'}
        </button>
      </form>
    </div>
  );
};
