import { usePreventRemove, useNavigation } from '@react-navigation/native';
import { useCallback, useRef } from 'react';

/**
 * Multi-step flows inside one screen (amount → PIN, PIN → confirm …).
 * While `active`, the header back button, the Android system back button and
 * the iOS swipe-back gesture step back one stage instead of leaving the flow.
 *
 * Returns `release()`: call it right before navigating away on purpose
 * (e.g. after success) so that one navigation is let through.
 */
export function useStepBack(active: boolean, onStepBack: () => void) {
  const navigation = useNavigation();
  const released = useRef(false);

  usePreventRemove(active, ({ data }) => {
    if (released.current) {
      released.current = false;
      navigation.dispatch(data.action);
      return;
    }
    onStepBack();
  });

  return useCallback(() => { released.current = true; }, []);
}
