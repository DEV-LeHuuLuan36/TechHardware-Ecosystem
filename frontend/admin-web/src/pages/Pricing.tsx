/** Pricing.tsx — T1.3 backward-compatible entry point.
 *
 * The route /pricing maps to PolicyManager (UC-P05, P06).
 * Old Pricing.tsx code is superseded by pages/admin/PolicyManager.tsx.
 * This file is kept as a re-export for any hardcoded imports.
 */
export { PolicyManager as Pricing } from './admin/PolicyManager';
export { default } from './admin/PolicyManager';
