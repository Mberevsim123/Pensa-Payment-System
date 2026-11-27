/**
 * Consented government identity verification (NIN / BVN).
 *
 * The app never talks to Dojah: it sends the number to Pensa, which checks it
 * with Dojah server-side using backend-only keys and compares the result with
 * the pensioner's PFA record. Flow: choose ID → consent notice → enter number → result.
 */
import React, { useEffect, useRef, useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { ApiError } from '../../api/client';
import { Kyc } from '../../api/endpoints';
import type { IdKind, KycConsent, KycStatus, KycVerification } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { Button, ErrorState, Field, Gap, Loading, Notice, Panel, Pill, Screen, T } from '../../components/ui';
import { color, iosPressed, isIOS, radius, ripple, space } from '../../theme';
import { shortDate } from '../../utils/format';
import { haptic } from '../../utils/haptics';
import { useLoad } from '../../utils/useLoad';
import { useStepBack } from '../../utils/useStepBack';

type Step = 'choose' | 'consent' | 'number' | 'checking' | 'result';
const LABEL: Record<IdKind, string> = { NIN: 'National Identification Number', BVN: 'Bank Verification Number' };
const POLL_MS = 3000;

// Called only from verification event handlers and timers.
const nowMs = () => Date.now();

/** Short, plain-language copy for the identity status, shared by Home, Me and Withdraw. */
export function kycPrompt(status: KycStatus | undefined): { tone: 'info' | 'warn' | 'error'; title: string; body: string; action: string } | null {
  switch (status) {
    case 'VERIFIED': case undefined: return null;
    case 'REVIEW_REQUIRED': return { tone: 'warn', title: 'Your identity check needs review',
      body: 'Your BVN matched your name, but we need one more check. Verifying with your NIN is usually instant.', action: 'Verify with NIN' };
    case 'REJECTED': return { tone: 'error', title: 'We couldn’t verify your identity',
      body: 'Your details didn’t match your pension record. Check the number and try again, or contact your PFA.', action: 'Try again' };
    default: return { tone: 'warn', title: 'Verify your identity to get paid',
      body: 'Pensions can only be paid and withdrawn after a one-time NIN or BVN check. It takes about a minute.', action: 'Verify my identity' };
  }
}

const consentUsable = (c: KycConsent, kind: IdKind, version: string) =>
  c.id_type === kind && !c.revoked_at && c.notice_version === version && new Date(c.expires_at).getTime() > Date.now() + 60_000;

export default function VerifyIdentity({ navigation, route }: any) {
  const { me, reload } = useAuth();
  const pfa = me?.pfa_name ?? 'your PFA';
  const { data, error: loadError, retry, retrying } = useLoad(async () => {
    const [notice, consents, history] = await Promise.all([Kyc.notice(), Kyc.consents(), Kyc.verifications()]);
    return { notice, consents, history };
  });
  const [step, setStep] = useState<Step>(route?.params?.kind ? 'consent' : 'choose');
  const [kind, setKind] = useState<IdKind>(route?.params?.kind ?? 'NIN');
  const [consent, setConsent] = useState<KycConsent | null>(null);
  const [number, setNumber] = useState('');
  const [result, setResult] = useState<KycVerification | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = useRef(Kyc.newIdempotencyKey());
  const polling = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => () => { if (polling.current) clearTimeout(polling.current); }, []);

  // Back walks number → consent → choose; blocked while a check is running.
  useStepBack(step === 'consent' || step === 'number' || step === 'checking', () => {
    if (busy || step === 'checking') return;
    setError(null);
    if (step === 'number') setStep('consent');
    else if (step === 'consent') setStep('choose');
  });

  if (!data) return <Screen stack>{loadError ? <ErrorState message={loadError} onRetry={retry} retrying={retrying} /> : <Loading />}</Screen>;
  const { notice } = data;
  const sandbox = notice.provider !== 'dojah' || notice.environment !== 'production';

  const choose = (k: IdKind) => { haptic.tap(); setKind(k); setError(null); setStep('consent'); };

  const accept = async () => {
    setError(null);
    const existing = consent && consentUsable(consent, kind, notice.version)
      ? consent : data.consents.find((c) => consentUsable(c, kind, notice.version));
    if (existing) { setConsent(existing); setStep('number'); return; }
    setBusy(true);
    try {
      const c = await Kyc.consent(kind, notice.version);
      setConsent(c);
      setStep('number');
    } catch (e) {
      haptic.error();
      setError(e instanceof ApiError ? e.message : 'Couldn’t save your consent. Try again.');
    } finally { setBusy(false); }
  };

  const finish = async (v: KycVerification) => {
    setResult(v);
    setStep('result');
    if (v.status === 'VERIFIED') haptic.success(); else haptic.error();
    reload().catch(() => {});
  };

  // A check already running (e.g. started on another device, or an interrupted request): poll until it completes.
  const waitForPending = async (deadline = nowMs() + 130_000) => {
    setStep('checking');
    try {
      const latest = (await Kyc.verifications())[0];
      if (latest && latest.status !== 'PENDING') return finish(latest);
    } catch { /* keep polling; the network may be flaky */ }
    if (nowMs() > deadline) {
      setStep('number');
      setError('The check is taking longer than expected. Please try again in a few minutes.');
      return;
    }
    polling.current = setTimeout(() => waitForPending(deadline), POLL_MS);
  };

  const submit = async () => {
    setError(null);
    if (!/^\d{11}$/.test(number)) { haptic.warn(); return setError(`Your ${kind} has 11 digits.`); }
    if (!consent) return setStep('consent');
    setBusy(true);
    setStep('checking');
    try {
      finish(await Kyc.verify(kind, consent.id, number, key.current));
    } catch (e) {
      const err = e instanceof ApiError ? e : null;
      setStep('number');
      if (err?.code === 'network') {
        // Same key on retry: the server returns the original result instead of checking twice.
        setError('Connection lost. Tap Verify again — you won’t be checked twice.');
      } else if (err?.code === 'consent_required') {
        setConsent(null); setStep('consent');
        setError('Please confirm your consent again to continue.');
      } else if (err?.code === 'verification_in_progress') {
        waitForPending();
      } else {
        key.current = Kyc.newIdempotencyKey();
        haptic.error();
        setError(err?.message ?? 'Something went wrong. Please try again.');
      }
    } finally { setBusy(false); }
  };

  const startOver = (k: IdKind = kind) => {
    key.current = Kyc.newIdempotencyKey();
    setResult(null); setNumber(''); setError(null); setKind(k); setStep('consent');
  };

  // ---------------------------------------------------------------- already verified
  if (step === 'choose' && me?.pensioner?.kyc_status === 'VERIFIED') {
    const last = data.history.find((h) => h.status === 'VERIFIED');
    return (
      <Screen stack footer={<Button label="Done" onPress={() => navigation.goBack()} />}>
        <Badge tone="ok" />
        <T.Display>Your identity is verified</T.Display>
        <T.Lead style={{ marginTop: space.sm }}>You don’t need to do anything else. Your pension can be paid and withdrawn.</T.Lead>
        {last ? <><Gap /><Panel style={{ paddingVertical: space.md }}>
          <T.Muted>Verified with</T.Muted><T.Strong>{last.id_type} {last.identifier_masked}</T.Strong>
          {last.completed_at ? <T.Muted>on {shortDate(last.completed_at)}</T.Muted> : null}
        </Panel></> : null}
      </Screen>
    );
  }

  // ---------------------------------------------------------------- choose
  if (step === 'choose') return (
    <Screen stack>
      <T.Display>Verify your identity</T.Display>
      <T.Lead style={{ marginTop: space.sm }}>A one-time check that keeps your pension going to you and no one else.</T.Lead>
      <Gap h={space.lg} />
      <T.Strong style={{ marginBottom: space.sm }}>Which number do you have?</T.Strong>
      <Option title="NIN" subtitle="On your NIN slip or national ID card. Usually confirmed straight away." badge="Recommended" onPress={() => choose('NIN')} />
      <Option title="BVN" subtitle="Dial *565*0# from the phone linked to your bank. May need an extra check." onPress={() => choose('BVN')} />
    </Screen>
  );

  // ---------------------------------------------------------------- consent
  if (step === 'consent') return (
    <Screen stack footer={<>
      <Button label="I agree, continue" onPress={accept} loading={busy} />
      <Button label="Not now" variant="quiet" onPress={() => navigation.goBack()} />
    </>}>
      <T.Muted>Step 1 of 2</T.Muted>
      <T.Display>Your permission</T.Display>
      <Gap />
      {sandbox ? <><Notice tone="warn" title="Test mode">This server uses a test identity service. Results are not real checks.</Notice><Gap /></> : null}
      <Panel style={{ paddingVertical: space.md, gap: space.sm }}>
        <T.Body>{notice.text}</T.Body>
        <View style={{ flexDirection: 'row', gap: space.sm, flexWrap: 'wrap' }}>
          <Pill label={`Checks your ${kind}`} tone="indigo" />
          <Pill label={notice.provider === 'dojah' ? 'Checked by Dojah' : 'Test provider'} />
        </View>
      </Panel>
      <T.Muted style={{ marginTop: space.md }}>
        Your permission lasts for this check and can be withdrawn at any time. Notice version {notice.version}.
      </T.Muted>
      {error ? <><Gap /><Notice tone="error">{error}</Notice></> : null}
    </Screen>
  );

  // ---------------------------------------------------------------- number / checking
  if (step === 'number' || step === 'checking') {
    const checking = step === 'checking';
    return (
      <Screen stack footer={<Button label={`Verify my ${kind}`} onPress={submit} loading={busy || checking} disabled={number.length !== 11} />}>
        <T.Muted>Step 2 of 2</T.Muted>
        <T.Display>Enter your {kind}</T.Display>
        <T.Body style={{ color: color.inkMuted, marginTop: space.xs, marginBottom: space.lg }}>
          Use the {kind} {pfa} has on record for you. We compare it with your name and date of birth.
        </T.Body>
        {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
        <Field label={LABEL[kind]} value={number} editable={!checking} autoFocus
          onChangeText={(v) => { setError(null); setNumber(v.replace(/\D/g, '').slice(0, 11)); }}
          keyboardType="number-pad" placeholder="11 digits" textContentType="none" autoComplete="off"
          hint={kind === 'BVN' ? 'Dial *565*0# to get your BVN' : 'Printed on your NIN slip or ID card'}
          returnKeyType="done" onSubmitEditing={submit} />
        {checking ? <><Loading label="Checking your identity" /><T.Muted style={{ textAlign: 'center' }}>Checking with the national records… this can take a few seconds.</T.Muted></> : null}
      </Screen>
    );
  }

  // ---------------------------------------------------------------- result
  const r = result!;
  const ok = r.status === 'VERIFIED';
  const review = r.status === 'REVIEW_REQUIRED';
  const temporary = r.status === 'ERROR' && r.retryable;
  const title = ok ? 'Identity verified' : review ? 'We need one more check' : r.status === 'REJECTED' ? 'Details didn’t match'
    : temporary ? 'The check service is busy' : r.status === 'CANCELLED' ? 'Check stopped' : 'We couldn’t finish the check';
  const body = ok ? 'Thank you. Your pension can now be paid into your wallet and withdrawn.'
    : review ? (r.id_type === 'BVN'
      ? 'Your BVN matched your name, but it doesn’t confirm your date of birth. Verify with your NIN to finish straight away.'
      : `Your record needs a manual check. Please contact ${pfa}.`)
    : r.status === 'REJECTED' ? `The ${r.id_type} you entered doesn’t match your pension record. Check the number, or contact ${pfa} if your details have changed.`
    : temporary ? 'Nothing is wrong with your details. Please try again in a few minutes.'
    : r.status === 'CANCELLED' ? 'Your details or permission changed while we were checking. Please start again.'
    : `Identity checks are unavailable right now. Please try later or contact ${pfa}.`;

  const leave = () => navigation.goBack();
  const footer = ok ? <Button label="Done" onPress={leave} />
    : review && r.id_type === 'BVN' ? <><Button label="Verify with NIN" onPress={() => startOver('NIN')} /><Button label="Later" variant="quiet" onPress={leave} /></>
    : r.status === 'REJECTED' || temporary || r.status === 'CANCELLED'
      ? <><Button label="Try again" onPress={() => startOver()} /><Button label="Later" variant="quiet" onPress={leave} /></>
      : <Button label="Close" onPress={leave} />;

  return (
    <Screen stack footer={footer}>
      <Badge tone={ok ? 'ok' : review || temporary ? 'wait' : 'bad'} />
      <T.Display>{title}</T.Display>
      <T.Lead style={{ marginTop: space.sm }}>{body}</T.Lead>
      {r.status === 'REJECTED' && r.first_name_match !== null ? (
        <><Gap /><Panel style={{ paddingVertical: space.sm }}>
          <Check label="First name" ok={r.first_name_match} />
          <Check label="Surname" ok={r.last_name_match} />
          <Check label="Date of birth" ok={r.date_of_birth_match} />
        </Panel></>
      ) : null}
      <T.Muted style={{ marginTop: space.md }}>{r.id_type} {r.identifier_masked}</T.Muted>
    </Screen>
  );
}

function Option({ title, subtitle, badge, onPress }: { title: string; subtitle: string; badge?: string; onPress: () => void }) {
  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel={`${title}${badge ? `, ${badge}` : ''}. ${subtitle}`}
      android_ripple={ripple.onLight} style={({ pressed }) => [styles.option, pressed && isIOS && iosPressed]}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: space.sm }}>
        <T.Title style={{ flex: 1 }}>{title}</T.Title>
        {badge ? <Pill label={badge} tone="credit" /> : null}
      </View>
      <T.Muted>{subtitle}</T.Muted>
    </Pressable>
  );
}

function Check({ label, ok }: { label: string; ok: boolean | null }) {
  const text = ok === true ? 'Matches' : ok === false ? 'Doesn’t match' : 'Not checked';
  return (
    <View style={styles.check} accessible accessibilityLabel={`${label}: ${text}`}>
      <T.Body style={{ flex: 1 }}>{label}</T.Body>
      <T.Strong style={{ color: ok === true ? color.credit : ok === false ? color.danger : color.inkMuted }}>{text}</T.Strong>
    </View>
  );
}

function Badge({ tone }: { tone: 'ok' | 'wait' | 'bad' }) {
  const [bg, fg, glyph] = tone === 'ok' ? [color.creditSoft, color.credit, '✓'] : tone === 'wait' ? [color.marigoldSoft, color.warnInk, '…'] : [color.dangerSoft, color.danger, '!'];
  return (
    <View style={[styles.badge, { backgroundColor: bg }]} importantForAccessibility="no-hide-descendants">
      <T.Display style={{ color: fg }}>{glyph}</T.Display>
    </View>
  );
}

const styles = StyleSheet.create({
  option: {
    backgroundColor: color.surface, borderRadius: radius.md, borderWidth: 1.5, borderColor: color.line, padding: space.md,
    marginBottom: space.sm, gap: space.xs, overflow: 'hidden', minHeight: 88,
  },
  check: { flexDirection: 'row', alignItems: 'center', minHeight: 48 },
  badge: { width: 72, height: 72, borderRadius: radius.lg, alignItems: 'center', justifyContent: 'center', marginTop: space.lg, marginBottom: space.md },
});
