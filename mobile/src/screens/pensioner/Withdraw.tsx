import React, { useRef, useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { ApiError } from '../../api/client';
import { Wallet } from '../../api/endpoints';
import type { LinkedAccount, Transaction, WalletSummary } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { PinPad } from '../../components/PinPad';
import { Button, Empty, ErrorState, Field, Gap, Loading, Notice, Panel, Screen, T } from '../../components/ui';
import { color, iosPressed, isIOS, radius, ripple, space } from '../../theme';
import { haptic } from '../../utils/haptics';
import { naira, toKobo } from '../../utils/format';
import { useLoad } from '../../utils/useLoad';
import { useStepBack } from '../../utils/useStepBack';

/** Amount -> confirm with PIN -> result. One idempotency key per attempt, reused on network retry. */
export default function Withdraw({ navigation }: any) {
  const { me } = useAuth();
  const { data, error: loadError, retry, retrying } = useLoad(async () => {
    const [w, accts] = await Promise.all([Wallet.summary(), Wallet.accounts()]);
    return { w, accts } as { w: WalletSummary; accts: LinkedAccount[] };
  });
  const [step, setStep] = useState<'amount' | 'pin' | 'done'>('amount');
  const [accountId, setAccountId] = useState<string | null>(null);
  const [amount, setAmount] = useState('');
  const [pin, setPin] = useState('');
  const [pinError, setPinError] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Transaction | null>(null);
  const [uncertain, setUncertain] = useState(false);
  const key = useRef(Wallet.newIdempotencyKey());

  // On the PIN step, back returns to the amount; while money is in flight, back is blocked.
  useStepBack(step === 'pin', () => { if (!busy && !uncertain) { setError(null); setStep('amount'); } });

  if (!data) return <Screen stack>{loadError ? <ErrorState message={loadError} onRetry={retry} retrying={retrying} /> : <Loading />}</Screen>;
  const { w, accts } = data;
  const selected = accts.find((a) => a.id === (accountId ?? accts.find((x) => x.is_default)?.id ?? accts[0]?.id));
  const kobo = toKobo(amount);

  if (w.kyc_status !== 'VERIFIED') return (
    <Screen stack><Empty title="Verify your identity first" body="A one-time NIN or BVN check protects your pension. It takes about a minute."
      action={<Button label="Verify my identity" onPress={() => navigation.replace('VerifyIdentity')} />} /></Screen>
  );
  if (!me?.has_pin) return (
    <Screen stack><Empty title="Set a PIN first" body="Your 4-digit PIN protects every withdrawal."
      action={<Button label="Set PIN" onPress={() => navigation.replace('SetPin')} />} /></Screen>
  );
  if (!accts.length) return (
    <Screen stack><Empty title="Add an account to withdraw to" body="Link your mobile money wallet or bank account in your own name."
      action={<Button label="Add account" onPress={() => navigation.replace('LinkAccount')} />} /></Screen>
  );

  const toPin = () => {
    setError(null);
    if (!kobo || kobo < 10000) { haptic.warn(); return setError('Enter at least ₦100.'); }
    if (kobo > w.balance) { haptic.warn(); return setError(`You can withdraw up to ${naira(w.balance)}.`); }
    key.current = Wallet.newIdempotencyKey();
    setPin('');
    setStep('pin');
  };

  const send = async (p: string) => {
    if (!selected || !kobo) return;
    setBusy(true);
    setError(null);
    try {
      const r = await Wallet.withdraw({ linked_account_id: selected.id, amount_kobo: kobo, pin: p }, key.current);
      setUncertain(false);
      setResult(r);
      if (r.status === 'FAILED') haptic.error(); else haptic.success();
      setStep('done');
    } catch (e) {
      const err = e as ApiError;
      setPin('');
      setPinError((n) => n + 1);
      if (err.code === 'network') {
        setUncertain(true);
        setError('Connection lost. Enter your PIN again to check this withdrawal using the same request.');
      }
      else if (err.code === 'invalid_pin') setError(`Wrong PIN. ${err.details.attempts_left} attempt(s) left.`);
      else setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (step === 'done' && result) {
    const ok = result.status === 'SUCCESS', pending = result.status === 'PENDING';
    return (
      <Screen stack footer={<>
        <Button label="Done" onPress={() => navigation.goBack()} />
        <Button label="View receipt" variant="secondary" onPress={() => navigation.replace('TxDetail', { id: result.id })} />
      </>}>
        <Gap h={space.xl} />
        <View style={[styles.badge, { backgroundColor: ok ? color.creditSoft : pending ? color.indigoSoft : color.dangerSoft }]}>
          <T.Display style={{ color: ok ? color.credit : pending ? color.indigo : color.danger }}>{ok ? '✓' : pending ? '…' : '!'}</T.Display>
        </View>
        <Gap />
        <T.Display>{ok ? 'Money sent' : pending ? 'Sending your money' : 'Withdrawal failed'}</T.Display>
        <T.Lead style={{ marginTop: space.sm }}>
          {ok ? `${naira(result.amount)} is on its way to ${selected?.institution_name} ••${selected?.account_last4}.`
            : pending ? 'Your bank is confirming the transfer. We’ll send you an alert when it lands.'
              : `${result.failure_reason ?? 'The bank declined the transfer.'} Your ${naira(result.amount)} is back in your wallet.`}
        </T.Lead>
      </Screen>
    );
  }

  if (step === 'pin') return (
    <Screen stack>
      <T.Title>Enter your PIN to send</T.Title>
      <Panel style={{ marginTop: space.md, paddingVertical: space.md }}>
        <T.Muted>You’re sending</T.Muted>
        <T.Title style={{ fontVariant: ['tabular-nums'] }}>{naira(kobo!)}</T.Title>
        <T.Body>to {selected?.account_name}</T.Body>
        <T.Muted>{selected?.institution_name} ••{selected?.account_last4}</T.Muted>
      </Panel>
      {error ? <><Gap /><Notice tone="error">{error}</Notice></> : null}
      <PinPad value={pin} disabled={busy} errorKey={pinError} onChange={(v) => { setPin(v); if (v.length === 4) send(v); }} />
      {busy ? <Loading label="Sending" /> : !uncertain ? <Button label="Change amount" variant="quiet" onPress={() => { setError(null); setStep('amount'); }} /> : null}
    </Screen>
  );

  return (
    <Screen stack footer={<Button label="Continue" onPress={toPin} disabled={!kobo} />}>
      <T.Muted>Available</T.Muted>
      <T.Display style={{ fontVariant: ['tabular-nums'] }}>{naira(w.balance)}</T.Display>
      <Gap h={space.lg} />
      {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
      <Field label="Amount (₦)" value={amount} onChangeText={(v) => { setError(null); setAmount(v.replace(/[^\d.,]/g, '')); }}
        keyboardType="decimal-pad" placeholder="0.00" returnKeyType="done" onSubmitEditing={toPin} />
      <View style={styles.chips}>
        {[5_000, 20_000].filter((n) => n * 100 <= w.balance).map((n) => (
          <Chip key={n} label={naira(n * 100).replace('.00', '')} onPress={() => setAmount(String(n))} />
        ))}
        {w.balance >= 10000 ? <Chip label="Everything" onPress={() => setAmount(String(w.balance / 100))} /> : null}
      </View>
      <T.Strong style={{ marginBottom: space.xs }}>Send to</T.Strong>
      <Panel>
        {accts.map((a, i) => {
          const on = a.id === selected?.id;
          return (
            <Pressable key={a.id} onPress={() => { haptic.tap(); setAccountId(a.id); }} accessibilityRole="radio" accessibilityState={{ checked: on }}
              accessibilityLabel={`${a.institution_name} ending ${a.account_last4}, ${a.account_name}`}
              android_ripple={ripple.onLight}
              style={({ pressed }) => [styles.acct, i < accts.length - 1 && styles.line, pressed && isIOS && { backgroundColor: color.wash }]}>
              <View style={[styles.radio, on && styles.radioOn]}>{on ? <View style={styles.radioDot} /> : null}</View>
              <View style={{ flex: 1 }}>
                <T.Strong>{a.institution_name} ••{a.account_last4}</T.Strong>
                <T.Muted>{a.account_name}</T.Muted>
              </View>
            </Pressable>
          );
        })}
      </Panel>
    </Screen>
  );
}

function Chip({ label, onPress }: { label: string; onPress: () => void }) {
  return (
    <Pressable onPress={() => { haptic.tap(); onPress(); }} style={({ pressed }) => [styles.chip, pressed && isIOS && iosPressed]}
      accessibilityRole="button" android_ripple={ripple.onLight}>
      <T.Strong style={{ color: color.indigo }}>{label}</T.Strong>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: -space.sm, marginBottom: space.lg },
  chip: { paddingHorizontal: space.md, minHeight: 44, justifyContent: 'center', borderRadius: 999, borderWidth: 1.5, borderColor: color.indigoSoft, backgroundColor: color.surface, overflow: 'hidden' },
  acct: { flexDirection: 'row', alignItems: 'center', gap: space.md, minHeight: 72, paddingVertical: space.sm, marginHorizontal: -space.md, paddingHorizontal: space.md },
  line: { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: color.line },
  radio: { width: 26, height: 26, borderRadius: 13, borderWidth: 2, borderColor: color.inkMuted, alignItems: 'center', justifyContent: 'center' },
  radioOn: { borderColor: color.indigo },
  radioDot: { width: 13, height: 13, borderRadius: 7, backgroundColor: color.indigo },
  badge: { width: 72, height: 72, borderRadius: radius.lg, alignItems: 'center', justifyContent: 'center' },
});
