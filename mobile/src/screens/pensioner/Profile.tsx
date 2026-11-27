import Constants from 'expo-constants';
import React, { useState } from 'react';
import { Alert } from 'react-native';
import { ApiError } from '../../api/client';
import { Auth, Inbox } from '../../api/endpoints';
import { KYC_LABEL, type Role } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { PinPad } from '../../components/PinPad';
import { Button, Empty, ErrorState, Field, Gap, KeyValue, Loading, Notice, Panel, Row, Screen, ScreenHeader, Section, T } from '../../components/ui';
import { color, space } from '../../theme';
import { haptic } from '../../utils/haptics';
import { dateTime, naira, shortDate } from '../../utils/format';
import { useLoad } from '../../utils/useLoad';
import { useStepBack } from '../../utils/useStepBack';

const ROLE: Record<Role, string> = {
  PENSIONER: 'Pensioner', PFA_ADMIN: 'PFA administrator', PENCOM_OFFICIAL: 'PenCom official', SYSTEM_ADMIN: 'System administrator',
};
const version = Constants.expoConfig?.version ?? '';

/** Sign-out is confirmed: an accidental tap would force an older user through a full re-login. */
function useConfirmSignOut() {
  const { signOut } = useAuth();
  return () => {
    haptic.warn();
    Alert.alert('Sign out of Pensa?', 'You’ll need your password to sign in again.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Sign out', style: 'destructive', onPress: signOut },
    ]);
  };
}

/** Pensioner "Me" tab: one hub for pension details, money settings and security. */
export default function Profile({ navigation }: any) {
  const { me } = useAuth();
  const confirmSignOut = useConfirmSignOut();
  if (!me) return null;
  const p = me.pensioner;
  return (
    <Screen>
      <ScreenHeader title={me.full_name} eyebrow={me.pfa_name ?? undefined} />
      {p ? (
        <>
          <Section title="Pension details">
            <Panel>
              <KeyValue k="RSA PIN" v={p.rsa_pin} />
              <KeyValue k="Monthly pension" v={naira(p.monthly_pension_kobo)} />
              <KeyValue k="Proof of life valid until" v={shortDate(p.liveness_valid_until)} last />
            </Panel>
          </Section>
          <Section title="Money">
            <Panel>
              <Row title="My accounts" subtitle="Where your withdrawals and automatic payouts go" onPress={() => navigation.navigate('Accounts')} last />
            </Panel>
          </Section>
          <Section title="Security">
            <Panel>
              <Row title="Identity (NIN / BVN)" subtitle={KYC_LABEL[p.kyc_status] ?? p.kyc_status}
                onPress={() => navigation.navigate('VerifyIdentity')} />
              <Row title={me.has_pin ? 'Change PIN' : 'Set PIN'} subtitle="Used for withdrawals and USSD" onPress={() => navigation.navigate('SetPin')} />
              <Row title="Proof of life" subtitle="Verify with your camera" onPress={() => navigation.navigate('Liveness')} />
              <Row title="Phone" subtitle={me.phone} last />
            </Panel>
          </Section>
          <Section title="No smartphone data?">
            <T.Body>Dial the Pensa USSD code from {me.phone} to check your balance and last payment with your PIN.</T.Body>
          </Section>
        </>
      ) : null}
      <Gap h={space.xl} />
      <Button label="Sign out" variant="danger" onPress={confirmSignOut} />
      {version ? <T.Muted style={{ textAlign: 'center', marginTop: space.lg }}>Pensa {version}</T.Muted> : null}
    </Screen>
  );
}

/** Staff account page, opened from the avatar in every staff tab header. */
export function StaffAccount() {
  const { me } = useAuth();
  const confirmSignOut = useConfirmSignOut();
  if (!me) return null;
  return (
    <Screen stack>
      <T.Display>{me.full_name}</T.Display>
      <T.Muted>{ROLE[me.role]}</T.Muted>
      <Gap />
      <Panel>
        <KeyValue k="Organisation" v={me.pfa_name ?? (me.role === 'PENCOM_OFFICIAL' ? 'PenCom' : 'All PFAs')} />
        <KeyValue k="Email" v={me.email ?? '—'} />
        <KeyValue k="Phone" v={me.phone} last />
      </Panel>
      <Section title="Your permissions">
        <T.Muted>{me.permissions.length ? me.permissions.map((x) => x.replace(/[:_]/g, ' ')).join(' · ') : 'None'}</T.Muted>
      </Section>
      <Gap h={space.xl} />
      <Button label="Sign out" variant="danger" onPress={confirmSignOut} />
      {version ? <T.Muted style={{ textAlign: 'center', marginTop: space.lg }}>Pensa {version}</T.Muted> : null}
    </Screen>
  );
}

export function SetPin({ navigation }: any) {
  const { reload } = useAuth();
  const [password, setPassword] = useState('');
  const [step, setStep] = useState<'password' | 'pin' | 'confirm'>('password');
  const [pin, setPin] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [pinError, setPinError] = useState(0);
  const [error, setError] = useState<string | null>(null);

  // Back walks confirm → pin → password before leaving.
  const release = useStepBack(step !== 'password', () => {
    if (busy) return;
    setError(null);
    if (step === 'confirm') { setConfirm(''); setPin(''); setStep('pin'); } else { setPin(''); setStep('password'); }
  });

  const finish = async (c: string) => {
    if (c !== pin) {
      setPinError((n) => n + 1);
      setError('The PINs don’t match. Start again.'); setPin(''); setConfirm(''); return setStep('pin');
    }
    setBusy(true);
    try {
      await Auth.setPin(password, pin);
      await reload();
      haptic.success();
      release();
      navigation.goBack();
    } catch (e) {
      const err = e as ApiError;
      setPinError((n) => n + 1);
      setError(err.message);
      setPin(''); setConfirm('');
      setStep(err.code === 'invalid_credentials' ? 'password' : 'pin');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen stack footer={step === 'password' ? <Button label="Continue" onPress={() => { setError(null); if (password) setStep('pin'); }} disabled={!password} /> : undefined}>
      <T.Muted>Step {step === 'password' ? 1 : step === 'pin' ? 2 : 3} of 3</T.Muted>
      {error ? <><Gap h={space.sm} /><Notice tone="error">{error}</Notice><Gap /></> : null}
      {step === 'password' ? (
        <>
          <T.Title>Confirm it’s you</T.Title>
          <T.Body style={{ marginVertical: space.md }}>For your security, enter your password first.</T.Body>
          <Field label="Password" value={password} onChangeText={setPassword} secureTextEntry autoFocus
            autoComplete="current-password" textContentType="password" returnKeyType="next"
            onSubmitEditing={() => { setError(null); if (password) setStep('pin'); }} />
        </>
      ) : step === 'pin' ? (
        <>
          <T.Title>Choose a 4-digit PIN</T.Title>
          <T.Muted>Avoid 1234, 0000 or your birth year.</T.Muted>
          <PinPad value={pin} errorKey={pinError} onChange={(v) => { setPin(v); if (v.length === 4) { setError(null); setStep('confirm'); } }} />
        </>
      ) : (
        <>
          <T.Title>Enter the PIN again</T.Title>
          <PinPad value={confirm} disabled={busy} onChange={(v) => { setConfirm(v); if (v.length === 4) finish(v); }} />
          {busy ? <Loading label="Saving PIN" /> : null}
        </>
      )}
    </Screen>
  );
}

export function Notifications() {
  const { data, error, refresh, refreshing, retry, retrying } = useLoad(async () => {
    const page = await Inbox.list();
    if (page.unread) Inbox.markAllRead().catch(() => {});
    return page;
  });
  return (
    <Screen refreshing={refreshing} onRefresh={refresh}>
      <ScreenHeader title="Alerts" />
      {!data ? (error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />)
        : data.items.length === 0 ? <Empty title="No alerts yet" body="We’ll tell you here, by SMS and by notification whenever money moves." /> : (
        <>
          {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
          <Panel>
            {data.items.map((n, i) => (
              <Row key={n.id} title={n.title} subtitle={`${n.body}\n${dateTime(n.created_at)}`} last={i === data.items.length - 1}
                right={!n.read_at ? <T.Strong style={{ color: color.indigo }}>●</T.Strong> : undefined} />
            ))}
          </Panel>
        </>
      )}
    </Screen>
  );
}
