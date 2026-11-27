import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { Admin } from '../../api/endpoints';
import { useAuth } from '../../auth/AuthContext';
import { Avatar, Empty, ErrorState, Gap, KeyValue, Loading, Notice, Panel, Pill, Row, Screen, ScreenHeader, Section, T } from '../../components/ui';
import { color, iosPressed, isIOS, radius, ripple, space } from '../../theme';
import { monthLabel, naira, nairaWhole } from '../../utils/format';
import { useLoad } from '../../utils/useLoad';

export const RUN_LABEL: Record<string, [string, 'neutral' | 'credit' | 'danger' | 'warn' | 'indigo']> = {
  PENDING_APPROVAL: ['Awaiting approval', 'warn'], APPROVED: ['Approved', 'indigo'], PROCESSING: ['Paying', 'indigo'],
  COMPLETED: ['Completed', 'credit'], COMPLETED_WITH_ERRORS: ['Completed with errors', 'danger'], CANCELLED: ['Cancelled', 'neutral'],
};
const FLAG: Record<string, string> = {
  SUSPENDED: 'Suspended', KYC_REJECTED: 'Identity check failed', LIVENESS_OVERDUE: 'Proof of life overdue',
  REPEATED_PAYOUT_FAILURES: 'Repeated failed withdrawals',
};

/** Account entry point shared by every staff tab header. */
export function AccountButton({ navigation }: { navigation: { navigate: (s: string) => void } }) {
  const { me } = useAuth();
  return <Avatar name={me?.full_name ?? ''} onPress={() => navigation.navigate('Account')} />;
}

export default function Overview({ navigation }: any) {
  const { me, can } = useAuth();
  const { data, error, refresh, refreshing, retry, retrying } = useLoad(async () => {
    const [d, f] = await Promise.all([Admin.dashboard(), Admin.flagged()]);
    return { d, f };
  });
  const scope = me?.pfa_name ?? (me?.role === 'PENCOM_OFFICIAL' ? 'PenCom — all PFAs' : 'All PFAs');
  if (!data) return (
    <Screen>
      <ScreenHeader eyebrow={scope} title="Overview" accessory={<AccountButton navigation={navigation} />} />
      {error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />}
    </Screen>
  );
  const { d, f } = data;
  const coverage = d.pensioners.monthly_liability_kobo ? d.money.pool_balance_kobo / d.pensioners.monthly_liability_kobo : 0;
  const canApprove = can('override:approve_l1') || can('override:approve_l2');

  return (
    <Screen refreshing={refreshing} onRefresh={refresh}>
      <ScreenHeader eyebrow={scope} title={monthLabel(d.period)} accessory={<AccountButton navigation={navigation} />} />
      {error ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
      <View style={styles.lead} accessible accessibilityLabel={`Paid to pensioners this month: ${nairaWhole(d.money.disbursed_this_month_kobo)}`}>
        <T.Muted style={{ color: '#C9D0EC' }}>Paid to pensioners this month</T.Muted>
        <T.Hero style={{ color: '#fff' }} numberOfLines={1} adjustsFontSizeToFit>{nairaWhole(d.money.disbursed_this_month_kobo)}</T.Hero>
        <T.Body style={{ color: '#E4E8F7' }}>
          Pool holds {nairaWhole(d.money.pool_balance_kobo)} — {coverage >= 1 ? `${coverage.toFixed(1)} months of pensions` : 'not enough for a full month'}.
        </T.Body>
      </View>

      {/* At-a-glance tiles for the numbers staff act on; each opens the screen where they act. */}
      <View style={styles.tiles}>
        <Tile label="Need approval" value={d.pending_overrides} tone={d.pending_overrides ? 'warn' : 'ok'}
          onPress={canApprove ? () => navigation.navigate('ApprovalsTab') : undefined} />
        <Tile label="Proof of life overdue" value={d.pensioners.liveness_overdue} tone={d.pensioners.liveness_overdue ? 'danger' : 'ok'} />
        <Tile label="Withdrawals failed (30d)" value={d.money.payouts_failed_30d} tone={d.money.payouts_failed_30d ? 'danger' : 'ok'} />
      </View>

      <Section title="Pensioners">
        <Panel>
          <KeyValue k="Active" v={d.pensioners.active.toLocaleString()} />
          <KeyValue k="Identity verified" v={`${d.pensioners.kyc_verified.toLocaleString()} of ${d.pensioners.total.toLocaleString()}`} />
          <KeyValue k="Proof of life overdue" v={d.pensioners.liveness_overdue.toLocaleString()} />
          <KeyValue k="Due in next 30 days" v={d.pensioners.liveness_due_30d.toLocaleString()} />
          <KeyValue k="Monthly pension bill" v={naira(d.pensioners.monthly_liability_kobo)} last />
        </Panel>
      </Section>

      <Section title="Withdrawals">
        <Panel>
          <KeyValue k="This month" v={`${d.money.payouts_this_month} · ${naira(d.money.payouts_this_month_kobo)}`} />
          <KeyValue k="Waiting on banks" v={String(d.money.payouts_pending)} />
          <KeyValue k="Failed (30 days)" v={String(d.money.payouts_failed_30d)} last />
        </Panel>
      </Section>

      <Section title="Recent runs">
        {d.recent_runs.length ? (
          <Panel>
            {d.recent_runs.map((r, i) => (
              <Row key={r.id} title={monthLabel(r.period)} subtitle={`${r.paid_count} paid · ${r.skipped_count} skipped · ${r.failed_count} failed`}
                right={<Pill label={RUN_LABEL[r.status][0]} tone={RUN_LABEL[r.status][1]} />} last={i === d.recent_runs.length - 1}
                onPress={() => navigation.navigate('RunDetail', { id: r.id })} />
            ))}
          </Panel>
        ) : <Empty title="No runs yet" />}
      </Section>

      <Section title={`Flagged accounts${f.length ? ` (${f.length})` : ''}`}>
        {f.length ? (
          <Panel>
            {f.slice(0, 15).map((x, i) => (
              <Row key={x.pensioner_id} title={x.name} subtitle={`${x.rsa_pin}\n${x.flags.map((k) => FLAG[k] ?? k).join(', ')}`}
                last={i === Math.min(f.length, 15) - 1} onPress={() => navigation.navigate('PensionerDetail', { id: x.pensioner_id })} />
            ))}
          </Panel>
        ) : <Empty title="Nothing flagged" body="Every active pensioner is verified and paid." />}
      </Section>
    </Screen>
  );
}

function Tile({ label, value, tone, onPress }: { label: string; value: number; tone: 'ok' | 'warn' | 'danger'; onPress?: () => void }) {
  const c = tone === 'ok' ? color.ink : tone === 'warn' ? color.warnInk : color.danger;
  return (
    <Pressable onPress={onPress} disabled={!onPress} accessibilityRole={onPress ? 'button' : 'text'} accessibilityLabel={`${label}: ${value}`}
      accessibilityHint={onPress ? 'Opens the list' : undefined} android_ripple={onPress ? ripple.onLight : undefined} style={({ pressed }) => [styles.tile, pressed && isIOS && iosPressed]}>
      <T.Title style={{ color: c, fontVariant: ['tabular-nums'] }}>{value.toLocaleString()}</T.Title>
      <T.Muted numberOfLines={2}>{label}</T.Muted>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  lead: { backgroundColor: color.indigo, borderRadius: radius.lg, padding: space.lg, gap: space.xs },
  tiles: { flexDirection: 'row', gap: space.sm, marginTop: space.md },
  tile: { flex: 1, backgroundColor: color.surface, borderRadius: radius.md, borderWidth: 1, borderColor: color.line, padding: space.md, minHeight: 96, overflow: 'hidden' },
});
