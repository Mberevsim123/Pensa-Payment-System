/**
 * Thin wrapper over expo-haptics so every call site is fire-and-forget and
 * silently no-ops where haptics aren't available (web, some Android devices).
 * iOS maps to the Taptic Engine; Android maps to the system vibrator patterns.
 */
import * as Haptics from 'expo-haptics';
import { Platform } from 'react-native';

const safe = (fn: () => Promise<void>) => {
  if (Platform.OS === 'web') return;
  fn().catch(() => {});
};

export const haptic = {
  /** Key presses, picker changes. */
  tap: () => safe(() => Haptics.selectionAsync()),
  /** Money moved, verification passed. */
  success: () => safe(() => Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success)),
  /** Wrong PIN, failed transfer. */
  error: () => safe(() => Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error)),
  /** Confirming something that needs attention. */
  warn: () => safe(() => Haptics.notificationAsync(Haptics.NotificationFeedbackType.Warning)),
};
