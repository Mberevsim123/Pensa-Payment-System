import { AtkinsonHyperlegible_400Regular, AtkinsonHyperlegible_700Bold, useFonts } from '@expo-google-fonts/atkinson-hyperlegible';
import * as SplashScreen from 'expo-splash-screen';
import { StatusBar } from 'expo-status-bar';
import React, { useEffect } from 'react';
import { View } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { AppLock } from './src/auth/AppLock';
import { AuthProvider, useAuth } from './src/auth/AuthContext';
import RootNavigator from './src/navigation';
import { color } from './src/theme';
import { registerForPush } from './src/utils/push';

SplashScreen.preventAutoHideAsync().catch(() => {});

function PushRegistrar() {
  const { status } = useAuth();
  useEffect(() => { if (status === 'signedIn') registerForPush(); }, [status]);
  return null;
}

export default function App() {
  const [loaded] = useFonts({ AtkinsonHyperlegible_400Regular, AtkinsonHyperlegible_700Bold });
  useEffect(() => { if (loaded) SplashScreen.hideAsync().catch(() => {}); }, [loaded]);
  if (!loaded) return null;
  return (
    <SafeAreaProvider>
      <AuthProvider>
        <View style={{ flex: 1, backgroundColor: color.wash }}>
          <StatusBar style="dark" />
          <PushRegistrar />
          <RootNavigator />
          <AppLock />
        </View>
      </AuthProvider>
    </SafeAreaProvider>
  );
}
