import React, { useRef, useState } from 'react';
import type { TextInputInstance } from 'react-native';
import { ApiError } from '../../api/client';
import { Auth } from '../../api/endpoints';
import { useAuth } from '../../auth/AuthContext';
import { Button, Field, Gap, Notice, Screen, T } from '../../components/ui';
import { color, space } from '../../theme';
import { haptic } from '../../utils/haptics';

export default function SignIn({ navigation }: any) {
  const { signIn } = useAuth();
  const [identifier, setIdentifier] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pwRef = useRef<TextInputInstance>(null);

  const submit = async () => {
    setError(null);
    if (!identifier.trim() || !password) return setError('Enter your phone number or email, and your password.');
    setBusy(true);
    try {
      await signIn(await Auth.login(identifier.trim(), password));
    } catch (e) {
      haptic.error();
      setError(e instanceof ApiError ? e.message : 'Sign-in failed. Try again.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen stack>
      <T.Display>Sign in</T.Display>
      <T.Body style={{ color: color.inkMuted, marginTop: space.xs }}>Use the phone number or email you registered with.</T.Body>
      <Gap h={space.lg} />
      {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
      {/* textContentType/autoComplete let iCloud Keychain and Google Password Manager fill both fields. */}
      <Field label="Phone number or email" value={identifier} onChangeText={setIdentifier} autoCapitalize="none" autoCorrect={false}
        autoComplete="username" textContentType="username" keyboardType="email-address" placeholder="0803 123 4567"
        returnKeyType="next" submitBehavior="submit" onSubmitEditing={() => pwRef.current?.focus()} />
      <Field ref={pwRef} label="Password" value={password} onChangeText={setPassword} secureTextEntry
        autoComplete="current-password" textContentType="password" onSubmitEditing={submit} returnKeyType="go" />
      <Gap h={space.sm} />
      <Button label="Sign in" onPress={submit} loading={busy} />
      <Gap h={space.sm} />
      <Button label="New here? Set up your account" variant="quiet" onPress={() => navigation.replace('Register')} />
    </Screen>
  );
}
