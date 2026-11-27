import React, { useEffect, useRef, useState } from 'react';
import { Alert, View } from 'react-native';
import type { TextInputInstance } from 'react-native';
import { ApiError } from '../../api/client';
import { Admin } from '../../api/endpoints';
import { KYC_LABEL, type KycStatus, type PensionerRecord } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { DateField, emptyDate, toIsoDate } from '../../components/DateInputs';
import {
  Button, Choice, Empty, ErrorState, Field, Gap, KeyValue, Loading, Notice, Panel, Pill, Row, Screen, ScreenHeader, SearchField, Section, T,
} from '../../components/ui';
import { color, space } from '../../theme';
import { haptic } from '../../utils/haptics';
import { naira, shortDate, toKobo } from '../../utils/format';
import { useLoad } from '../../utils/useLoad';
import { AccountButton } from './Overview';

export default function Pensioners({ navigation }: any) {
  const { can } = useAuth();
  const [q, setQ] = useState('');
  const [items, setItems] = useState<PensionerRecord[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [state, setState] = useState<'idle' | 'searching' | 'more'>('searching');
  const seq = useRef(0);

  const search = async (more = false) => {
    const id = ++seq.current;  // ignore responses that arrive after a newer query
    setState(more ? 'more' : 'searching');
    try {
      const page = await Admin.pensioners(q.trim() || undefined, more ? cursor : null);
      if (id !== seq.current) return;
      setItems((prev) => (more && prev ? [...prev, ...page.items] : page.items));
      setCursor(page.next_cursor);
      setError(null);
    } catch (e) {
      if (id === seq.current) setError((e as ApiError).message);
    } finally {
      if (id === seq.current) setState('idle');
    }
  };
  useEffect(() => {
    const t = setTimeout(() => search(), 300);  // debounce typing
    return () => clearTimeout(t);
  }, [q]);  // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Screen>
      <ScreenHeader title="Pensioners" accessory={<View style={{ flexDirection: 'row', alignItems: 'center', gap: space.sm }}>
        {can('pensioner:enroll') ? <Button label="Enrol" variant="secondary" compact onPress={() => navigation.navigate('Enroll')} /> : null}
        <AccountButton navigation={navigation} />
      </View>} />
      <SearchField value={q} onChangeText={setQ} placeholder="Surname or RSA PIN (PEN…)" busy={state === 'searching' && !!items} />
      {!items ? (error ? <ErrorState message={error} onRetry={() => search()} /> : <Loading />) : (
        <>
          {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
          {items.length === 0 ? <Empty title="No pensioners found" body={q ? 'Check the spelling, or search by RSA PIN.' : undefined} /> : (
            <Panel>
              {items.map((p, i) => (
                <Row key={p.id} title={`${p.first_name} ${p.last_name}`} subtitle={`${p.rsa_pin} · ${p.registered ? 'On Pensa' : 'Not set up yet'}`}
                  right={p.status !== 'ACTIVE' ? <Pill label={p.status === 'SUSPENDED' ? 'Suspended' : 'Deceased'} tone="danger" /> : undefined}
                  value={p.status === 'ACTIVE' ? naira(p.monthly_pension_kobo) : undefined} last={i === items.length - 1}
                  onPress={() => navigation.navigate('PensionerDetail', { id: p.id })} />
              ))}
            </Panel>
          )}
        </>
      )}
      {cursor ? <><Gap /><Button label="Show more" variant="secondary" onPress={() => search(true)} loading={state === 'more'} /></> : null}
    </Screen>
  );
}

const STATUS_LABEL: Record<string, string> = { ACTIVE: 'Active', SUSPENDED: 'Suspended', DECEASED: 'Deceased' };

export function PensionerDetail({ route }: any) {
  const { can } = useAuth();
  const { data: p, error, refresh, refreshing, retry, retrying } = useLoad(() => Admin.pensioner(route.params.id));
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState('');
  const [msg, setMsg] = useState<{ tone: 'error' | 'success'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const reasonRef = useRef<TextInputInstance>(null);
  if (!p) return <Screen stack>{error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />}</Screen>;

  const changeStatus = (status: string, label: string) => {
    haptic.warn();
    Alert.alert(`${label}?`, `${p.first_name} ${p.last_name} will ${status === 'ACTIVE' ? 'be able to receive and withdraw money again' : 'stop receiving pensions and cannot withdraw'}.`, [
      { text: 'Cancel', style: 'cancel' },
      { text: label, style: status === 'ACTIVE' ? 'default' : 'destructive', onPress: async () => {
        try { await Admin.setStatus(p.id, status, `${label} via mobile back-office`); haptic.success(); refresh(); } catch (e) { setMsg({ tone: 'error', text: (e as ApiError).message }); }
      } },
    ]);
  };

  const requestOverride = async () => {
    const k = toKobo(amount);
    if (!k) return setMsg({ tone: 'error', text: 'Enter an amount.' });
    if (reason.trim().length < 10) return setMsg({ tone: 'error', text: 'Explain the reason in at least 10 characters.' });
    setBusy(true);
    try {
      await Admin.createOverride(p.id, k, reason.trim());
      haptic.success();
      setAmount(''); setReason('');
      setMsg({ tone: 'success', text: 'Request sent for approval.' });
    } catch (e) { haptic.error(); setMsg({ tone: 'error', text: (e as ApiError).message }); } finally { setBusy(false); }
  };

  return (
    <Screen stack refreshing={refreshing} onRefresh={refresh}>
      <T.Display>{p.first_name} {p.last_name}</T.Display>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: space.sm, marginTop: space.xs }}>
        <Pill label={STATUS_LABEL[p.status] ?? p.status} tone={p.status === 'ACTIVE' ? 'credit' : 'danger'} />
        <T.Muted>{p.rsa_pin}</T.Muted>
      </View>
      <Gap />
      <Panel>
        <KeyValue k="On Pensa" v={p.registered ? 'Yes' : 'Not set up yet'} />
        <KeyValue k="Identity" v={KYC_LABEL[p.kyc_status as KycStatus] ?? p.kyc_status} />
        <KeyValue k="Proof of life until" v={shortDate(p.liveness_valid_until)} />
        <KeyValue k="Monthly pension" v={naira(p.monthly_pension_kobo)} />
        <KeyValue k="Wallet balance" v={p.wallet_balance == null ? '—' : naira(p.wallet_balance)} />
        <KeyValue k="NIN" v={p.nin_masked} />
        <KeyValue k="Date of birth" v={shortDate(p.date_of_birth)} />
        <KeyValue k="Phone" v={p.contact_phone} last />
      </Panel>
      {msg ? <><Gap /><Notice tone={msg.tone}>{msg.text}</Notice></> : null}

      {can('override:create') && p.registered && p.status === 'ACTIVE' ? (
        <Section title="Request a manual payment">
          <T.Muted style={{ marginBottom: space.sm }}>For arrears or corrections. Needs PFA and PenCom approval before money moves.</T.Muted>
          <Field label="Amount (₦)" value={amount} onChangeText={setAmount} keyboardType="decimal-pad"
            returnKeyType="next" onSubmitEditing={() => reasonRef.current?.focus()} />
          <Field ref={reasonRef} label="Reason" value={reason} onChangeText={setReason} multiline placeholder="e.g. Arrears for March 2026 underpayment" />
          <Button label="Send for approval" onPress={requestOverride} loading={busy} />
        </Section>
      ) : null}

      {can('pensioner:update_status') && p.status !== 'DECEASED' ? (
        <Section title="Account status">
          {p.status === 'ACTIVE'
            ? <Button label="Suspend payments" variant="danger" onPress={() => changeStatus('SUSPENDED', 'Suspend payments')} />
            : <Button label="Restore payments" variant="secondary" onPress={() => changeStatus('ACTIVE', 'Restore payments')} />}
          <Gap h={space.sm} />
          <Button label="Record death" variant="quiet" onPress={() => changeStatus('DECEASED', 'Record death')} />
        </Section>
      ) : null}
    </Screen>
  );
}

type Form = { rsa_pin: string; first_name: string; last_name: string; contact_phone: string; nin: string; bvn: string; monthly: string };
type Key = keyof Form;
const ORDER: Key[] = ['rsa_pin', 'first_name', 'last_name', 'contact_phone', 'nin', 'bvn', 'monthly'];

export function Enroll({ navigation }: any) {
  const { me } = useAuth();
  const { data: pfas } = useLoad(Admin.pfas);
  const [f, setF] = useState<Form>({ rsa_pin: 'PEN', first_name: '', last_name: '', contact_phone: '', nin: '', bvn: '', monthly: '' });
  const [dob, setDob] = useState(emptyDate);
  const [pfaId, setPfaId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const refs = useRef<Partial<Record<Key, TextInputInstance | null>>>({});
  const set = (k: Key) => (v: string) => setF({ ...f, [k]: v });
  const nextAfter = (k: Key) => () => {
    if (k === 'last_name') return refs.current.contact_phone?.focus();  // DOB sits between; phone is the next keyboard field
    const i = ORDER.indexOf(k);
    refs.current[ORDER[i + 1]]?.focus();
  };
  const field = (k: Key) => ({
    // React invokes this callback when the input mounts, never during render.
    // eslint-disable-next-line react-hooks/refs
    ref: (r: TextInputInstance | null) => { refs.current[k] = r; },
    value: f[k], onChangeText: set(k), onSubmitEditing: nextAfter(k), returnKeyType: (k === 'monthly' ? 'done' : 'next') as 'done' | 'next',
    submitBehavior: (k === 'monthly' ? 'blurAndSubmit' : 'submit') as 'blurAndSubmit' | 'submit',
  });

  const submit = async () => {
    setError(null);
    const kobo = toKobo(f.monthly);
    const iso = toIsoDate(dob);
    if (!iso) return setError('Enter a valid date of birth.');
    if (!kobo) return setError('Enter the monthly pension amount.');
    setBusy(true);
    try {
      const p = await Admin.enroll({
        pfa_id: me?.pfa_id ? undefined : pfaId ?? pfas?.[0]?.id, rsa_pin: f.rsa_pin.toUpperCase(), first_name: f.first_name,
        last_name: f.last_name, date_of_birth: iso, contact_phone: f.contact_phone, nin: f.nin, bvn: f.bvn || undefined,
        monthly_pension_kobo: kobo,
      });
      haptic.success();
      navigation.replace('PensionerDetail', { id: p.id });
    } catch (e) { haptic.error(); setError((e as ApiError).message); } finally { setBusy(false); }
  };

  return (
    <Screen stack footer={<Button label="Enrol pensioner" onPress={submit} loading={busy} />}>
      <T.Body style={{ color: color.inkMuted, marginBottom: space.md }}>
        The pensioner can set up Pensa once these details match their NIN or BVN.
      </T.Body>
      {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
      {!me?.pfa_id && pfas && pfas.length > 1 ? <Choice value={pfaId ?? pfas[0].id} onChange={setPfaId} options={pfas.map((p) => ({ value: p.id, label: p.code }))} /> : null}
      <Field label="RSA PIN" {...field('rsa_pin')} autoCapitalize="characters" autoCorrect={false} placeholder="PEN123456789012" />
      <Field label="First name" {...field('first_name')} autoCapitalize="words" textContentType="givenName" autoComplete="off" />
      <Field label="Surname" {...field('last_name')} autoCapitalize="words" textContentType="familyName" autoComplete="off" />
      <DateField label="Date of birth" value={dob} onChange={setDob} onDone={() => refs.current.contact_phone?.focus()} />
      <Field label="Phone" {...field('contact_phone')} keyboardType="phone-pad" autoComplete="off" />
      <Field label="NIN" {...field('nin')} keyboardType="number-pad" />
      <Field label="BVN (optional)" {...field('bvn')} keyboardType="number-pad" />
      <Field label="Monthly pension (₦)" {...field('monthly')} keyboardType="decimal-pad" onSubmitEditing={submit} />
    </Screen>
  );
}
