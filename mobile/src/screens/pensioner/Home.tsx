import React, { useState } from 'react';
import { LayoutChangeEvent, Pressable, StyleSheet, View } from 'react-native';
import { Wallet } from '../../api/endpoints';
import type { Transaction } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { AdirePattern } from '../../components/Adire';
import { Button, Empty, ErrorState, Gap, ScreenHeader, LinkButton, Loading, Notice, Panel, Row, Screen, Section, T } from '../../components/ui';
import { color, radius, space } from '../../theme';
import { daysUntil, greeting, naira, shortDate } from '../../utils/format';
import { haptic } from '../../utils/haptics';
import { useLoad } from '../../utils/useLoad';
import { kycPrompt } from './VerifyIdentity';

export function txTitle(t: Transaction) {
  switch (t.type) {
    case 'DISBURSEMENT': return 'Pension received';
    case 'OVERRIDE_DISBURSEMENT': return 'Pension adjustment';
    case 'PAYOUT': return t.status === 'FAILED' ? 'Withdrawal failed' : 'Withdrawal';
    case 'PAYOUT_REVERSAL': return 'Withdrawal refunded';
    case 'DEPOSIT': return 'Wallet deposit';
    case 'TRANSFER_IN': return 'Pensa transfer received';
    case 'TRANSFER_OUT': return 'Pensa transfer sent';
    default: return t.description || 'Transaction';
  }
}

export function TxRow({ t, onPress, last }: { t: Transaction; onPress?: () => void; last?: boolean }) {
  const status = t.status === 'PENDING' ? ' · processing' : t.status === 'FAILED' ? ' · failed' : '';
  return (
    <Row title={txTitle(t)} subtitle={`${shortDate(t.created_at)}${status}`} onPress={onPress} last={last}
      value={naira(t.direction === 'CREDIT' ? t.amount : -t.amount, { sign: true })}
      valueColor={t.status === 'FAILED' ? color.inkMuted : t.direction === 'CREDIT' ? color.credit : color.ink} />
  );
}

export default function Home({ navigation }: any) {
  const { me } = useAuth();
  const { data: w, error, refreshing, refresh, retry, retrying } = useLoad(Wallet.summary);
  const [hidden, setHidden] = useState(false);
  const [size, setSize] = useState({ width: 0, height: 0 });

  if (me && !me.pensioner) return (
    <Screen>
      <ScreenHeader title="Welcome to Pensa" />
      <Notice tone="info" title="Pension record not linked">
        Your account is ready, but pension record linking is not yet available for phone-only accounts. Your wallet requires a linked record.
      </Notice>
    </Screen>
  );
  if (!w) return <Screen>{error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />}</Screen>;
  const firstName = me?.pensioner?.first_name ?? me?.full_name.split(' ')[0];
  const liveDays = daysUntil(w?.liveness_valid_until ?? null);
  const kyc = kycPrompt(w.kyc_status);

  return (
    <Screen refreshing={refreshing} onRefresh={refresh}>
      <ScreenHeader eyebrow={`${greeting()},`} title={firstName ?? ''} />
      {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}

      {w ? (
        <>
          <View style={styles.card} onLayout={(e: LayoutChangeEvent) => setSize(e.nativeEvent.layout)}>
            {size.width > 0 && <AdirePattern width={size.width} height={size.height} opacity={0.12} />}
            <View style={styles.cardTop}>
              <T.Body style={{ color: '#D9DEF3' }}>Wallet balance</T.Body>
              <Pressable onPress={() => { haptic.tap(); setHidden((h) => !h); }} accessibilityRole="switch" accessibilityState={{ checked: !hidden }}
                accessibilityLabel="Show balance" hitSlop={12} style={{ minHeight: 44, justifyContent: 'center' }}>
                <T.Muted style={{ color: '#D9DEF3', textDecorationLine: 'underline' }}>{hidden ? 'Show' : 'Hide'}</T.Muted>
              </Pressable>
            </View>
            <T.Hero style={{ color: '#fff', marginTop: space.xs }} numberOfLines={1} adjustsFontSizeToFit accessibilityLabel={hidden ? 'Balance hidden' : undefined}>
              {hidden ? '₦ • • • • •' : naira(w.balance)}
            </T.Hero>
            <View style={styles.cardFoot}>
              <View>
                <T.Muted style={{ color: '#C9D0EC' }}>Next pension</T.Muted>
                <T.Strong style={{ color: '#fff' }}>{shortDate(w.next_payment_date)}</T.Strong>
              </View>
              <View style={{ alignItems: 'flex-end' }}>
                <T.Muted style={{ color: '#C9D0EC' }}>Monthly</T.Muted>
                <T.Strong style={{ color: '#fff' }}>{naira(w.monthly_pension_kobo)}</T.Strong>
              </View>
            </View>
          </View>
          <Gap />
          <View style={{ flexDirection: 'row', gap: space.sm }}>
            <View style={{ flex: 1 }}>
              <Button label="Withdraw" onPress={() => navigation.navigate('Withdraw')} disabled={w.status !== 'ACTIVE'} />
            </View>
            <View style={{ flex: 1 }}>
              <Button label="My accounts" variant="secondary" onPress={() => navigation.navigate('Accounts')} />
            </View>
          </View>

          <Gap h={space.sm} />
          <Button label="Send to a Pensa account" variant="secondary" onPress={() => navigation.navigate('Transfer')} disabled={w.status !== 'ACTIVE'} />

          <Gap h={space.sm} />
          <Button label="Add money" variant="secondary" onPress={() => navigation.navigate('Deposit')} disabled={w.status !== 'ACTIVE'} />

          {kyc ? (
            <><Gap /><Notice tone={kyc.tone} title={kyc.title}
              action={<Button label={kyc.action} onPress={() => navigation.navigate('VerifyIdentity',
                w.kyc_status === 'REVIEW_REQUIRED' ? { kind: 'NIN' } : undefined)} />}>
              {kyc.body}
            </Notice></>
          ) : null}
          {w.status !== 'ACTIVE' ? (
            <><Gap /><Notice tone="error" title="Your wallet is on hold">Withdrawals are paused. Please contact {w.pfa_name}.</Notice></>
          ) : null}
          {!me?.has_pin ? (
            <><Gap /><Notice tone="info" title="Set your 4-digit PIN" action={<Button label="Set PIN" variant="secondary" onPress={() => navigation.navigate('SetPin')} />}>
              You need a PIN to withdraw money and to use Pensa by USSD.
            </Notice></>
          ) : null}
          {w.liveness_required ? (
            <><Gap /><Notice tone="warn" title={liveDays && liveDays > 0 ? `Proof of life due in ${liveDays} days` : 'Confirm you’re alive to keep getting paid'}
              action={<Button label="Verify with camera" onPress={() => navigation.navigate('Liveness')} />}>
              Takes about a minute. No need to visit a verification centre.
            </Notice></>
          ) : null}

          <Section title="Recent activity" action={<LinkButton label="See all" onPress={() => navigation.navigate('HistoryTab')} />}>
            {w.recent.length ? (
              <Panel>
                {w.recent.map((t, i) => (
                  <TxRow key={t.id} t={t} last={i === w.recent.length - 1} onPress={() => navigation.navigate('TxDetail', { id: t.id })} />
                ))}
              </Panel>
            ) : <Empty title="No payments yet" body={`Your first pension from ${w.pfa_name} will appear here.`} />}
          </Section>

          <Gap h={space.lg} />
          <T.Muted>Paid by {w.pfa_name}. Total received through Pensa: {naira(w.total_received_kobo)}.</T.Muted>
        </>
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  card: { backgroundColor: color.indigo, borderRadius: radius.lg, padding: space.lg, overflow: 'hidden' },
  cardTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  cardFoot: {
    flexDirection: 'row', justifyContent: 'space-between', marginTop: space.lg, paddingTop: space.md,
    borderTopWidth: 1, borderTopColor: 'rgba(255,255,255,0.22)',
  },
});
