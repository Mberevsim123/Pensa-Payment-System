import React, { useRef, useState } from 'react';
import type { TextInputInstance } from 'react-native';
import { ApiError } from '../../api/client';
import { Auth } from '../../api/endpoints';
import { useAuth } from '../../auth/AuthContext';
import { Button, Field, Gap, Notice, Screen, T } from '../../components/ui';
import { color, space } from '../../theme';
import { haptic } from '../../utils/haptics';

export default function Register() {
  const { signIn } = useAuth();
  const [phone, setPhone] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pwRef = useRef<TextInputInstance>(null);
  const confirmRef = useRef<TextInputInstance>(null);

  const submit = async () => {
    setError(null);
    if (!phone.trim()) return setError('Enter your mobile number.');
    if (password.length < 8 || !/\d/.test(password) || !/[A-Za-z]/.test(password))
      return setError('Use at least 8 characters with letters and numbers.');
    if (password !== confirm) return setError('The two passwords don’t match.');
    setBusy(true);
    try {
      await signIn(await Auth.register({ phone, password }));
      haptic.success();
    } catch (e) {
      haptic.error();
      setError(e instanceof ApiError ? e.message : 'Account creation failed. Try again.');
    } finally { setBusy(false); }
  };

  return (
    <Screen stack footer={<Button label="Create account" onPress={submit} loading={busy} />}>
      <T.Display>Create your account</T.Display>
      <T.Body style={{ color: color.inkMuted, marginTop: space.xs }}>
        Use your phone number and a password to sign in.
      </T.Body>
      <Gap h={space.lg} />
      {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
      <Field label="Mobile number" value={phone} onChangeText={setPhone} keyboardType="phone-pad"
        placeholder="0803 123 4567" autoComplete="tel" textContentType="telephoneNumber"
        returnKeyType="next" onSubmitEditing={() => pwRef.current?.focus()} />
      <Field ref={pwRef} label="Password" value={password} onChangeText={setPassword} secureTextEntry
        autoComplete="new-password" textContentType="newPassword" hint="At least 8 characters, with letters and numbers"
        returnKeyType="next" onSubmitEditing={() => confirmRef.current?.focus()} />
      <Field ref={confirmRef} label="Type the password again" value={confirm} onChangeText={setConfirm} secureTextEntry
        autoComplete="new-password" textContentType="newPassword" returnKeyType="done" onSubmitEditing={submit} />
    </Screen>
  );
}
