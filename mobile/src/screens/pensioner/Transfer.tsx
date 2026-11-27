import React, { useRef, useState } from 'react';
import { ApiError } from '../../api/client';
import { Wallet } from '../../api/endpoints';
import type { Transaction } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { PinPad } from '../../components/PinPad';
import { Button, Empty, Field, Gap, Loading, Notice, Panel, Screen, T } from '../../components/ui';
import { space } from '../../theme';
import { naira, toKobo } from '../../utils/format';
import { useStepBack } from '../../utils/useStepBack';

export default function Transfer({ navigation }: any) {
  const { me } = useAuth();
  const [step, setStep] = useState<'details' | 'confirm' | 'done'>('details');
  const [phone, setPhone] = useState('');
  const [amount, setAmount] = useState('');
  const [recipient, setRecipient] = useState<{ id: string; name: string } | null>(null);
  const [pin, setPin] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [result, setResult] = useState<Transaction | null>(null);
  const key = useRef(Wallet.newIdempotencyKey());
  const kobo = toKobo(amount);
  useStepBack(step === 'confirm', () => { if (!busy && !uncertain) setStep('details'); });

  if (!me?.has_pin) return <Screen stack><Empty title="Set a PIN first" body="Your PIN protects transfers."
    action={<Button label="Set PIN" onPress={() => navigation.replace('SetPin')} />} /></Screen>;

  const lookup = async () => {
    if (!phone.trim() || !kobo || kobo < 10000) return setError('Enter a phone number and at least ₦100.');
    setBusy(true); setError(null);
    try {
      const found = await Wallet.transferRecipient(phone);
      setRecipient(found); key.current = Wallet.newIdempotencyKey(); setPin(''); setStep('confirm');
    } catch (e) { setError(e instanceof ApiError ? e.message : 'Could not find this account.'); }
    finally { setBusy(false); }
  };
  const send = async (value: string) => {
    if (!recipient || !kobo) return;
    setBusy(true); setError(null);
    try {
      const transaction = await Wallet.transfer({ phone, recipient_id: recipient.id, amount_kobo: kobo, pin: value }, key.current);
      setResult(transaction); setUncertain(false); setStep('done');
    } catch (e) {
      setPin('');
      if (e instanceof ApiError && e.code === 'network') {
        setUncertain(true); setError('Connection lost. Enter your PIN again to retry the same transfer.');
      } else setError(e instanceof ApiError ? e.message : 'Transfer failed.');
    } finally { setBusy(false); }
  };
  if (step === 'done' && result) return <Screen stack>
    <T.Display>Transfer complete</T.Display><Gap />
    <T.Body>{naira(result.amount)} was sent to {recipient?.name}.</T.Body><Gap />
    <Button label="View receipt" onPress={() => navigation.replace('TxDetail', { id: result.id })} />
    <Gap /><Button label="Done" variant="secondary" onPress={() => navigation.goBack()} />
  </Screen>;
  if (step === 'confirm' && recipient) return <Screen stack>
    <T.Title>Confirm recipient</T.Title><Gap />
    <Panel><T.Strong>{recipient.name}</T.Strong><T.Body>{phone}</T.Body><T.Title>{naira(kobo!)}</T.Title></Panel>
    <Gap /><T.Body>Check the name and enter your PIN to send.</T.Body>
    {error ? <><Gap /><Notice tone="error">{error}</Notice></> : null}
    <PinPad value={pin} disabled={busy} onChange={(v) => { setPin(v); if (v.length === 4) send(v); }} />
    {busy ? <Loading label="Sending" /> : !uncertain ? <Button label="Change details" variant="quiet" onPress={() => setStep('details')} /> : null}
  </Screen>;
  return <Screen stack footer={<Button label="Find recipient" onPress={lookup} loading={busy} />}>
    <T.Display>Send to Pensa</T.Display><Gap h={space.md} />
    {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
    <Field label="Recipient phone number" value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="0803 123 4567" />
    <Field label="Amount (₦)" value={amount} onChangeText={setAmount} keyboardType="decimal-pad" placeholder="0.00" />
  </Screen>;
}
