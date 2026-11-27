import React, { useMemo, useState } from 'react';
import { Alert, Pressable, StyleSheet, Switch, View } from 'react-native';
import { ApiError } from '../../api/client';
import { Wallet } from '../../api/endpoints';
import type { Institution, LinkedAccount } from '../../api/types';
import { PinPad } from '../../components/PinPad';
import { Button, Choice, Empty, ErrorState, Field, Gap, Loading, Notice, Panel, Pill, Screen, T } from '../../components/ui';
import { color, iosPressed, isIOS, ripple, space } from '../../theme';
import { haptic } from '../../utils/haptics';
import { useLoad } from '../../utils/useLoad';
import { useStepBack } from '../../utils/useStepBack';

export default function Accounts({ navigation }: any) {
  const { data: accts, error, refresh, refreshing, retry, retrying, setData } = useLoad(Wallet.accounts);
  const [pinFor, setPinFor] = useState<LinkedAccount | null>(null);
  const [pin, setPin] = useState('');
  const [pinError, setPinError] = useState(0);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  // Back from the PIN prompt cancels the prompt, not the whole screen.
  useStepBack(!!pinFor, () => { if (!busy) { setPinFor(null); setPin(''); setMsg(null); } });

  const update = async (a: LinkedAccount, body: Parameters<typeof Wallet.updateAccount>[1]) => {
    setMsg(null);
    setBusy(true);
    try {
      await Wallet.updateAccount(a.id, body);
      if (body.auto_payout) haptic.success();
      setPinFor(null);
      refresh();
    } catch (e) {
      setPin('');
      if (pinFor) setPinError((n) => n + 1);
      setMsg((e as ApiError).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = (a: LinkedAccount) => {
    haptic.warn();
    Alert.alert('Remove this account?', `${a.institution_name} ••${a.account_last4} will no longer receive withdrawals.`, [
      { text: 'Keep it', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: async () => {
        try { await Wallet.removeAccount(a.id); setData((accts || []).filter((x) => x.id !== a.id)); refresh(); } catch (e) { setMsg((e as ApiError).message); }
      } },
    ]);
  };

  if (pinFor) return (
    <Screen stack>
      <T.Title>Turn on automatic withdrawal</T.Title>
      <T.Body style={{ marginTop: space.xs }}>Each pension payment will be sent straight to {pinFor.institution_name} ••{pinFor.account_last4}. Enter your PIN to confirm.</T.Body>
      {msg ? <><Gap /><Notice tone="error">{msg}</Notice></> : null}
      <PinPad value={pin} disabled={busy} errorKey={pinError} onChange={(v) => { setPin(v); if (v.length === 4) update(pinFor, { auto_payout: true, pin: v }); }} />
      {busy ? <Loading label="Saving" /> : <Button label="Cancel" variant="quiet" onPress={() => { setPinFor(null); setPin(''); setMsg(null); }} />}
    </Screen>
  );

  const canAdd = !!accts && accts.length < 3;
  return (
    <Screen stack refreshing={refreshing} onRefresh={refresh}
      footer={canAdd ? <Button label="Add an account" onPress={() => navigation.navigate('LinkAccount')} /> : undefined}>
      <T.Body style={{ color: color.inkMuted }}>Withdrawals can only go to accounts in your own name. You can link up to three.</T.Body>
      <Gap />
      {msg || (error && accts) ? <><Notice tone="error">{msg || error}</Notice><Gap /></> : null}
      {!accts ? (error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />) : accts.length === 0 ? (
        <Empty title="No accounts linked" body="Add your OPay, PalmPay, Moniepoint or bank account to receive your money." />
      ) : accts.map((a) => (
        <Panel key={a.id} style={{ marginBottom: space.md, paddingVertical: space.md }}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-start', gap: space.sm }}>
            <View style={{ flex: 1 }}>
              <T.Strong>{a.institution_name} ••{a.account_last4}</T.Strong>
              <T.Muted>{a.account_name}</T.Muted>
            </View>
            {a.is_default ? <Pill label="Main" tone="credit" /> : null}
            <Pill label={a.type === 'MOBILE_MONEY' ? 'Mobile money' : 'Bank'} tone="indigo" />
          </View>
          <View style={styles.line} />
          {a.is_default ? (
            <View style={styles.toggle}>
              <View style={{ flex: 1, paddingRight: space.md }}>
                <T.Strong>Send pension here automatically</T.Strong>
                <T.Muted>On payday, your pension goes straight to this account.</T.Muted>
              </View>
              {/* Platform-native switch: iOS keeps its own white thumb; Android gets a Material-tinted thumb. */}
              <Switch value={a.auto_payout} accessibilityLabel="Send pension here automatically" disabled={busy}
                trackColor={{ true: color.indigo, false: color.line }} thumbColor={isIOS ? undefined : a.auto_payout ? color.indigoSoft : '#fff'}
                ios_backgroundColor={color.line}
                onValueChange={(on) => (on ? (setPin(''), setMsg(null), setPinFor(a)) : update(a, { auto_payout: false }))} />
            </View>
          ) : (
            <Action label="Make this my main account" onPress={() => update(a, { is_default: true })} />
          )}
          <Action label="Remove" tone="danger" onPress={() => remove(a)} />
        </Panel>
      ))}
      {accts && !canAdd ? <T.Muted>You’ve linked the maximum of three accounts. Remove one to add another.</T.Muted> : null}
    </Screen>
  );
}

function Action({ label, onPress, tone = 'indigo' }: { label: string; onPress: () => void; tone?: 'indigo' | 'danger' }) {
  return (
    <Pressable onPress={onPress} accessibilityRole="button" android_ripple={tone === 'danger' ? ripple.danger : ripple.onLight}
      style={({ pressed }) => [styles.action, pressed && isIOS && iosPressed]}>
      <T.Strong style={{ color: tone === 'danger' ? color.danger : color.indigo }}>{label}</T.Strong>
    </Pressable>
  );
}

export function LinkAccount({ navigation }: any) {
  const { data: inst, error: instError, retry, retrying } = useLoad(Wallet.institutions);
  const [kind, setKind] = useState<'MOBILE_MONEY' | 'BANK'>('MOBILE_MONEY');
  const [code, setCode] = useState<string | null>(null);
  const [number, setNumber] = useState('');
  const [resolved, setResolved] = useState<{ account_name: string; name_matches: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const list = useMemo(() => (inst || []).filter((i: Institution) => i.type === kind), [inst, kind]);

  const check = async () => {
    setError(null);
    setResolved(null);
    if (!code) return setError('Choose your provider first.');
    if (!/^\d{10}$/.test(number)) return setError('Account numbers have 10 digits. For mobile money, it’s usually your phone number without the first 0.');
    setBusy(true);
    try {
      const r = await Wallet.resolve(code, number);
      setResolved(r);
      if (r.name_matches) haptic.success(); else haptic.error();
    } catch (e) { setError((e as ApiError).message); } finally { setBusy(false); }
  };

  const save = async () => {
    setBusy(true);
    try { await Wallet.link(code!, number); haptic.success(); navigation.goBack(); } catch (e) { setError((e as ApiError).message); } finally { setBusy(false); }
  };

  const footer = resolved
    ? (resolved.name_matches ? <Button label="Link this account" onPress={save} loading={busy} /> : undefined)
    : <Button label="Check account name" onPress={check} loading={busy} disabled={!code || number.length !== 10} />;

  return (
    <Screen stack footer={footer}>
      <Choice value={kind} onChange={(v) => { setKind(v); setCode(null); setResolved(null); }}
        options={[{ value: 'MOBILE_MONEY', label: 'Mobile money' }, { value: 'BANK', label: 'Bank' }]} />
      <T.Strong style={{ marginBottom: space.xs }}>Provider</T.Strong>
      {!inst ? (instError ? <ErrorState message={instError} onRetry={retry} retrying={retrying} /> : <Loading />) : (
        <View style={styles.grid} accessibilityRole="radiogroup">
          {list.map((i) => {
            const on = i.code === code;
            return (
              <Pressable key={i.code} onPress={() => { haptic.tap(); setCode(i.code); setResolved(null); }} accessibilityRole="radio" accessibilityState={{ checked: on }}
                android_ripple={ripple.onLight}
                style={({ pressed }) => [styles.inst, on && { borderColor: color.indigo, backgroundColor: color.indigoSoft, borderWidth: 2 }, pressed && isIOS && iosPressed]}>
                <T.Strong style={{ textAlign: 'center' }} numberOfLines={2}>{i.name}</T.Strong>
              </Pressable>
            );
          })}
        </View>
      )}
      <Gap />
      <Field label="Account number" value={number} onChangeText={(v) => { setNumber(v.replace(/\D/g, '').slice(0, 10)); setResolved(null); }}
        keyboardType="number-pad" placeholder="10 digits" returnKeyType="done" onSubmitEditing={check}
        hint={kind === 'MOBILE_MONEY' ? 'Usually your phone number without the first 0' : undefined} />
      {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
      {resolved ? (
        <Notice tone={resolved.name_matches ? 'success' : 'error'} title={resolved.account_name}>
          {resolved.name_matches ? 'This account is in your name.' : 'This name doesn’t match yours, so this account can’t be linked.'}
        </Notice>
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  line: { height: StyleSheet.hairlineWidth, backgroundColor: color.line, marginVertical: space.sm },
  toggle: { flexDirection: 'row', alignItems: 'center', minHeight: 56 },
  action: { minHeight: 48, justifyContent: 'center', marginHorizontal: -space.md, paddingHorizontal: space.md, overflow: 'hidden' },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  inst: { width: '48%', minHeight: 64, borderRadius: 12, borderWidth: 1.5, borderColor: color.line, backgroundColor: color.surface, alignItems: 'center', justifyContent: 'center', padding: space.sm, overflow: 'hidden' },
});
