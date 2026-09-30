// Shared role constants and types used by both App.tsx and ProtectedRoute.tsx.
// Keeping this in its own module avoids circular imports between the two.

export const ROLES = {
  SALES: "SALES",
  PRODUCT_ADMIN: "PRODUCT_ADMIN",
  SALES_MANAGER: "SALES_MANAGER",
  SYSTEM_ADMIN: "SYSTEM_ADMIN",
} as const;

export type Role = (typeof ROLES)[keyof typeof ROLES];

// Roles allowed to use the Admin Portal. SALES is excluded -- those users
// must use the Sales Portal instead.
export const ADMIN_PORTAL_ROLES: Role[] = [
  ROLES.PRODUCT_ADMIN,
  ROLES.SALES_MANAGER,
  ROLES.SYSTEM_ADMIN,
];