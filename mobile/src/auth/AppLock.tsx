/**
 * Two protections every banking app ships on iOS and Android:
 *
 * 1. Privacy cover — while the app is inactive/backgrounded, balances are hidden
 *    behind a branded cover so they never appear in the app switcher snapshot.
 * 2. Biometric re-lock — a restored session (cold start) or a return from the
 *    background after LOCK_AFTER_MS asks for Face ID / Touch ID / fingerprint
 *    (or the device passcode). A fresh password sign-in is not re-locked.
 *
 * Devices with no screen lock at all are not locked locally; money movement is
 * still protected server-side by the transaction PIN.
 */
import * as LocalAuthentication from 'expo-local-authentication';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AppState, BackHandler, Platform, Pressable, StyleSheet, useWindowDimensions, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { AdirePattern } from '../components/Adire';
import { Button, Gap, T } from '../components/ui';
import { color, font, iosPressed, isIOS, ripple, space } from '../theme';
import { useAuth } from './AuthContext';

const LOCK_AFTER_MS = 2 * 60 * 1000;

async function deviceCanLock() {
  if (Platform.OS === 'web') return false;
  try {
    return (await LocalAuthentication.getEnrolledLevelAsync()) !== LocalAuthentication.SecurityLevel.NONE;
  } catch { return false; }
}

export function AppLock() {
  const { status, signOut, restored } = useAuth();
  const { width, height } = useWindowDimensions();
  const [locked, setLocked] = useState(false);
  const [covered, setCovered] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const backgroundedAt = useRef<number | null>(null);

  const unlock = useCallback(async () => {
    setBusy(true);
    setFailed(false);
    try {
      const r = await LocalAuthentication.authenticateAsync({
        promptMessage: 'Unlock Pensa', cancelLabel: 'Cancel', fallbackLabel: 'Use passcode', disableDeviceFallback: false,
      });
      if (r.success) setLocked(false);
      else if (r.error === 'not_enrolled' || r.error === 'not_available' || r.error === 'passcode_not_set') setLocked(false);
      else setFailed(true);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }, []);

  const lock = useCallback(async () => {
    if (await deviceCanLock()) setLocked(true);
  }, []);

  // Restored session on cold start → lock straight away.
  useEffect(() => {
    // Sync with the native device lock state, which is external to React.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (status === 'signedIn' && restored) lock();
    if (status !== 'signedIn') setLocked(false);
  }, [status, restored, lock]);

  // Prompt automatically once the lock screen is up and the app is in front.
  useEffect(() => {
    // Launch the native authentication prompt when this cover becomes active.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (locked && AppState.currentState === 'active') unlock();
  }, [locked, unlock]);

  useEffect(() => {
    const sub = AppState.addEventListener('change', (next) => {
      if (status !== 'signedIn') return;
      if (next === 'background') backgroundedAt.current = Date.now();
      if (next === 'active') {
        setCovered(false);
        const at = backgroundedAt.current;
        backgroundedAt.current = null;
        if (at && Date.now() - at > LOCK_AFTER_MS) lock();
      } else if (!busy) {
        // iOS reports 'inactive' when the app switcher opens; cover before the snapshot.
        setCovered(true);
      }
    });
    return () => sub.remove();
  }, [status, lock, busy]);

  // Android back on the lock screen leaves the app rather than reaching screens underneath.
  useEffect(() => {
    if (!locked) return;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { BackHandler.exitApp(); return true; });
    return () => sub.remove();
  }, [locked]);

  if (status !== 'signedIn' || (!locked && !covered)) return null;

  return (
    <View style={StyleSheet.absoluteFill} accessibilityViewIsModal importantForAccessibility="yes">
      <View style={[StyleSheet.absoluteFill, { backgroundColor: color.indigo }]}>
        <AdirePattern width={width} height={height} opacity={0.12} />
      </View>
      <SafeAreaView style={styles.wrap}>
        <View style={{ flex: 1, justifyContent: 'center' }}>
          <T.Display style={styles.wordmark}>Pensa</T.Display>
          {locked ? <T.Lead style={{ color: '#E4E8F7', marginTop: space.sm }}>Locked to keep your pension safe.</T.Lead> : null}
        </View>
        {locked ? (
          <View>
            {failed ? <><T.Body style={{ color: '#fff' }}>We couldn’t confirm it’s you.</T.Body><Gap h={space.sm} /></> : null}
            <Button label="Unlock" variant="secondary" onPress={unlock} loading={busy} />
            <Gap h={space.sm} />
            <Pressable onPress={signOut} accessibilityRole="button" android_ripple={ripple.onDark}
              style={({ pressed }) => [styles.alt, pressed && isIOS && iosPressed]}>
              <T.Strong style={{ color: '#fff', textDecorationLine: 'underline' }}>Sign in with password instead</T.Strong>
            </Pressable>
          </View>
        ) : null}
      </SafeAreaView>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { flex: 1, padding: space.lg },
  alt: { minHeight: 56, alignItems: 'center', justifyContent: 'center', borderRadius: 14, overflow: 'hidden' },
  wordmark: { color: '#fff', fontSize: 56, lineHeight: 60, fontFamily: font.bold, letterSpacing: -1 },
});
