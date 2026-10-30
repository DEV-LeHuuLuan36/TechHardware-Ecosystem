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

export const PAGE_ACCESS: Record<string, PageAccess> = {
  dashboard:     { view: ALL_ADMIN },
  products:      { view: ALL_ADMIN, actions: { edit: [SYS, PA] } },
  categories:    { view: ALL_ADMIN, actions: { create: [SYS, PA], edit: [SYS, PA], delete: [SYS] } },
  pricing:       { view: ALL_ADMIN, actions: { create: [SYS, PA], edit: [SYS, PA] } },
  docxSessions:  { view: ALL_ADMIN, actions: { upload: [SYS, SM] } },
  ingestion:     { view: [SYS] },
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
  if (!allow) return false;
  return allow.includes(role);
}
