export type Role = 'PENSIONER' | 'PFA_ADMIN' | 'PENCOM_OFFICIAL' | 'SYSTEM_ADMIN';

export interface TokenPair { access_token: string; refresh_token: string; expires_in: number }

export type KycStatus = 'UNREGISTERED' | 'PENDING' | 'REVIEW_REQUIRED' | 'VERIFIED' | 'REJECTED';
export const KYC_LABEL: Record<KycStatus, string> = {
  UNREGISTERED: 'Not set up yet', PENDING: 'Not verified yet', REVIEW_REQUIRED: 'Needs review', VERIFIED: 'Verified', REJECTED: 'Didn’t match',
};

export interface Me {
  id: string; full_name: string; email: string | null; phone: string; role: Role;
  pfa_id: string | null; pfa_name: string | null; has_pin: boolean; permissions: string[];
  pensioner: {
    id: string; rsa_pin: string; first_name: string; last_name: string; status: string; kyc_status: KycStatus;
    liveness_valid_until: string | null; monthly_pension_kobo: number; pfa_id: string;
  } | null;
}

export type TxType = 'POOL_FUNDING' | 'DISBURSEMENT' | 'OVERRIDE_DISBURSEMENT' | 'PAYOUT' | 'PAYOUT_REVERSAL' | 'TRANSFER_IN' | 'TRANSFER_OUT' | 'DEPOSIT';
export type TxStatus = 'PENDING' | 'SUCCESS' | 'FAILED' | 'REVERSED';

export interface Transaction {
  id: string; reference: string; type: TxType; status: TxStatus; direction: 'CREDIT' | 'DEBIT';
  amount: number; currency: string; description: string | null; failure_reason: string | null;
  created_at: string; completed_at: string | null;
}

export interface LinkedAccount {
  id: string; type: 'MOBILE_MONEY' | 'BANK'; institution_code: string; institution_name: string;
  account_last4: string; account_name: string; is_default: boolean; auto_payout: boolean; created_at: string;
}

export interface WalletSummary {
  wallet_id: string; balance: number; currency: string; status: string; monthly_pension_kobo: number;
  next_payment_date: string; pfa_name: string; kyc_status: KycStatus; liveness_valid_until: string | null;
  liveness_required: boolean; default_account: LinkedAccount | null; total_received_kobo: number;
  recent: Transaction[];
}

export interface Institution { code: string; name: string; type: 'BANK' | 'MOBILE_MONEY' }

export interface Notification {
  id: string; event: string; title: string; body: string; data: Record<string, unknown>;
  read_at: string | null; created_at: string;
}

export interface Page<T> { items: T[]; next_cursor: string | null }

export type RunStatus = 'PENDING_APPROVAL' | 'APPROVED' | 'PROCESSING' | 'COMPLETED' | 'COMPLETED_WITH_ERRORS' | 'CANCELLED';

export interface Run {
  id: string; pfa_id: string; period: string; scheduled_date: string; trigger: 'MANUAL' | 'SCHEDULED';
  status: RunStatus; created_by: string | null; approved_by: string | null; eligible_count: number;
  skipped_count: number; paid_count: number; failed_count: number; total_amount: number; paid_amount: number;
  created_at: string; completed_at: string | null;
}

export interface RunItem {
  id: string; pensioner_id: string; pensioner_name: string; rsa_pin: string; amount: number;
  status: 'PENDING' | 'PAID' | 'FAILED' | 'SKIPPED'; reason: string | null;
}

export interface Override {
  id: string; pfa_id: string; pensioner_id: string; pensioner_name: string | null; amount: number; reason: string;
  status: 'PENDING_L1' | 'PENDING_L2' | 'EXECUTED' | 'REJECTED'; maker_id: string; l1_checker_id: string | null;
  l2_checker_id: string | null; rejection_reason: string | null; created_at: string;
}

export interface PensionerRecord {
  id: string; pfa_id: string; rsa_pin: string; first_name: string; last_name: string; date_of_birth: string;
  contact_phone: string; nin_masked: string; monthly_pension_kobo: number; status: string; kyc_status: string;
  liveness_valid_until: string | null; registered: boolean; wallet_balance: number | null; created_at: string;
}

export interface Dashboard {
  period: string;
  pensioners: { total: number; active: number; suspended: number; deceased: number; kyc_verified: number;
    liveness_overdue: number; liveness_due_30d: number; monthly_liability_kobo: number };
  money: { disbursed_this_month_kobo: number; payouts_this_month: number; payouts_this_month_kobo: number;
    payouts_pending: number; payouts_failed_30d: number; pool_balance_kobo: number; wallets_balance_kobo: number };
  pending_overrides: number;
  recent_runs: Pick<Run, 'id' | 'pfa_id' | 'period' | 'status' | 'paid_count' | 'failed_count' | 'skipped_count' |
    'paid_amount' | 'total_amount'>[];
}

export interface Flagged {
  pensioner_id: string; name: string; rsa_pin: string; status: string; kyc_status: string;
  liveness_valid_until: string | null; failed_payouts_30d: number; flags: string[];
}

export interface AuditEntry {
  id: number; actor_role: string | null; action: string; entity_type: string; entity_id: string | null;
  new_value: Record<string, unknown> | null; created_at: string; hash: string;
}

// ------------------------------------------------------------------ identity verification (Dojah via backend)
export type IdKind = 'NIN' | 'BVN';

export interface KycNotice {
  version: string; purpose: string; text: string; provider: 'dojah' | 'mock'; environment: 'sandbox' | 'production';
}

export interface KycConsent {
  id: string; id_type: IdKind; notice_version: string; purpose: string; granted_at: string; expires_at: string;
  revoked_at: string | null;
}

export type VerificationStatus = 'PENDING' | 'VERIFIED' | 'REJECTED' | 'REVIEW_REQUIRED' | 'ERROR' | 'CANCELLED';

export interface KycVerification {
  id: string; consent_id: string; id_type: IdKind; identifier_masked: string; provider: string; environment: string;
  status: VerificationStatus; reason_code: string | null; retryable: boolean;
  first_name_match: boolean | null; last_name_match: boolean | null; date_of_birth_match: boolean | null;
  created_at: string; completed_at: string | null;
}
