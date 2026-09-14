import React, { useEffect, useMemo, useState } from 'react';
import {
  Users as UsersIcon,
  Trash2,
  CheckCircle2,
  XCircle,
  Plus,
  Shield,
} from 'lucide-react';
import { usersAPI, AdminUser, Role, ROLES } from '../services/api';
import { useAuth } from '../context/AuthContext';

const ROLE_OPTIONS: { value: Role; label: string; tone: string }[] = [
  { value: ROLES.SALES, label: 'Sales', tone: 'bg-blue-500/15 text-blue-400 border-blue-500/30' },
  { value: ROLES.PRODUCT_ADMIN, label: 'Product Admin', tone: 'bg-cyan-500/15 text-cyan-400 border-cyan-500/30' },
  { value: ROLES.SALES_MANAGER, label: 'Sales Manager', tone: 'bg-amber-500/15 text-amber-400 border-amber-500/30' },
  { value: ROLES.SYSTEM_ADMIN, label: 'System Admin', tone: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30' },
];

const roleTone = (role: Role): string => {
  const found = ROLE_OPTIONS.find((r) => r.value === role);
  return found?.tone ?? 'bg-slate-800 text-slate-300 border-slate-700';
};
const roleLabel = (role: Role): string => {
  const found = ROLE_OPTIONS.find((r) => r.value === role);
  return found?.label ?? role;
};

interface CreateUserForm {
  username: string;
  email: string;
  full_name: string;
  password: string;
  role: Role;
  is_active: boolean;
}

const emptyForm: CreateUserForm = {
  username: '',
  email: '',
  full_name: '',
  password: '',
  role: ROLES.SALES,
  is_active: true,
};

export const Users: React.FC = () => {
  const { user: actor } = useAuth();
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState<CreateUserForm>(emptyForm);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const loadUsers = async () => {
    setLoading(true);
    try {
      const res = await usersAPI.list();
      setUsers((res.data as AdminUser[]) ?? []);
    } catch (err) {
      console.error('Failed to load users', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadUsers();
  }, []);

  const handleDelete = async (id: string, username: string) => {
    if (username === actor?.username) {
      alert('Không thể xoá chính tài khoản đang đăng nhập.');
      return;
    }
    if (!window.confirm(`Xoá người dùng ${username}?`)) return;
    try {
      await usersAPI.delete(id);
      loadUsers();
    } catch (err: any) {
      console.error('Delete error', err);
      alert(err.response?.data?.detail || 'Không thể xoá người dùng.');
    }
  };

  const handleRoleChange = async (id: string, username: string, newRole: Role) => {
    if (username === actor?.username && newRole !== ROLES.SYSTEM_ADMIN) {
      alert('Không thể tự đổi vai trò của chính mình ra khỏi SYSTEM_ADMIN.');
      return;
    }
    try {
      await usersAPI.updateRole(id, { role: newRole });
      loadUsers();
    } catch (err: any) {
      console.error('Update role error', err);
      alert(err.response?.data?.detail || 'Không thể cập nhật vai trò.');
    }
  };

  const handleToggleActive = async (id: string, username: string, isActive: boolean) => {
    if (username === actor?.username) {
      alert('Không thể tự khoá tài khoản đang đăng nhập.');
      return;
    }
    try {
      // Find current role to keep it intact.
      const target = users.find((u) => u.id === id);
      await usersAPI.updateRole(id, { role: target!.role, is_active: !isActive });
      loadUsers();
    } catch (err: any) {
      console.error('Toggle active error', err);
      alert(err.response?.data?.detail || 'Không thể cập nhật trạng thái.');
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitError(null);
    setSubmitting(true);
    try {
      await usersAPI.create({
        username: form.username,
        email: form.email,
        password: form.password,
        full_name: form.full_name || undefined,
        role: form.role,
        is_active: form.is_active,
      });
      setShowCreate(false);
      setForm(emptyForm);
      loadUsers();
    } catch (err: any) {
      console.error('Create user error', err);
      setSubmitError(err.response?.data?.detail || 'Không thể tạo tài khoản.');
    } finally {
      setSubmitting(false);
    }
  };

  const sortedUsers = useMemo(
    () => [...users].sort((a, b) => a.username.localeCompare(b.username)),
    [users]
  );

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight flex items-center gap-2">
            <UsersIcon className="w-6 h-6 text-cyan-400" />
            Users & RBAC
          </h1>
          <p className="text-xs text-slate-400 mt-1">
            Quản lý 4 vai trò: SALES · PRODUCT_ADMIN · SALES_MANAGER · SYSTEM_ADMIN
          </p>
        </div>
        <button
          onClick={() => setShowCreate((s) => !s)}
          className="flex items-center gap-2 px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold transition-all shadow-lg shadow-blue-500/20"
        >
          <Plus className="w-3.5 h-3.5" />
          {showCreate ? 'Đóng' : 'Thêm tài khoản'}
        </button>
      </div>

      {showCreate && (
        <form
          onSubmit={handleCreate}
          className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl"
        >
          <div className="flex items-center gap-2 text-cyan-400 text-xs font-bold">
            <Shield className="w-4 h-4" />
            Tạo tài khoản mới (UC-A04)
          </div>
          {submitError && (
            <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-xs text-rose-400">
              {submitError}
            </div>
          )}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            <Field label="Username" required>
              <input
                required
                minLength={3}
                value={form.username}
                onChange={(e) => setForm({ ...form, username: e.target.value })}
                className={inputClass}
              />
            </Field>
            <Field label="Email" required>
              <input
                required
                type="email"
                value={form.email}
                onChange={(e) => setForm({ ...form, email: e.target.value })}
                className={inputClass}
              />
            </Field>
            <Field label="Họ và tên">
              <input
                value={form.full_name}
                onChange={(e) => setForm({ ...form, full_name: e.target.value })}
                className={inputClass}
              />
            </Field>
            <Field label="Mật khẩu (>= 8 ký tự)" required>
              <input
                required
                type="password"
                minLength={8}
                value={form.password}
                onChange={(e) => setForm({ ...form, password: e.target.value })}
                className={inputClass}
                autoComplete="new-password"
              />
            </Field>
            <Field label="Vai trò" required>
              <select
                required
                value={form.role}
                onChange={(e) => setForm({ ...form, role: e.target.value as Role })}
                className={inputClass}
              >
                {ROLE_OPTIONS.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Trạng thái">
              <label className="flex items-center gap-2 text-slate-300 text-xs mt-1.5">
                <input
                  type="checkbox"
                  checked={form.is_active}
                  onChange={(e) => setForm({ ...form, is_active: e.target.checked })}
                />
                Kích hoạt ngay
              </label>
            </Field>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="px-4 py-2 rounded-xl bg-slate-800 text-slate-300 text-xs font-bold border border-slate-700"
            >
              Huỷ
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white text-xs font-bold"
            >
              {submitting ? 'Đang tạo…' : 'Tạo tài khoản'}
            </button>
          </div>
        </form>
      )}

      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold">Username</th>
                <th className="p-4 font-semibold">Email</th>
                <th className="p-4 font-semibold">Họ tên</th>
                <th className="p-4 font-semibold">Vai trò</th>
                <th className="p-4 font-semibold">Trạng thái</th>
                <th className="p-4 font-semibold">Ngày tạo</th>
                <th className="p-4 font-semibold text-right">Hành động</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loading ? (
                <tr>
                  <td colSpan={7} className="p-8 text-center text-slate-500">
                    Đang tải…
                  </td>
                </tr>
              ) : sortedUsers.length === 0 ? (
                <tr>
                  <td colSpan={7} className="p-8 text-center text-slate-500">
                    Chưa có tài khoản nào.
                  </td>
                </tr>
              ) : (
                sortedUsers.map((u) => {
                  const isSelf = u.username === actor?.username;
                  return (
                    <tr key={u.id} className="hover:bg-slate-800/40">
                      <td className="p-4 font-bold text-white flex items-center gap-2">
                        <div className="w-7 h-7 rounded-full bg-blue-500/20 text-blue-400 flex items-center justify-center font-bold">
                          {u.username[0]?.toUpperCase() ?? '?'}
                        </div>
                        <span>{u.username}</span>
                        {isSelf && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                            BẠN
                          </span>
                        )}
                      </td>
                      <td className="p-4 text-slate-300">{u.email}</td>
                      <td className="p-4 text-slate-300">{u.full_name ?? '—'}</td>
                      <td className="p-4">
                        <select
                          value={u.role}
                          disabled={isSelf}
                          onChange={(e) =>
                            handleRoleChange(u.id, u.username, e.target.value as Role)
                          }
                          className={`px-2 py-1 rounded text-[10px] font-bold uppercase border ${roleTone(
                            u.role
                          )} bg-slate-950 focus:outline-none`}
                          title={isSelf ? 'Không thể tự đổi vai trò' : 'Đổi vai trò'}
                        >
                          {ROLE_OPTIONS.map((r) => (
                            <option key={r.value} value={r.value}>
                              {r.label}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="p-4">
                        <button
                          onClick={() => handleToggleActive(u.id, u.username, u.is_active)}
                          disabled={isSelf}
                          className={`inline-flex items-center gap-1 text-xs font-semibold ${
                            u.is_active
                              ? 'text-emerald-400 hover:text-rose-400'
                              : 'text-rose-400 hover:text-emerald-400'
                          } disabled:opacity-50`}
                          title={isSelf ? 'Không thể tự khoá' : 'Bật/tắt trạng thái'}
                        >
                          {u.is_active ? (
                            <>
                              <CheckCircle2 className="w-3.5 h-3.5" /> Hoạt động
                            </>
                          ) : (
                            <>
                              <XCircle className="w-3.5 h-3.5" /> Đã khoá
                            </>
                          )}
                        </button>
                      </td>
                      <td className="p-4 text-slate-400">
                        {u.created_at ? new Date(u.created_at).toLocaleDateString() : '—'}
                      </td>
                      <td className="p-4 text-right">
                        <button
                          onClick={() => handleDelete(u.id, u.username)}
                          disabled={isSelf}
                          className="p-1.5 text-slate-400 hover:text-rose-400 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                          title={isSelf ? 'Không thể tự xoá' : 'Xoá người dùng'}
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};

const inputClass =
  'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white text-xs focus:outline-none focus:ring-1 focus:ring-blue-500';

const Field: React.FC<{ label: string; required?: boolean; children: React.ReactNode }> = ({
  label,
  required,
  children,
}) => (
  <div className="space-y-1.5">
    <label className="font-semibold text-slate-300 block">
      {label} {required && <span className="text-rose-400">*</span>}
    </label>
    {children}
  </div>
);
