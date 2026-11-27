/**
 * Remote proof-of-life (FR3): the server issues 3 random actions; we capture one
 * photo per action with the front camera and submit them. Photos are sent once
 * for scoring and are never stored on the server.
 */
import { CameraView, useCameraPermissions } from 'expo-camera';
import React, { useRef, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { ApiError } from '../../api/client';
import { Liveness as Api } from '../../api/endpoints';
import { useAuth } from '../../auth/AuthContext';
import { Button, Gap, Notice, Screen, T } from '../../components/ui';
import { color, radius, space } from '../../theme';
import { shortDate } from '../../utils/format';
import { haptic } from '../../utils/haptics';
import { useStepBack } from '../../utils/useStepBack';

const PROMPT: Record<string, string> = {
  BLINK: 'Blink slowly', TURN_LEFT: 'Turn your head to the left', TURN_RIGHT: 'Turn your head to the right',
  SMILE: 'Give us a smile', NOD: 'Nod your head',
};

export default function Liveness({ navigation }: any) {
  const { reload } = useAuth();
  const [perm, requestPerm] = useCameraPermissions();
  const cam = useRef<CameraView>(null);
  const [challenge, setChallenge] = useState<{ challenge_id: string; actions: string[] } | null>(null);
  const [frames, setFrames] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{ passed: boolean; valid_until: string | null; attempts_left: number } | null>(null);

  // Mid-check, back returns to the instructions instead of leaving; blocked while uploading.
  useStepBack(!!challenge && !result?.passed, () => { if (!busy) { setChallenge(null); setFrames([]); setResult(null); setError(null); } });

  const start = async () => {
    setError(null); setResult(null); setFrames([]);
    if (!perm?.granted && !(await requestPerm()).granted) return setError('Pensa needs your camera to confirm it’s really you. Allow camera access in Settings.');
    try { setChallenge(await Api.challenge()); } catch (e) { setError((e as ApiError).message); }
  };

  const capture = async () => {
    if (!cam.current || !challenge) return;
    setBusy(true);
    try {
      const pic = await cam.current.takePictureAsync({ base64: true, quality: 0.4, skipProcessing: true });
      haptic.tap();
      const next = [...frames, pic!.base64!];
      setFrames(next);
      if (next.length === challenge.actions.length) {
        const r = await Api.verify(challenge.challenge_id, next);
        setResult(r);
        if (r.passed) { haptic.success(); await reload(); }
        else { haptic.error(); setFrames([]); }
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Couldn’t take the photo. Try again in better light.');
      setFrames([]);
    } finally {
      setBusy(false);
    }
  };

  if (result?.passed) return (
    <Screen stack footer={<Button label="Done" onPress={() => navigation.goBack()} />}>
      <Gap h={space.xl} />
      <T.Display>You’re verified</T.Display>
      <T.Lead style={{ marginTop: space.sm }}>Thank you. Your pension will keep coming. Next check is due by {shortDate(result.valid_until)}.</T.Lead>
    </Screen>
  );

  if (!challenge) return (
    <Screen stack footer={<Button label="Start" onPress={start} />}>
      <T.Display>Proof of life</T.Display>
      <T.Lead style={{ marginTop: space.sm }}>Instead of travelling to a verification centre, confirm you’re alive from home.</T.Lead>
      <Gap />
      <T.Body>• Sit facing a light, like a window{'\n'}• Remove sunglasses or a face cap{'\n'}• We’ll ask you to do 3 simple things</T.Body>
      {error ? <><Gap /><Notice tone="error">{error}</Notice></> : null}
    </Screen>
  );

  const action = challenge.actions[frames.length];
  return (
    <Screen stack>
      <T.Muted accessibilityLabel={`Step ${frames.length + 1} of ${challenge.actions.length}`}>{frames.length + 1} of {challenge.actions.length}</T.Muted>
      <T.Display accessibilityLabel={PROMPT[action]}>{PROMPT[action]}</T.Display>
      <Gap />
      <View style={styles.frame}>
        <CameraView ref={cam} style={StyleSheet.absoluteFill} facing="front" accessibilityLabel="Front camera preview. Keep your face inside the oval." />
        <View style={styles.oval} pointerEvents="none" />
      </View>
      {result && !result.passed ? <><Gap /><Notice tone="warn" title="We couldn’t confirm that">
        {result.attempts_left > 0 ? `Move to better light and try again. ${result.attempts_left} attempt(s) left.` : 'Please contact your PFA for help.'}
      </Notice></> : null}
      {error ? <><Gap /><Notice tone="error">{error}</Notice></> : null}
      <Gap />
      {result && !result.passed && result.attempts_left === 0
        ? <Button label="Start again" onPress={start} />
        : <Button label="Take photo" onPress={capture} loading={busy} />}
    </Screen>
  );
}

const styles = StyleSheet.create({
  frame: { height: 380, borderRadius: radius.lg, overflow: 'hidden', backgroundColor: color.ink, alignItems: 'center', justifyContent: 'center' },
  oval: { width: 220, height: 290, borderRadius: 150, borderWidth: 4, borderColor: color.marigold },
});
