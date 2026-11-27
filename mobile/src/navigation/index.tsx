import { createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import { createNavigationContainerRef, DefaultTheme, NavigationContainer } from '@react-navigation/native';
import { createNativeStackNavigator, NativeStackNavigationOptions } from '@react-navigation/native-stack';
import * as Notifications from 'expo-notifications';
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { AppState, Platform, Pressable, Text, View } from 'react-native';
import Svg, { Circle, Path, Rect } from 'react-native-svg';
import { Admin, Inbox } from '../api/endpoints';
import { useAuth } from '../auth/AuthContext';
import { Loading } from '../components/ui';
import Approvals, { isWaitingFor } from '../screens/admin/Approvals';
import Audit from '../screens/admin/Audit';
import Overview from '../screens/admin/Overview';
import Pensioners, { Enroll, PensionerDetail } from '../screens/admin/Pensioners';
import Runs, { RunDetail } from '../screens/admin/Runs';
import Register from '../screens/onboarding/Register';
import SignIn from '../screens/onboarding/SignIn';
import Welcome from '../screens/onboarding/Welcome';
import Accounts, { LinkAccount } from '../screens/pensioner/Accounts';
import History, { TxDetail } from '../screens/pensioner/History';
import Home from '../screens/pensioner/Home';
import Liveness from '../screens/pensioner/Liveness';
import VerifyIdentity from '../screens/pensioner/VerifyIdentity';
import Profile, { Notifications as Alerts, SetPin, StaffAccount } from '../screens/pensioner/Profile';
import Withdraw from '../screens/pensioner/Withdraw';
import Transfer from '../screens/pensioner/Transfer';
import Deposit from '../screens/pensioner/Deposit';
import { color, font, iosPressed, isAndroid, isIOS } from '../theme';

const Stack = createNativeStackNavigator();
const Tabs = createBottomTabNavigator();
export const navigationRef = createNavigationContainerRef();

const navTheme = { ...DefaultTheme, colors: { ...DefaultTheme.colors, background: color.wash, primary: color.indigo, text: color.ink, card: color.surface, border: color.line, notification: color.danger } };

/** Native header everywhere: platform back affordance, title alignment and transitions come from the OS. */
const stackOpts: NativeStackNavigationOptions = {
  headerTitleStyle: { fontFamily: font.bold, fontSize: 20, color: color.ink },
  headerTintColor: color.indigo, headerShadowVisible: false, headerStyle: { backgroundColor: color.wash },
  headerBackButtonDisplayMode: 'minimal', contentStyle: { backgroundColor: color.wash },
};

/**
 * Self-contained tasks (withdraw, add account, set PIN, enrol) open as a sheet on
 * iOS with a Cancel button, per the HIG. Android has no sheet convention for
 * full tasks, so they push normally with the system back arrow.
 */
const task = (title: string) => ({ navigation }: { navigation: { goBack: () => void } }): NativeStackNavigationOptions => ({
  title,
  presentation: isIOS ? 'modal' : 'card',
  headerLeft: isIOS ? () => (
    <Pressable onPress={navigation.goBack} hitSlop={12} accessibilityRole="button" style={({ pressed }) => pressed && iosPressed}>
      <Text style={{ fontFamily: font.regular, fontSize: 17, color: color.indigo }}>Cancel</Text>
    </Pressable>
  ) : undefined,
});

// Simple line icons drawn to match the type weight.
type IconName = 'home' | 'list' | 'bell' | 'user' | 'chart' | 'run' | 'check' | 'people' | 'shield';
function Icon({ name, focused }: { name: IconName; focused: boolean }) {
  const c = focused ? color.indigo : color.inkMuted;
  const p = { stroke: c, strokeWidth: focused ? 2.4 : 2, fill: 'none', strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const };
  const shapes: Record<IconName, React.ReactNode> = {
    home: <Path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z" {...p} />,
    list: <><Path d="M8 6h12M8 12h12M8 18h12" {...p} /><Circle cx="4" cy="6" r="1" fill={c} /><Circle cx="4" cy="12" r="1" fill={c} /><Circle cx="4" cy="18" r="1" fill={c} /></>,
    bell: <Path d="M6 16V11a6 6 0 0112 0v5l2 2H4zM10 21h4" {...p} />,
    user: <><Circle cx="12" cy="8" r="4" {...p} /><Path d="M4 21c1-4 4-6 8-6s7 2 8 6" {...p} /></>,
    chart: <Path d="M4 20V10M10 20V4M16 20v-7M22 20H2" {...p} />,
    run: <><Rect x="3" y="5" width="18" height="15" rx="2" {...p} /><Path d="M3 10h18M8 3v4M16 3v4" {...p} /></>,
    check: <><Circle cx="12" cy="12" r="9" {...p} /><Path d="M8 12l3 3 5-6" {...p} /></>,
    people: <><Circle cx="9" cy="8" r="3.5" {...p} /><Path d="M2 20c.8-3.5 3.5-5 7-5s6.2 1.5 7 5M16 4.5a3.5 3.5 0 010 7M18 15c2 .6 3.4 2.2 4 5" {...p} /></>,
    shield: <Path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M9 12l2 2 4-4" {...p} />,
  };
  return <Svg width={24} height={24} viewBox="0 0 24 24">{shapes[name]}</Svg>;
}

const tabOpts = (icon: IconName, label: string, badge?: number) => ({
  tabBarIcon: ({ focused }: { focused: boolean }) => <Icon name={icon} focused={focused} />,
  tabBarLabel: ({ focused }: { focused: boolean }) => (
    <Text maxFontSizeMultiplier={1.3} numberOfLines={1}
      style={{ fontFamily: focused ? font.bold : font.regular, fontSize: 13, color: focused ? color.indigo : color.inkMuted }}>{label}</Text>
  ),
  tabBarAccessibilityLabel: badge ? `${label}, ${badge} new` : label,
  tabBarBadge: badge ? (badge > 99 ? '99+' : badge) : undefined,
  tabBarBadgeStyle: { backgroundColor: color.danger, fontFamily: font.bold, fontSize: 12 },
});
/**
 * Height comes from the navigator so the bar always clears the iOS home
 * indicator and Android gesture bar. On Android the bar hides with the keyboard
 * (Material behaviour); iOS keeps it, as UIKit does.
 */
const tabBar = {
  headerShown: false,
  tabBarHideOnKeyboard: isAndroid,
  tabBarStyle: { borderTopColor: color.line, backgroundColor: color.surface },
  tabBarItemStyle: { paddingTop: 4 },
};

/** Refreshes a badge count on mount, when the app returns to the foreground, and on demand. */
function useBadge(fetch: () => Promise<number>) {
  const [count, setCount] = useState(0);
  const fetchRef = useRef(fetch);
  useLayoutEffect(() => { fetchRef.current = fetch; }, [fetch]);
  const refresh = useCallback(() => { fetchRef.current().then(setCount).catch(() => {}); }, []);
  useEffect(() => {
    refresh();
    const sub = AppState.addEventListener('change', (s) => s === 'active' && refresh());
    return () => sub.remove();
  }, [refresh]);
  return { count, setCount, refresh };
}

function PensionerTabs() {
  const unread = useBadge(async () => (await Inbox.list()).unread);
  useEffect(() => {
    if (Platform.OS === 'web') return;
    const sub = Notifications.addNotificationReceivedListener(() => unread.refresh());
    return () => sub.remove();
  }, [unread.refresh]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Tabs.Navigator screenOptions={tabBar}>
      <Tabs.Screen name="HomeTab" component={Home} options={tabOpts('home', 'Home')} />
      <Tabs.Screen name="HistoryTab" component={History} options={tabOpts('list', 'History')} />
      <Tabs.Screen name="AlertsTab" component={Alerts} options={tabOpts('bell', 'Alerts', unread.count)}
        listeners={{ focus: () => unread.setCount(0) }} />
      <Tabs.Screen name="MeTab" component={Profile} options={tabOpts('user', 'Me')} />
    </Tabs.Navigator>
  );
}

/**
 * Staff tabs, gated by permission (3–5 tabs, within both platforms' limits).
 * Account and sign-out live behind the avatar in every tab header.
 */
function StaffTabs() {
  const { can, me } = useAuth();
  const approver = can('override:approve_l1') || can('override:approve_l2');
  const waiting = useBadge(async () => (approver ? (await Admin.overrides()).filter((o) => isWaitingFor(o, me, can)).length : 0));
  return (
    <Tabs.Navigator screenOptions={tabBar} screenListeners={{ focus: waiting.refresh }}>
      <Tabs.Screen name="OverviewTab" component={Overview} options={tabOpts('chart', 'Overview')} />
      <Tabs.Screen name="RunsTab" component={Runs} options={tabOpts('run', 'Runs')} />
      {approver ? <Tabs.Screen name="ApprovalsTab" component={Approvals} options={tabOpts('check', 'Approvals', waiting.count)} /> : null}
      <Tabs.Screen name="PensionersTab" component={Pensioners} options={tabOpts('people', 'Pensioners')} />
      {can('audit:read') ? <Tabs.Screen name="AuditTab" component={Audit} options={tabOpts('shield', 'Audit')} /> : null}
    </Tabs.Navigator>
  );
}

/** Tapping a payment push (also from a cold start) opens Alerts. */
function PushRouter({ ready }: { ready: boolean }) {
  const response = Notifications.useLastNotificationResponse();
  const handled = useRef<string | null>(null);
  useEffect(() => {
    const id = response?.notification.request.identifier;
    if (!ready || !id || handled.current === id || !navigationRef.isReady()) return;
    handled.current = id;
    navigationRef.navigate(...(['Main', { screen: 'AlertsTab' }] as never));
  }, [response, ready]);
  return null;
}

export default function RootNavigator() {
  const { status, me } = useAuth();
  const [ready, setReady] = useState(false);
  if (status === 'loading') return <View style={{ flex: 1, justifyContent: 'center', backgroundColor: color.wash }}><Loading /></View>;
  const pensioner = status === 'signedIn' && me?.role === 'PENSIONER';
  return (
    <NavigationContainer theme={navTheme} ref={navigationRef} onReady={() => setReady(true)}>
      {pensioner && Platform.OS !== 'web' ? <PushRouter ready={ready} /> : null}
      <Stack.Navigator screenOptions={stackOpts}>
        {status === 'signedOut' ? (
          <>
            <Stack.Screen name="Welcome" component={Welcome} options={{ headerShown: false }} />
            <Stack.Screen name="SignIn" component={SignIn} options={{ title: '' }} />
            <Stack.Screen name="Register" component={Register} options={{ title: '' }} />
          </>
        ) : pensioner ? (
          <>
            <Stack.Screen name="Main" component={PensionerTabs} options={{ headerShown: false }} />
            <Stack.Screen name="Withdraw" component={Withdraw} options={task('Withdraw')} />
            <Stack.Screen name="Transfer" component={Transfer} options={task('Send to Pensa')} />
            <Stack.Screen name="Deposit" component={Deposit} options={task('Add money')} />
            <Stack.Screen name="Accounts" component={Accounts} options={{ title: 'My accounts' }} />
            <Stack.Screen name="LinkAccount" component={LinkAccount} options={task('Add an account')} />
            <Stack.Screen name="Liveness" component={Liveness} options={{ title: 'Proof of life' }} />
            <Stack.Screen name="VerifyIdentity" component={VerifyIdentity} options={task('Verify identity')} />
            <Stack.Screen name="SetPin" component={SetPin} options={task('Transaction PIN')} />
            <Stack.Screen name="TxDetail" component={TxDetail} options={{ title: 'Receipt' }} />
          </>
        ) : (
          <>
            <Stack.Screen name="Staff" component={StaffTabs} options={{ headerShown: false }} />
            <Stack.Screen name="RunDetail" component={RunDetail} options={{ title: 'Disbursement run' }} />
            <Stack.Screen name="PensionerDetail" component={PensionerDetail} options={{ title: 'Pensioner' }} />
            <Stack.Screen name="Enroll" component={Enroll} options={task('Enrol pensioner')} />
            <Stack.Screen name="Account" component={StaffAccount} options={{ title: 'Account' }} />
          </>
        )}
      </Stack.Navigator>
    </NavigationContainer>
  );
}
