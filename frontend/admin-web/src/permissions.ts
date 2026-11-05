import { ROLES, Role } from './roles';

export const ROLE = ROLES;

export type Capability =
  | 'view'
  | 'edit'
  | 'create'
  | 'delete'
  | 'upload'
  | 'submitForApproval'
  | 'approve'
  | 'reject'
  | 'resubmit'
  | 'rebuild'
  | 'manageUsers'
  | 'manageAiConfig';

interface PageAccess {
  /** Roles that may OPEN the page (any page that has a sidebar entry). */
  view: Role[];
  /** Optional per-action gates; pages opt in to the keys they support. */
  actions?: Partial<Record<Capability, Role[]>>;
}

const SYS = ROLE.SYSTEM_ADMIN;
const PA = ROLE.PRODUCT_ADMIN;
const SM = ROLE.SALES_MANAGER;

const ALL_ADMIN: Role[] = [SYS, PA, SM];

/**
 * Mirrors the backend matrix in `backend/core/rbac.py` and
 * `docs/rbac/RBAC_PERMISSION_MATRIX.md`. The backend is authoritative —
 * this map only decides what the portal shows.
 *
 * Shape of the matrix:
 * - SYSTEM_ADMIN — every action on every page.
 * - PRODUCT_ADMIN — full authority on catalogue data: products,
 *   categories, pricing, data sessions (upload + approve), knowledge.
 * - SALES_MANAGER — reads dashboards and telemetry, authors drafts and
 *   uploads sessions, but never approves.
 */
export const PAGE_ACCESS: Record<string, PageAccess> = {
  dashboard:     { view: ALL_ADMIN },
  products:      { view: ALL_ADMIN, actions: { edit: [SYS, PA], create: [SYS, PA] } },
  categories:    { view: ALL_ADMIN, actions: { create: [SYS, PA], edit: [SYS, PA], delete: [SYS, PA] } },
  pricing:       { view: ALL_ADMIN, actions: { create: [SYS, PA], edit: [SYS, PA], approve: [SYS, PA], reject: [SYS, PA] } },
  // Nạp phiên bản dữ liệu: Sales Manager và Product Admin đều nạp và
  // gửi duyệt; System Admin có toàn quyền quản trị.
  docxSessions:  { view: ALL_ADMIN, actions: { upload: [SYS, PA, SM], submitForApproval: [SYS, PA, SM], resubmit: [SYS, PA, SM] } },
  ingestion:     { view: [SYS] },
  // Hàng chờ duyệt: Product Admin duyệt/từ chối, System Admin toàn quyền.
  // Sales Manager không thấy hàng chờ — họ theo dõi phiên của mình ở
  // trang "Nạp phiên bản dữ liệu".
  documentsQueue:{ view: [SYS, PA], actions: { approve: [SYS, PA], reject: [SYS, PA] } },
  documents:     { view: ALL_ADMIN, actions: { create: [SYS, PA], edit: [SYS, PA], delete: [SYS, PA] } },
  knowledge:     { view: ALL_ADMIN, actions: { rebuild: [SYS, PA] } },
  aiSettings:    { view: [SYS] },
  quality:       { view: [SYS, SM] },
  historyAssistant: { view: [SYS, SM] },
  users:         { view: [SYS], actions: { manageUsers: [SYS] } },
  changePassword:{ view: ALL_ADMIN },
};

export function canViewPage(role: Role | null | undefined, page: string): boolean {
  if (!role) return false;
  const def = PAGE_ACCESS[page];
  if (!def) return false;
  return def.view.includes(role);
}

export function canDo(role: Role | null | undefined, page: string, action: Capability): boolean {
  if (!role) return false;
  const def = PAGE_ACCESS[page];
  if (!def) return false;
  if (!def.view.includes(role)) return false;
  const allow = def.actions?.[action];
  if (!allow) return false;
  return allow.includes(role);
}
