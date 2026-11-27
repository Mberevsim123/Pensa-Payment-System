/** Large-key PIN entry. Digits are never shown; dots fill as keys are pressed. */
import React, { useEffect, useState } from 'react';
import { Animated, Pressable, StyleSheet, Text, View } from 'react-native';
import { color, font, isIOS, radius, ripple, space } from '../theme';
import { haptic } from '../utils/haptics';

const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '', '0', 'del'];

/**
 * `errorKey`: bump it (e.g. a counter) after a wrong PIN to shake the dots and
 * fire an error haptic — the shared iOS/Android lock-screen convention.
 */
export function PinPad({ value, onChange, length = 4, disabled, errorKey }: {
  value: string; onChange: (v: string) => void; length?: number; disabled?: boolean; errorKey?: number;
}) {
  const [shake] = useState(() => new Animated.Value(0));
  useEffect(() => {
    if (!errorKey) return;
    haptic.error();
    Animated.sequence([10, -10, 7, -7, 0].map((x) => Animated.timing(shake, { toValue: x, duration: 55, useNativeDriver: true }))).start();
  }, [errorKey, shake]);

  const press = (k: string) => {
    if (disabled) return;
    haptic.tap();
    if (k === 'del') onChange(value.slice(0, -1));
    else if (k && value.length < length) onChange(value + k);
  };
  return (
    <View style={{ alignItems: 'center' }}>
      <Animated.View style={[styles.dots, { transform: [{ translateX: shake }] }]} accessibilityLabel={`${value.length} of ${length} digits entered`} accessibilityLiveRegion="polite">
        {Array.from({ length }).map((_, i) => (
          <View key={i} style={[styles.dot, i < value.length && styles.dotOn]} />
        ))}
      </Animated.View>
      <View style={[styles.grid, disabled && { opacity: 0.5 }]}>
        {KEYS.map((k, i) => k === '' ? <View key={i} style={styles.key} /> : (
          <Pressable key={i} onPress={() => press(k)} onLongPress={k === 'del' ? () => onChange('') : undefined}
            accessibilityRole="button" accessibilityLabel={k === 'del' ? 'Delete' : k} accessibilityHint={k === 'del' ? 'Long-press to clear' : undefined}
            disabled={disabled} android_ripple={ripple.onLight}
            style={({ pressed }) => [styles.key, styles.keyFace, pressed && isIOS && { backgroundColor: color.indigoSoft }]}>
            <Text style={[styles.keyText, k === 'del' && { fontSize: 17 }]} maxFontSizeMultiplier={1.2}>{k === 'del' ? 'Delete' : k}</Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  dots: { flexDirection: 'row', gap: space.md, marginVertical: space.lg },
  dot: { width: 20, height: 20, borderRadius: 10, borderWidth: 2, borderColor: color.indigo },
  dotOn: { backgroundColor: color.indigo },
  grid: { flexDirection: 'row', flexWrap: 'wrap', width: 300, justifyContent: 'space-between', rowGap: space.sm },
  key: { width: 92, height: 68 },
  keyFace: { borderRadius: radius.md, backgroundColor: color.surface, borderWidth: 1, borderColor: color.line, alignItems: 'center', justifyContent: 'center', overflow: 'hidden' },
  keyText: { fontFamily: font.bold, fontSize: 28, color: color.ink },
});
