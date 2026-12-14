/**
 * Shared status labels for the data-session / document workflows.
 *
 * The backend speaks English enum values (`Current`, `PendingApproval`,
 * …). The portal must never render those raw — a Vietnamese operator
 * should read "Hiện tại", not "Current".
 */

/** Maps a backend session status to a stable i18n key suffix. */
export function sessionStatusKey(status: string | null | undefined): string {
  switch (status) {
    case 'PendingApproval':
      return 'pending';
    case 'Approved':
      return 'approved';
    case 'Rejected':
      return 'rejected';
    case 'Current':
      return 'current';
    case 'Superseded':
      return 'superseded';
    default:
      return 'unknown';
  }
}

/** Maps a backend document/policy status to a stable i18n key suffix. */
export function documentStatusKey(status: string | null | undefined): string {
  switch (status) {
    case 'Draft':
      return 'draft';
    case 'PendingApproval':
      return 'pendingApproval';
    case 'Approved':
    case 'Current':
      return 'approved';
    case 'Rejected':
      return 'rejected';
    case 'Superseded':
      return 'superseded';
    case 'Expired':
      return 'expired';
    default:
      return 'expired';
  }
}

/** i18n keys for price-list / discount-policy status badges. */
export const POLICY_STATUS_LABEL_KEY: Record<string, string> = {
  Draft: 'policyManager.statusDraft',
  PendingApproval: 'policyManager.statusPendingApproval',
  Approved: 'policyManager.statusApproved',
  Rejected: 'policyManager.statusRejected',
  Superseded: 'policyManager.statusSuperseded',
  Expired: 'policyManager.statusExpired',
};
