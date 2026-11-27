import { HeaderHeightContext } from '@react-navigation/elements';
import { useScrollToTop } from '@react-navigation/native';
import React, { useContext, useRef, useState } from 'react';
import {
  ActivityIndicator, KeyboardAvoidingView, Pressable, RefreshControl, ScrollView, StyleSheet, Text,
  TextInput, TextInputProps, TextStyle, View, ViewStyle,
} from 'react-native';
import type { ScrollViewInstance, TextInputInstance } from 'react-native';
import { SafeAreaView, useSafeAreaInsets } from 'react-native-safe-area-context';
import Svg, { Circle, Path } from 'react-native-svg';
import { color, font, iosPressed, isIOS, radius, ripple, space, touch, type } from '../theme';

// ------------------------------------------------------------------ text
type TProps = { children: React.ReactNode; style?: TextStyle | TextStyle[]; numberOfLines?: number; selectable?: boolean; accessibilityLabel?: string; adjustsFontSizeToFit?: boolean };
const make = (base: TextStyle, role?: 'header') => function PensaText({ children, style, ...rest }: TProps) { return (
  <Text accessibilityRole={role} maxFontSizeMultiplier={1.6} style={[base, style as TextStyle]} {...rest}>{children}</Text>
); };
export const T = {
  Hero: make({ fontFamily: font.bold, fontSize: type.hero, color: color.ink, letterSpacing: -0.5, fontVariant: ['tabular-nums'] }),
  Display: make({ fontFamily: font.bold, fontSize: type.display, color: color.ink, lineHeight: 36 }, 'header'),
  Title: make({ fontFamily: font.bold, fontSize: type.title, color: color.ink, lineHeight: 30 }, 'header'),
  Lead: make({ fontFamily: font.regular, fontSize: type.lead, color: color.ink, lineHeight: 28 }),
  Body: make({ fontFamily: font.regular, fontSize: type.body, color: color.ink, lineHeight: 26 }),
  Strong: make({ fontFamily: font.bold, fontSize: type.body, color: color.ink, lineHeight: 26 }),
  Muted: make({ fontFamily: font.regular, fontSize: type.caption, color: color.inkMuted, lineHeight: 21 }),
};

// ------------------------------------------------------------------ layout
/**
 * Every screen sits in one of two places:
 *  - `tab` (default): a tab root with no native header; we own the top safe area.
 *  - `stack`: pushed under the native header; the header owns the top, we pad
 *    for the home indicator / gesture bar at the bottom.
 * `footer` pins the primary action above the keyboard and the bottom inset, the
 * standard placement for form submit buttons on both iOS and Android.
 */
export function Screen({ children, scroll = true, refreshing, onRefresh, padded = true, stack, footer }: {
  children: React.ReactNode; scroll?: boolean; refreshing?: boolean; onRefresh?: () => void; padded?: boolean;
  stack?: boolean; footer?: React.ReactNode;
}) {
  const insets = useSafeAreaInsets();
  const headerHeight = useContext(HeaderHeightContext) ?? 0;
  const ref = useRef<ScrollViewInstance>(null);
  useScrollToTop(ref as React.RefObject<never>);
  const bottomPad = stack && !footer ? insets.bottom : 0;
  const inner = padded ? { padding: space.lg, paddingBottom: space.xxl + bottomPad } : { paddingBottom: bottomPad };
  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: color.wash }} edges={stack ? [] : ['top']}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={isIOS ? 'padding' : undefined} keyboardVerticalOffset={isIOS ? headerHeight : 0}>
        {scroll ? (
          <ScrollView ref={ref} contentContainerStyle={inner} keyboardShouldPersistTaps="handled" keyboardDismissMode={isIOS ? 'interactive' : 'on-drag'}
            refreshControl={onRefresh ? <RefreshControl refreshing={!!refreshing} onRefresh={onRefresh} tintColor={color.indigo} colors={[color.indigo]} /> : undefined}>
            {children}
          </ScrollView>
        ) : <View style={[{ flex: 1 }, inner]}>{children}</View>}
        {footer ? <View style={[styles.footer, { paddingBottom: Math.max(insets.bottom, space.md) }]}>{footer}</View> : null}
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

/**
 * Large title for tab roots: the in-content title pattern shared by iOS
 * large titles and Material's medium top app bar. Optional trailing action.
 */
export function ScreenHeader({ title, eyebrow, subtitle, accessory }: {
  title: string; eyebrow?: string; subtitle?: string; accessory?: React.ReactNode;
}) {
  return (
    <View style={{ marginBottom: space.md }}>
      <View style={styles.headerRow}>
        <View style={{ flex: 1 }}>
          {eyebrow ? <T.Muted numberOfLines={1}>{eyebrow}</T.Muted> : null}
          <T.Display numberOfLines={2}>{title}</T.Display>
        </View>
        {accessory}
      </View>
      {subtitle ? <T.Muted style={{ marginTop: space.xs }}>{subtitle}</T.Muted> : null}
    </View>
  );
}

export const Gap = ({ h = space.md }: { h?: number }) => <View style={{ height: h }} />;

export function Section({ title, action, children }: { title: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <View style={{ marginTop: space.xl }}>
      <View style={styles.sectionHead}>
        <T.Title style={{ fontSize: type.lead, flex: 1 }}>{title}</T.Title>
        {action}
      </View>
      {children}
    </View>
  );
}

export function Panel({ children, style }: { children: React.ReactNode; style?: ViewStyle }) {
  return <View style={[styles.panel, style]}>{children}</View>;
}

// ------------------------------------------------------------------ controls
export function Button({ label, onPress, variant = 'primary', loading, disabled, icon, accessibilityHint, compact }: {
  label: string; onPress: () => void; variant?: 'primary' | 'secondary' | 'quiet' | 'danger'; loading?: boolean;
  disabled?: boolean; icon?: React.ReactNode; accessibilityHint?: string; compact?: boolean;
}) {
  const v = buttonVariants[variant];
  const off = disabled || loading;
  return (
    <Pressable onPress={onPress} disabled={off} accessibilityRole="button" accessibilityLabel={label}
      accessibilityHint={accessibilityHint} accessibilityState={{ disabled: !!off, busy: !!loading }}
      android_ripple={variant === 'primary' ? ripple.onDark : variant === 'danger' ? ripple.danger : ripple.onLight}
      style={({ pressed }) => [styles.button, compact && styles.buttonCompact, v.box, off && { opacity: 0.5 }, pressed && isIOS && { opacity: 0.8 }]}>
      {loading ? <ActivityIndicator color={v.text.color as string} /> : (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: space.sm }}>
          {icon}
          <Text style={[styles.buttonText, v.text]} maxFontSizeMultiplier={1.4}>{label}</Text>
        </View>
      )}
    </Pressable>
  );
}

const buttonVariants: Record<string, { box: ViewStyle; text: TextStyle }> = {
  primary: { box: { backgroundColor: color.indigo }, text: { color: '#fff' } },
  secondary: { box: { backgroundColor: color.surface, borderWidth: 1.5, borderColor: color.indigo }, text: { color: color.indigo } },
  quiet: { box: { backgroundColor: 'transparent' }, text: { color: color.indigo, textDecorationLine: 'underline' } },
  danger: { box: { backgroundColor: color.surface, borderWidth: 1.5, borderColor: color.danger }, text: { color: color.danger } },
};

/** Text-only link-style action, e.g. "See all" in a section header. */
export function LinkButton({ label, onPress, tone = 'indigo' }: { label: string; onPress: () => void; tone?: 'indigo' | 'danger' }) {
  return (
    <Pressable onPress={onPress} hitSlop={12} accessibilityRole="button" android_ripple={{ ...ripple.onLight, borderless: true }}
      style={({ pressed }) => [{ minHeight: 44, justifyContent: 'center' }, pressed && isIOS && iosPressed]}>
      <T.Strong style={{ color: tone === 'danger' ? color.danger : color.indigo }}>{label}</T.Strong>
    </Pressable>
  );
}

type FieldProps = TextInputProps & { label: string; hint?: string; error?: string | null; ref?: React.Ref<TextInputInstance> };
/**
 * Labelled input. Password fields get a visible Show/Hide toggle (the standard on
 * both platforms, and essential for older users who mistype). Pass
 * `returnKeyType="next"` + `onSubmitEditing` to chain focus through a form.
 */
export function Field({ label, hint, error, ref, secureTextEntry, ...props }: FieldProps) {
  const [focused, setFocused] = useState(false);
  const [reveal, setReveal] = useState(false);
  const secret = !!secureTextEntry && !reveal;
  return (
    <View style={{ marginBottom: space.md }}>
      <T.Strong style={{ marginBottom: space.xs }}>{label}</T.Strong>
      <View style={[styles.input, focused && styles.inputFocused, !!error && { borderColor: color.danger }]}>
        <TextInput
          ref={ref}
          placeholderTextColor={color.inkMuted}
          accessibilityLabel={label}
          accessibilityHint={hint}
          maxFontSizeMultiplier={1.5}
          secureTextEntry={secret}
          {...props}
          onFocus={(e) => { setFocused(true); props.onFocus?.(e); }}
          onBlur={(e) => { setFocused(false); props.onBlur?.(e); }}
          style={[styles.inputText, props.multiline && { minHeight: 96, paddingTop: space.sm, textAlignVertical: 'top' }]}
        />
        {secureTextEntry ? (
          <Pressable onPress={() => setReveal((r) => !r)} hitSlop={8} accessibilityRole="button"
            accessibilityLabel={reveal ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`} style={styles.reveal}>
            <T.Strong style={{ color: color.indigo, fontSize: type.caption }}>{reveal ? 'Hide' : 'Show'}</T.Strong>
          </Pressable>
        ) : null}
      </View>
      {error ? <T.Muted style={{ color: color.danger, marginTop: space.xs }}>{error}</T.Muted>
        : hint ? <T.Muted style={{ marginTop: space.xs }}>{hint}</T.Muted> : null}
    </View>
  );
}

/** Search input: magnifier glyph, native clear button on iOS, explicit clear on Android. */
export function SearchField({ value, onChangeText, placeholder, busy }: {
  value: string; onChangeText: (v: string) => void; placeholder: string; busy?: boolean;
}) {
  return (
    <View style={[styles.input, styles.search]}>
      <Svg width={22} height={22} viewBox="0 0 24 24">
        <Circle cx="11" cy="11" r="7" stroke={color.inkMuted} strokeWidth={2} fill="none" />
        <Path d="M20 20l-4-4" stroke={color.inkMuted} strokeWidth={2} strokeLinecap="round" />
      </Svg>
      <TextInput value={value} onChangeText={onChangeText} placeholder={placeholder} placeholderTextColor={color.inkMuted}
        accessibilityLabel={placeholder} returnKeyType="search" autoCapitalize="none" autoCorrect={false}
        clearButtonMode="while-editing" maxFontSizeMultiplier={1.5} style={[styles.inputText, { paddingHorizontal: space.sm }]} />
      {busy ? <ActivityIndicator color={color.indigo} /> : !isIOS && value ? (
        <Pressable onPress={() => onChangeText('')} hitSlop={10} accessibilityRole="button" accessibilityLabel="Clear search"
          android_ripple={{ ...ripple.onLight, borderless: true, radius: 20 }}>
          <Svg width={22} height={22} viewBox="0 0 24 24"><Path d="M6 6l12 12M18 6L6 18" stroke={color.inkMuted} strokeWidth={2} strokeLinecap="round" /></Svg>
        </Pressable>
      ) : null}
    </View>
  );
}

export function Choice<V extends string>({ options, value, onChange }: { options: { value: V; label: string }[]; value: V; onChange: (v: V) => void }) {
  return (
    <View style={styles.choice} accessibilityRole="radiogroup">
      {options.map((o) => {
        const on = o.value === value;
        return (
          <Pressable key={o.value} onPress={() => onChange(o.value)} accessibilityRole="radio" accessibilityState={{ checked: on }}
            android_ripple={on ? undefined : ripple.onLight}
            style={[styles.choiceItem, on && { backgroundColor: color.indigo }]}>
            <Text style={[styles.choiceText, on && { color: '#fff' }]} maxFontSizeMultiplier={1.4}>{o.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

// ------------------------------------------------------------------ feedback
export function Notice({ tone = 'info', title, children, action }: {
  tone?: 'info' | 'warn' | 'error' | 'success'; title?: string; children?: React.ReactNode; action?: React.ReactNode;
}) {
  const t = { info: [color.indigoSoft, color.indigo], warn: [color.marigoldSoft, color.warnInk], error: [color.dangerSoft, color.danger], success: [color.creditSoft, color.credit] }[tone];
  return (
    <View style={[styles.notice, { backgroundColor: t[0], borderLeftColor: t[1] }]} accessibilityRole={tone === 'error' ? 'alert' : undefined}
      accessibilityLiveRegion={tone === 'error' ? 'assertive' : 'polite'}>
      {title ? <T.Strong style={{ color: tone === 'info' ? color.ink : t[1] }}>{title}</T.Strong> : null}
      {children ? (typeof children === 'string' ? <T.Body>{children}</T.Body> : children) : null}
      {action ? <View style={{ marginTop: space.sm }}>{action}</View> : null}
    </View>
  );
}

export function Loading({ label = 'Loading' }: { label?: string }) {
  return (
    <View style={{ padding: space.xxl, alignItems: 'center' }} accessibilityLabel={label} accessibilityRole="progressbar">
      <ActivityIndicator size="large" color={color.indigo} />
    </View>
  );
}

/** Full-screen failure with an explicit retry; pull-to-refresh alone isn't discoverable. */
export function ErrorState({ message, onRetry, retrying }: { message: string; onRetry: () => void; retrying?: boolean }) {
  return (
    <View style={{ paddingVertical: space.xl, gap: space.md }}>
      <Notice tone="error" title="Couldn’t load this">{message}</Notice>
      <Button label="Try again" variant="secondary" onPress={onRetry} loading={retrying} />
    </View>
  );
}

export function Empty({ title, body, action }: { title: string; body?: string; action?: React.ReactNode }) {
  return (
    <View style={{ paddingVertical: space.xl, alignItems: 'flex-start', gap: space.sm }}>
      <T.Strong>{title}</T.Strong>
      {body ? <T.Body style={{ color: color.inkMuted }}>{body}</T.Body> : null}
      {action}
    </View>
  );
}

export function Pill({ label, tone = 'neutral' }: { label: string; tone?: 'neutral' | 'credit' | 'danger' | 'warn' | 'indigo' }) {
  const t = { neutral: [color.wash, color.inkMuted], credit: [color.creditSoft, color.credit], danger: [color.dangerSoft, color.danger], warn: [color.marigoldSoft, color.warnInk], indigo: [color.indigoSoft, color.indigo] }[tone];
  return (
    <View style={[styles.pill, { backgroundColor: t[0] }]}>
      <Text style={{ color: t[1], fontFamily: font.bold, fontSize: 14 }} maxFontSizeMultiplier={1.3}>{label}</Text>
    </View>
  );
}

/** iOS disclosure indicator. Material lists don't use one, so Android gets none. */
const Chevron = () => (
  <Svg width={10} height={16} viewBox="0 0 10 16" style={{ marginLeft: space.xs }}>
    <Path d="M2 2l6 6-6 6" stroke={color.inkMuted} strokeWidth={2} fill="none" strokeLinecap="round" strokeLinejoin="round" />
  </Svg>
);

/** A tappable list row with a clear label/value split; rows are grouped in a Panel with hairlines. */
export function Row({ title, subtitle, value, valueColor, onPress, last, right, accessibilityHint }: {
  title: string; subtitle?: string; value?: string; valueColor?: string; onPress?: () => void; last?: boolean; right?: React.ReactNode;
  accessibilityHint?: string;
}) {
  const body = (
    <View style={[styles.row, !last && styles.rowLine]}>
      <View style={{ flex: 1, paddingRight: space.md }}>
        <T.Strong numberOfLines={2}>{title}</T.Strong>
        {subtitle ? <T.Muted numberOfLines={4}>{subtitle}</T.Muted> : null}
      </View>
      {right}
      {value ? <T.Strong style={{ color: valueColor ?? color.ink, fontVariant: ['tabular-nums'] }}>{value}</T.Strong> : null}
      {onPress && isIOS ? <Chevron /> : null}
    </View>
  );
  const label = [title, subtitle?.replace(/\n/g, ', '), value].filter(Boolean).join(', ');
  return onPress ? (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel={label} accessibilityHint={accessibilityHint}
      android_ripple={ripple.onLight} style={({ pressed }) => [{ marginHorizontal: -space.md, paddingHorizontal: space.md }, pressed && isIOS && { backgroundColor: color.wash }]}>
      {body}
    </Pressable>
  ) : <View accessible accessibilityLabel={label}>{body}</View>;
}

export function KeyValue({ k, v, last }: { k: string; v: string; last?: boolean }) {
  return (
    <View style={[styles.kv, !last && styles.rowLine]} accessible accessibilityLabel={`${k}: ${v}`}>
      <T.Muted style={{ fontSize: type.body }}>{k}</T.Muted>
      <T.Strong style={{ flexShrink: 1, textAlign: 'right' }} selectable>{v}</T.Strong>
    </View>
  );
}

/** Horizontal progress, e.g. paid / eligible in a disbursement run. */
export function Progress({ value, tone = color.credit, label }: { value: number; tone?: string; label: string }) {
  const pct = Math.max(0, Math.min(1, value));
  return (
    <View accessibilityRole="progressbar" accessibilityLabel={label} accessibilityValue={{ min: 0, max: 100, now: Math.round(pct * 100) }}
      style={styles.track}>
      <View style={[styles.bar, { width: `${pct * 100}%`, backgroundColor: tone }]} />
    </View>
  );
}

/** Round initials button, used as the account entry point in staff headers. */
export function Avatar({ name, onPress }: { name: string; onPress: () => void }) {
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join('');
  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel="Your account" hitSlop={8}
      android_ripple={{ ...ripple.onDark, borderless: true, radius: 26 }}
      style={({ pressed }) => [styles.avatar, pressed && isIOS && iosPressed]}>
      <Text style={styles.avatarText} maxFontSizeMultiplier={1.2}>{initials || '?'}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  headerRow: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  sectionHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: space.sm, gap: space.sm },
  panel: { backgroundColor: color.surface, borderRadius: radius.md, paddingHorizontal: space.md, borderWidth: 1, borderColor: color.line, overflow: 'hidden' },
  footer: { paddingHorizontal: space.lg, paddingTop: space.md, backgroundColor: color.wash, borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: color.line, gap: space.sm },
  button: { minHeight: touch, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center', paddingHorizontal: space.lg, overflow: 'hidden' },
  buttonCompact: { minHeight: 44, paddingHorizontal: space.md },
  buttonText: { fontFamily: font.bold, fontSize: type.body },
  input: {
    minHeight: touch, borderWidth: 1.5, borderColor: color.line, borderRadius: radius.sm, backgroundColor: color.surface,
    flexDirection: 'row', alignItems: 'center',
  },
  inputFocused: { borderColor: color.indigo, borderWidth: 2 },
  inputText: { flex: 1, minHeight: touch - 4, paddingHorizontal: space.md, fontFamily: font.regular, fontSize: type.lead, color: color.ink },
  reveal: { paddingHorizontal: space.md, minHeight: 44, justifyContent: 'center' },
  search: { paddingLeft: space.md, paddingRight: space.md, marginBottom: space.md },
  choice: { flexDirection: 'row', backgroundColor: color.surface, borderRadius: radius.md, padding: 4, borderWidth: 1, borderColor: color.line, marginBottom: space.md },
  choiceItem: { flex: 1, minHeight: 48, borderRadius: radius.sm, alignItems: 'center', justifyContent: 'center', overflow: 'hidden' },
  choiceText: { fontFamily: font.bold, fontSize: type.body, color: color.ink },
  notice: { borderLeftWidth: 5, borderRadius: radius.sm, padding: space.md, gap: space.xs },
  pill: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: 999, alignSelf: 'flex-start' },
  row: { flexDirection: 'row', alignItems: 'center', minHeight: 68, paddingVertical: space.md, gap: space.sm },
  rowLine: { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: color.line },
  kv: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', minHeight: 56, gap: space.md },
  track: { height: 10, borderRadius: 5, backgroundColor: color.indigoSoft, overflow: 'hidden' },
  bar: { height: 10, borderRadius: 5 },
  avatar: { width: 48, height: 48, borderRadius: 24, backgroundColor: color.indigo, alignItems: 'center', justifyContent: 'center' },
  avatarText: { color: '#fff', fontFamily: font.bold, fontSize: 18 },
});
