import * as Crypto from 'expo-crypto';
import { api } from './client';
import type {
  AuditEntry, Dashboard, Flagged, IdKind, Institution, KycConsent, KycNotice, KycVerification, LinkedAccount, Me,
  Notification, Override, Page, PensionerRecord, Run, RunItem, TokenPair, Transaction, WalletSummary,
} from './types';

export const Auth = {
  login: (identifier: string, password: string) =>
    api<TokenPair>('/auth/login', { method: 'POST', auth: false, body: { identifier, password } }),
  register: (body: { phone: string; password: string }) =>
    api<TokenPair>('/auth/register', { method: 'POST', auth: false, body }),
  me: () => api<Me>('/auth/me'),
  logout: () => api<void>('/auth/logout', { method: 'POST' }),
  setPin: (password: string, pin: string) => api<void>('/auth/pin', { method: 'PUT', body: { password, pin } }),
};

export const Liveness = {
  challenge: () => api<{ challenge_id: string; actions: string[]; expires_at: string }>('/identity/liveness/challenge', { method: 'POST' }),
  verify: (challenge_id: string, frames: string[]) =>
    api<{ passed: boolean; score: number; valid_until: string | null; attempts_left: number }>(
      '/identity/liveness/verify', { method: 'POST', body: { challenge_id, frames } }),
};

/**
 * Government identity verification. The backend calls Dojah with its own keys;
 * the app only ever talks to Pensa and never holds provider credentials.
 */
export const Kyc = {
  notice: () => api<KycNotice>('/identity/kyc/notice'),
  consents: () => api<KycConsent[]>('/identity/kyc/consents'),
  consent: (id_type: IdKind, notice_version: string) =>
    api<KycConsent>('/identity/kyc/consents', { method: 'POST', body: { id_type, notice_version, accepted: true } }),
  /** idempotencyKey: one per attempt, reused if the network drops so the check isn't run (or billed) twice. */
  verify: (kind: IdKind, consent_id: string, id_number: string, idempotencyKey: string) =>
    api<KycVerification>(`/identity/kyc/verifications/${kind.toLowerCase()}`, {
      method: 'POST', body: { consent_id, id_number }, headers: { 'Idempotency-Key': idempotencyKey },
    }),
  verifications: () => api<KycVerification[]>('/identity/kyc/verifications'),
  newIdempotencyKey: () => Crypto.randomUUID().replace(/-/g, ''),
};

export const Wallet = {
  summary: () => api<WalletSummary>('/wallet'),
  transactions: (cursor?: string | null) => api<Page<Transaction>>('/wallet/transactions', { query: { cursor, limit: 25 } }),
  transaction: (id: string) => api<Transaction>(`/wallet/transactions/${id}`),
  institutions: () => api<Institution[]>('/wallet/institutions'),
  resolve: (institution_code: string, account_number: string) =>
    api<{ account_name: string; name_matches: boolean }>('/wallet/linked-accounts/resolve', { method: 'POST', body: { institution_code, account_number } }),
  accounts: () => api<LinkedAccount[]>('/wallet/linked-accounts'),
  link: (institution_code: string, account_number: string) =>
    api<LinkedAccount>('/wallet/linked-accounts', { method: 'POST', body: { institution_code, account_number, make_default: true } }),
  updateAccount: (id: string, body: { is_default?: boolean; auto_payout?: boolean; pin?: string }) =>
    api<LinkedAccount>(`/wallet/linked-accounts/${id}`, { method: 'PATCH', body }),
  removeAccount: (id: string) => api<void>(`/wallet/linked-accounts/${id}`, { method: 'DELETE' }),
  deposit: (body: { email: string; amount_kobo: number }, idempotencyKey: string) =>
    api<{ reference: string; status: string; authorization_url: string | null }>('/wallet/deposits', { method: 'POST', body, headers: { 'Idempotency-Key': idempotencyKey } }),
  verifyDeposit: (reference: string) => api<{ reference: string; status: string }>(`/wallet/deposits/${encodeURIComponent(reference)}/verify`, { method: 'POST' }),
  transferRecipient: (phone: string) => api<{ id: string; name: string }>('/wallet/transfer-recipient', { method: 'POST', body: { phone } }),
  transfer: (body: { phone: string; recipient_id: string; amount_kobo: number; pin: string }, idempotencyKey: string) =>
    api<Transaction>('/wallet/transfers', { method: 'POST', body, headers: { 'Idempotency-Key': idempotencyKey } }),
  /** idempotencyKey must be generated once per user intent and reused on retry. */
  withdraw: (body: { linked_account_id: string; amount_kobo: number; pin: string }, idempotencyKey: string) =>
    api<Transaction>('/wallet/withdrawals', { method: 'POST', body, headers: { 'Idempotency-Key': idempotencyKey } }),
  newIdempotencyKey: () => Crypto.randomUUID(),
};

export const Inbox = {
  list: (cursor?: string | null) => api<Page<Notification> & { unread: number }>('/notifications', { query: { cursor } }),
  markAllRead: () => api<{ updated: number }>('/notifications/read', { method: 'POST', body: {} }),
  registerPush: (token: string, platform: string) => api<void>('/notifications/push-tokens', { method: 'POST', body: { token, platform } }),
};

export const Admin = {
  dashboard: () => api<Dashboard>('/admin/dashboard'),
  flagged: () => api<Flagged[]>('/admin/flagged', { query: { limit: 50 } }),
  pfas: () => api<{ id: string; code: string; name: string; pay_day: number }[]>('/admin/pfas'),
  runs: () => api<Run[]>('/admin/disbursements/runs', { query: { limit: 30 } }),
  run: (id: string) => api<Run>(`/admin/disbursements/runs/${id}`),
  runItems: (id: string, status?: string[]) => api<Page<RunItem>>(`/admin/disbursements/runs/${id}/items`, { query: { status, limit: 100 } }),
  createRun: (period: string, pfa_id?: string) => api<Run>('/admin/disbursements/runs', { method: 'POST', body: { period, pfa_id } }),
  approveRun: (id: string) => api<Run>(`/admin/disbursements/runs/${id}/approve`, { method: 'POST' }),
  executeRun: (id: string) => api<Run>(`/admin/disbursements/runs/${id}/execute`, { method: 'POST' }),
  cancelRun: (id: string) => api<Run>(`/admin/disbursements/runs/${id}/cancel`, { method: 'POST' }),
  overrides: (status?: string) => api<Override[]>('/admin/disbursements/overrides', { query: { status } }),
  createOverride: (pensioner_id: string, amount_kobo: number, reason: string) =>
    api<Override>('/admin/disbursements/overrides', { method: 'POST', body: { pensioner_id, amount_kobo, reason } }),
  decideOverride: (id: string, approve: boolean, comment?: string) =>
    api<Override>(`/admin/disbursements/overrides/${id}/decision`, { method: 'POST', body: { approve, comment } }),
  pensioners: (q?: string, cursor?: string | null) =>
    api<Page<PensionerRecord>>('/admin/pensioners', { query: { q, cursor, limit: 30 } }),
  pensioner: (id: string) => api<PensionerRecord>(`/admin/pensioners/${id}`),
  enroll: (body: Record<string, unknown>) => api<PensionerRecord>('/admin/pensioners', { method: 'POST', body }),
  setStatus: (id: string, status: string, reason: string) =>
    api<PensionerRecord>(`/admin/pensioners/${id}/status`, { method: 'PATCH', body: { status, reason } }),
  audit: (before_id?: number) => api<AuditEntry[]>('/admin/audit', { query: { before_id, limit: 40 } }),
  verifyAudit: () => api<{ valid: boolean; checked: number; broken_at_id?: number }>('/admin/audit/verify'),
};
