// Single source of truth for the Admin Portal RBAC matrix.
//
// This module maps each page / action to the roles that are
// allowed to perform it, matching the master spec table:
//
//   Trang / chức năng               SYSTEM_ADMIN  PRODUCT_ADMIN  SALES_MANAGER
//   -----------------------------  ------------  -------------  ------------
//   Tổng quan                          xem          xem            xem
//   Danh mục sản phẩm                  xem,sửa      xem,sửa(…)     xem
//   Danh mục                            quản lý     quản lý        xem
//   Giá & Chiết khấu                   tạo,sửa,…   tạo,sửa,…      xem
//   Duyệt chính sách                   duyệt       (không)        duyệt (≠ tự tạo)
//   Nạp dữ liệu: phiên DOCX            tải lên     xem,mẫu,hiện  tải lên
//   Nạp dữ liệu: Excel/PDF/ảnh cũ     dùng        ẩn            ẩn
//   Hàng chợ duyệt: phiên DOCX         duyệt,≠self duyệt,từ chối xem trạng thái
//   Hàng chợ duyệt: tài liệu cũ       duyệt        duyệt         ẩn
//   Kho tri thức                       xem,dựng    xem,dựng       xem
//   Tài liệu & Parser                  quản lý     quản lý       xem
//   Cấu hình AI / LLM                  quản lý     ẩn            ẩn
//   Dashboard chất lượng               xem          ẩn            xem
//   Người dùng & RBAC                  quản lý     ẩn            ẩn
//   Đổi mật khẩu (icon chìa khóa)     có           có             có
//
// The frontend uses these declarations to:
//   - hide nav items the user cannot open
//   - block direct URL access (ProtectedRoute)
//   - hide individual action buttons inside a page
//
// The backend must enforce the SAME matrix via core.rbac.require_role;
// a frontend check is a UX hint, never a security boundary.
import { ROLES, Role } from './roles';

export const ROLE = ROLES;

// Capability flags exposed to UI components. Pages declare which
// capabilities they require; the gate then decides visibility.
export type Capability =
  | 'view'
  | 'edit'
  | 'create'
  | 'delete'
  | 'upload'
  | 'submitForApproval'
  | 'approve'
  | 'reject'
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

// read-only allowed for everyone inside Admin Portal (SALES is excluded at
// the global gate, so we don't list it here)
const ALL_ADMIN: Role[] = [SYS, PA, SM];

export const PAGE_ACCESS: Record<string, PageAccess> = {
  dashboard:     { view: ALL_ADMIN },
  products:      { view: ALL_ADMIN, actions: { edit: [SYS, PA] } },
  categories:    { view: ALL_ADMIN, actions: { create: [SYS, PA], edit: [SYS, PA], delete: [SYS] } },
  pricing:       { view: ALL_ADMIN, actions: { create: [SYS, PA], edit: [SYS, PA] } },
  // A2 — /policies/queue removed. Approval for DOCX sessions happens in
  // the Hàng chờ duyệt queue (documentsQueue) and PA/SM can still manage
  // price/discount entries via /pricing. No standalone policyApproval
  // entry in the RBAC matrix.
  // DOCX session page: SM + SYS upload and submit, PA only views (template + current).
  docxSessions:  { view: ALL_ADMIN, actions: { upload: [SYS, SM] } },
  // Legacy ingestion: Excel / PDF / image upload is SYS-ADMIN only.
  ingestion:     { view: [SYS] },
  // Approval queue for the legacy document workflow: PA + SYS approve.
  // SM only views status (and is hidden from nav, but route stays open).
  documentsQueue:{ view: [SYS, PA, SM], actions: { approve: [SYS, PA], reject: [SYS, PA] } },
  documents:     { view: ALL_ADMIN, actions: { create: [SYS, PA], edit: [SYS, PA] } },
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
  if (!allow) return false; // action not declared -> deny
  return allow.includes(role);
}
