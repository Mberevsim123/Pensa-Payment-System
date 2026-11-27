/** Registers the device for Expo push notifications (payment alerts, FR6). Best-effort. */
import Constants from 'expo-constants';
import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';
import { Inbox } from '../api/endpoints';

Notifications.setNotificationHandler({
  handleNotification: async () => ({ shouldShowBanner: true, shouldShowList: true, shouldPlaySound: true, shouldSetBadge: false }),
});

export async function registerForPush() {
  try {
    if (!Device.isDevice || Platform.OS === 'web') return;
    if (Platform.OS === 'android') {
      // SDK 58 exports this enum via NotificationChannelManager.types; ESLint misses that re-export.
      // eslint-disable-next-line import/namespace
      await Notifications.setNotificationChannelAsync('payments', { name: 'Payments', importance: Notifications.AndroidImportance.HIGH });
    }
    let { status } = await Notifications.getPermissionsAsync();
    if (status !== 'granted') status = (await Notifications.requestPermissionsAsync()).status;
    if (status !== 'granted') return;
    const projectId = (Constants.expoConfig?.extra as { eas?: { projectId?: string } })?.eas?.projectId;
    const { data } = await Notifications.getExpoPushTokenAsync(projectId ? { projectId } : undefined);
    await Inbox.registerPush(data, Platform.OS);
  } catch {
    // Push is optional; SMS + in-app alerts still work.
  }
}
