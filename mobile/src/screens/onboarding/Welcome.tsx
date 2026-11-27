import { StatusBar } from 'expo-status-bar';
import React from 'react';
import { StyleSheet, useWindowDimensions, View } from 'react-native';
import { SafeAreaView, useSafeAreaInsets } from 'react-native-safe-area-context';
import { AdirePattern } from '../../components/Adire';
import { Button, Gap, T } from '../../components/ui';
import { color, font, space } from '../../theme';

export default function Welcome({ navigation }: any) {
  const { width, height } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  return (
    <View style={{ flex: 1, backgroundColor: color.indigo }}>
      <StatusBar style="light" />
      <AdirePattern width={width} height={height * 0.62} opacity={0.14} />
      <SafeAreaView style={{ flex: 1 }} edges={['top']}>
        <View style={styles.top}>
          <T.Display style={styles.wordmark}>Pensa</T.Display>
          <T.Lead style={styles.tagline}>Your pension, paid straight to your phone. No queues, no verification parades.</T.Lead>
        </View>
        <View style={[styles.sheet, { paddingBottom: Math.max(insets.bottom, space.lg) + space.sm }]}>
          <T.Title>Welcome</T.Title>
          <T.Body style={{ color: color.inkMuted, marginTop: space.xs }}>
            Create your account with your phone number and a password.
          </T.Body>
          <Gap h={space.lg} />
          <Button label="Set up my account" onPress={() => navigation.navigate('Register')} />
          <Gap h={space.sm} />
          <Button label="Sign in" variant="secondary" onPress={() => navigation.navigate('SignIn')} />
        </View>
      </SafeAreaView>
    </View>
  );
}

const styles = StyleSheet.create({
  top: { flex: 1, justifyContent: 'flex-end', padding: space.lg, paddingBottom: space.xl },
  wordmark: { color: '#fff', fontSize: 56, lineHeight: 60, fontFamily: font.bold, letterSpacing: -1 },
  tagline: { color: '#E4E8F7', marginTop: space.sm, maxWidth: 340 },
  sheet: { backgroundColor: color.wash, borderTopLeftRadius: 28, borderTopRightRadius: 28, padding: space.lg },
});
