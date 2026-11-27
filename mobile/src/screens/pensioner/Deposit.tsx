import React, { useRef, useState } from 'react';
import { Linking } from 'react-native';
import { ApiError } from '../../api/client';
import { Wallet } from '../../api/endpoints';
import { useAuth } from '../../auth/AuthContext';
import { Button, Field, Gap, Notice, Screen, T } from '../../components/ui';
import { space } from '../../theme';
import { toKobo } from '../../utils/format';

export default function Deposit({ navigation }: any) {
  const { me } = useAuth();
  const [email, setEmail] = useState(me?.email ?? '');
  const [amount, setAmount] = useState('');
  const [reference, setReference] = useState('');
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uncertain, setUncertain] = useState(false);
  const [status, setStatus] = useState('PENDING');
  const key = useRef(Wallet.newIdempotencyKey());
  const start = async () => {
    const kobo = toKobo(amount);
    if (!email.trim() || !kobo || kobo < 10000) return setError('Enter your email and at least ₦100.');
    setBusy(true); setError(null);
    try {
      const result = await Wallet.deposit({ email: email.trim(), amount_kobo: kobo }, key.current);
      setReference(result.reference); setStatus(result.status); setUrl(result.authorization_url);
      if (result.authorization_url) await Linking.openURL(result.authorization_url);
    } catch (e) {
      if (e instanceof ApiError && e.code === 'network') setUncertain(true);
      setError(e instanceof ApiError ? e.message : 'Could not open checkout. Try again.');
    } finally { setBusy(false); }
  };
  const verify = async () => {
    setBusy(true); setError(null);
    try { setStatus((await Wallet.verifyDeposit(reference)).status); }
    catch (e) { setError(e instanceof ApiError ? e.message : 'Could not check payment.'); }
    finally { setBusy(false); }
  };
  return <Screen stack>
    <T.Display>Add money</T.Display><Gap h={space.md} />
    {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
    {!reference ? <>
      <T.Body>Pay securely with Paystack. Your wallet is credited after the payment is verified.</T.Body><Gap />
      <Field label="Email" value={email} onChangeText={setEmail} keyboardType="email-address" autoCapitalize="none" editable={!uncertain} />
      <Field label="Amount (₦)" value={amount} onChangeText={setAmount} keyboardType="decimal-pad" editable={!uncertain} />
      <Button label={uncertain ? 'Retry same request' : 'Continue to Paystack'} onPress={start} loading={busy} />
    </> : <>
      <T.Title>{status === 'SUCCESS' ? 'Deposit received' : status === 'FAILED' ? 'Deposit failed' : 'Payment not yet confirmed'}</T.Title>
      <Gap /><T.Body>Reference: {reference}</T.Body><Gap />
      {status === 'PENDING' ? <>
        <Button label="Check payment" onPress={verify} loading={busy} /><Gap />
        {url ? <Button label="Open checkout" variant="secondary" onPress={() => Linking.openURL(url).catch(() => setError('Could not open checkout.'))} /> : null}
      </> : <Button label="Done" onPress={() => navigation.goBack()} />}
    </>}
  </Screen>;
}
