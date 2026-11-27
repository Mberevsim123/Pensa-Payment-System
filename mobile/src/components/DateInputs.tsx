import React, { useRef } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import type { TextInputInstance } from 'react-native';
import Svg, { Path } from 'react-native-svg';
import { color, iosPressed, isIOS, radius, ripple, space } from '../theme';
import { haptic } from '../utils/haptics';
import { monthLabel } from '../utils/format';
import { Field, T } from './ui';

export type DateParts = { d: string; m: string; y: string };
export const emptyDate: DateParts = { d: '', m: '', y: '' };

/** Returns YYYY-MM-DD for a real calendar date (rejects 31 Feb), else null. */
export function toIsoDate({ d, m, y }: DateParts): string | null {
  const dd = +d, mm = +m, yy = +y;
  if (!dd || !mm || y.length !== 4 || yy < 1900) return null;
  const dt = new Date(yy, mm - 1, dd);
  if (dt.getFullYear() !== yy || dt.getMonth() !== mm - 1 || dt.getDate() !== dd || dt > new Date()) return null;
  return `${y}-${String(mm).padStart(2, '0')}-${String(dd).padStart(2, '0')}`;
}

/**
 * Day / Month / Year as three numeric boxes. Focus advances automatically when a
 * box is full — the fastest entry for a known date like a birthday, and far easier
 * for older users than a scrolling wheel or calendar picker.
 */
export function DateField({ label, value, onChange, error, onDone }: {
  label: string; value: DateParts; onChange: (v: DateParts) => void; error?: string | null; onDone?: () => void;
}) {
  const mRef = useRef<TextInputInstance>(null);
  const yRef = useRef<TextInputInstance>(null);
  const digits = (v: string, n: number) => v.replace(/\D/g, '').slice(0, n);
  return (
    <View accessibilityLabel={label}>
      <T.Strong style={{ marginBottom: space.xs }}>{label}</T.Strong>
      <View style={{ flexDirection: 'row', gap: space.sm }}>
        <View style={{ flex: 1 }}>
          <Field label="Day" value={value.d} placeholder="DD" keyboardType="number-pad" returnKeyType="next" error={error ? ' ' : undefined}
            onChangeText={(v) => { const d = digits(v, 2); onChange({ ...value, d }); if (d.length === 2) mRef.current?.focus(); }}
            onSubmitEditing={() => mRef.current?.focus()} />
        </View>
        <View style={{ flex: 1 }}>
          <Field ref={mRef} label="Month" value={value.m} placeholder="MM" keyboardType="number-pad" returnKeyType="next" error={error ? ' ' : undefined}
            onChangeText={(v) => { const m = digits(v, 2); onChange({ ...value, m }); if (m.length === 2) yRef.current?.focus(); }}
            onSubmitEditing={() => yRef.current?.focus()} />
        </View>
        <View style={{ flex: 1.4 }}>
          <Field ref={yRef} label="Year" value={value.y} placeholder="YYYY" keyboardType="number-pad" returnKeyType="next" error={error ? ' ' : undefined}
            onChangeText={(v) => { const y = digits(v, 4); onChange({ ...value, y }); if (y.length === 4) onDone?.(); }}
            onSubmitEditing={onDone} />
        </View>
      </View>
      {error ? <T.Muted style={{ color: color.danger, marginTop: -space.sm, marginBottom: space.md }}>{error}</T.Muted> : null}
    </View>
  );
}

const shift = (period: string, by: number) => {
  const [y, m] = period.split('-').map(Number);
  const d = new Date(y, m - 1 + by, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
};
export const currentPeriod = () => {
  const n = new Date();
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}`;
};

function MonthArrow({ dir, onStep }: { dir: -1 | 1; onStep: (by: number) => void }) {
  return (
    <Pressable onPress={() => onStep(dir)} accessibilityRole="button" accessibilityLabel={dir < 0 ? 'Previous month' : 'Next month'}
      android_ripple={{ ...ripple.onLight, borderless: true, radius: 28 }} hitSlop={6}
      style={({ pressed }) => [styles.arrow, pressed && isIOS && iosPressed]}>
      <Svg width={14} height={22} viewBox="0 0 10 16">
        <Path d={dir < 0 ? 'M8 2L2 8l6 6' : 'M2 2l6 6-6 6'} stroke={color.indigo} strokeWidth={2.2} fill="none" strokeLinecap="round" strokeLinejoin="round" />
      </Svg>
    </Pressable>
  );
}

/** ‹ November 2026 › — replaces a free-text "YYYY-MM" field. Exposed to screen readers as an adjustable control. */
export function MonthStepper({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const step = (by: number) => { haptic.tap(); onChange(shift(value, by)); };
  return (
    <View style={styles.stepper} accessible accessibilityRole="adjustable" accessibilityLabel="Month" accessibilityValue={{ text: monthLabel(value) }}
      accessibilityActions={[{ name: 'increment' }, { name: 'decrement' }]}
      onAccessibilityAction={(e) => step(e.nativeEvent.actionName === 'increment' ? 1 : -1)}>
      <MonthArrow dir={-1} onStep={step} />
      <T.Strong style={{ flex: 1, textAlign: 'center' }}>{monthLabel(value)}</T.Strong>
      <MonthArrow dir={1} onStep={step} />
    </View>
  );
}

const styles = StyleSheet.create({
  stepper: {
    flexDirection: 'row', alignItems: 'center', minHeight: 56, backgroundColor: color.surface, borderRadius: radius.md,
    borderWidth: 1.5, borderColor: color.line, marginBottom: space.md, paddingHorizontal: space.xs,
  },
  arrow: { width: 52, height: 52, alignItems: 'center', justifyContent: 'center' },
});
