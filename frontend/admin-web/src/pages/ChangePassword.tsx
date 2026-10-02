import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ShieldCheck, AlertCircle, Lock } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { ModalShell } from '../components/ModalShell';
import { getErrorMessage } from '../services/api';

/** Modal change-password dialog used by the AdminLayout key icon.
 *  Rendered via React portal so the dialog is centred and scroll-locked
 *  regardless of the page that hosts the trigger.
 */
interface ChangePasswordDialogProps {
  onClose: () => void;
}

export const ChangePasswordDialog: React.FC<ChangePasswordDialogProps> = ({ onClose }) => {
  const { changePassword, logout } = useAuth();
  const { t } = useTranslation();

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
      setError(t('changePassword.errMinLength'));
      return;
    }
    if (nextPwd !== confirm) {
      setError(t('changePassword.errMismatch'));
      return;
    }
    if (current === nextPwd) {
      setError(t('changePassword.errSameAsCurrent'));
      return;
    }

    setLoading(true);
    try {
      await changePassword(current, nextPwd);
      setSuccess(true);
      setTimeout(() => {
        logout();
        window.location.assign('/login');
      }, 1500);
    } catch (err: any) {
      setError(getErrorMessage(err, t('changePassword.fallbackError')));
    } finally {
      setLoading(false);
    }
  };

  return (
    <ModalShell
      title={t('changePassword.title')}
      subtitle={t('changePassword.subtitle')}
      onClose={onClose}
      dismissable={!loading}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {success && (
          <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl flex items-center gap-2 text-xs text-emerald-400">
            <ShieldCheck className="w-4 h-4 shrink-0" />
            <span>{t('changePassword.successTitle')}</span>
          </div>
        )}

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">{t('changePassword.labelCurrent')}</label>
          <div className="relative">
            <input
              type="password"
              required
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder={t('changePassword.currentPlaceholder')}
              autoComplete="current-password"
            />
            <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">{t('changePassword.labelNew')}</label>
          <div className="relative">
            <input
              type="password"
              required
              minLength={8}
              value={nextPwd}
              onChange={(e) => setNextPwd(e.target.value)}
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder={t('changePassword.newPlaceholder')}
              autoComplete="new-password"
            />
            <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">{t('changePassword.labelConfirm')}</label>
          <div className="relative">
            <input
              type="password"
              required
              minLength={8}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder={t('changePassword.confirmPlaceholder')}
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
          {loading ? t('changePassword.submitting') : success ? t('changePassword.successTitle') : t('changePassword.submit')}
        </button>
      </form>
    </ModalShell>
  );
};

/** Legacy page wrapper — kept so the /change-password route still mounts.
 *  It just opens the dialog straight away on top of an empty page. */
export const ChangePassword: React.FC = () => {
  const navigate = useNavigate();
  return (
    <div className="space-y-6 max-w-xl">
      <ChangePasswordDialog onClose={() => navigate('/dashboard')} />
    </div>
  );
};