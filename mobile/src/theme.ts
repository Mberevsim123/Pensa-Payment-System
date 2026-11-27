/**
 * Pensa design tokens.
 * Palette drawn from adire indigo resist-dye cloth; type is Atkinson Hyperlegible,
 * designed for low-vision readers — our users are mostly 60+.
 */
import { Platform } from 'react-native';

export const color = {
  indigo: '#22306B', // primary: actions, balance panel
  indigoDeep: '#18224F',
  indigoSoft: '#DCE1F2',
  ink: '#141A33', // body text
  inkMuted: '#4B5372', // secondary text (7.4:1 on white)
  wash: '#F3F5FB', // app background
  surface: '#FFFFFF',
  line: '#D7DCEB',
  credit: '#1E7A4C', // money in
  creditSoft: '#E1F2E8',
  danger: '#B3261E',
  dangerSoft: '#FBE7E5',
  marigold: '#E9A92B', // proof-of-life status only
  marigoldSoft: '#FCF1D9',
  warnInk: '#7A5300',
};

export const font = {
  regular: 'AtkinsonHyperlegible_400Regular',
  bold: 'AtkinsonHyperlegible_700Bold',
};

/** Modular scale (1.25) from an 18pt base: large enough for older eyes without zoom. */
export const type = {
  caption: 15,
  body: 18,
  lead: 20,
  title: 24,
  display: 30,
  hero: 44,
};

export const space = { xs: 4, sm: 8, md: 16, lg: 24, xl: 32, xxl: 48 };
export const radius = { sm: 8, md: 14, lg: 22 };
export const touch = 56; // minimum tap target (above both the 44pt HIG and 48dp Material minimums)

export const isIOS = Platform.OS === 'ios';
export const isAndroid = Platform.OS === 'android';

/**
 * Press feedback follows each platform's convention: Material ink ripple on
 * Android, a highlight/opacity change on iOS.
 */
export const ripple = {
  onLight: { color: 'rgba(34,48,107,0.12)', foreground: true },
  onDark: { color: 'rgba(255,255,255,0.24)', foreground: true },
  danger: { color: 'rgba(179,38,30,0.12)', foreground: true },
};
export const iosPressed = { opacity: 0.6 };
