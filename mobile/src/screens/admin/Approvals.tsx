import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { ApiError } from '../../api/client';
import { Admin } from '../../api/endpoints';
import type { Me, Override } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { Button, Empty, ErrorState, Field, Gap, Loading, Notice, Panel, Pill, Screen, ScreenHeader, Section, T } from '../../components/ui';
import { color, space } from '../../theme';
import { haptic } from '../../utils/haptics';
import { dateTime, naira } from '../../utils/format';
import { useLoad } from '../../utils/useLoad';
import { AccountButton } from './Overview';

const STAGE: Record<Override['status'], [string, 'warn' | 'indigo' | 'credit' | 'danger']> = {
  PENDING_L1: ['Needs PFA approval', 'warn'], PENDING_L2: ['Needs PenCom approval', 'indigo'],
  EXECUTED: ['Paid', 'credit'], REJECTED: ['Rejected', 'danger'],
};

/** Whether `me` can act on this request now. Shared with the tab badge. */
export const isWaitingFor = (o: Override, me: Me | null, can: (p: string) => boolean) =>
  (o.status === 'PENDING_L1' && can('override:approve_l1') && o.maker_id !== me?.id) ||
  (o.status === 'PENDING_L2' && can('override:approve_l2') && o.maker_id !== me?.id && o.l1_checker_id !== me?.id);

/** Two-level maker-checker for manual payments (FR10). */
export default function Approvals({ navigation }: any) {
  const { me, can } = useAuth();
  const { data, error, refresh, refreshing, retry, retrying } = useLoad(() => Admin.overrides());
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ tone: 'error' | 'success'; text: string } | null>(null);
  const [comment, setComment] = useState<Record<string, string>>({});

  const run = async (o: Override, approve: boolean) => {
    setBusy(o.id + approve);
    try {
      await Admin.decideOverride(o.id, approve, comment[o.id]);
      haptic.success();
      setMsg({ tone: 'success', text: approve ? (o.status === 'PENDING_L2' ? `Approved. ${naira(o.amount)} paid to ${o.pensioner_name}.` : 'Approved and sent to PenCom.') : 'Request rejected.' });
      await refresh();
    } catch (e) { haptic.error(); setMsg({ tone: 'error', text: (e as ApiError).message }); } finally { setBusy(null); }
  };

  const decide = (o: Override, approve: boolean) => {
    setMsg(null);
    if (!approve && !(comment[o.id] || '').trim()) { haptic.warn(); return setMsg({ tone: 'error', text: 'Add a short reason before rejecting.' }); }
    // Final approval moves money immediately — confirm with the amount and payee in the native dialog.
    if (approve && o.status === 'PENDING_L2') {
      return Alert.alert('Approve and pay now?', `${naira(o.amount)} will be paid to ${o.pensioner_name} straight away. This can’t be undone.`, [
        { text: 'Not yet', style: 'cancel' }, { text: 'Approve & pay', onPress: () => run(o, true) },
      ]);
    }
    if (!approve) {
      return Alert.alert('Reject this request?', `${o.pensioner_name} — ${naira(o.amount)}`, [
        { text: 'Cancel', style: 'cancel' }, { text: 'Reject', style: 'destructive', onPress: () => run(o, false) },
      ]);
    }
    run(o, true);
  };

  const waiting = (data || []).filter((o) => isWaitingFor(o, me, can));
  const rest = (data || []).filter((o) => !isWaitingFor(o, me, can));

  const card = (o: Override, actionable: boolean) => (
    <Panel key={o.id} style={{ marginBottom: space.md, paddingVertical: space.md }}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-start', gap: space.sm }}>
        <View style={{ flex: 1 }}>
          <T.Strong>{o.pensioner_name}</T.Strong>
          <T.Muted>{dateTime(o.created_at)}{o.maker_id === me?.id ? ' · requested by you' : ''}</T.Muted>
        </View>
        <T.Title style={{ fontVariant: ['tabular-nums'] }}>{naira(o.amount)}</T.Title>
      </View>
      <Gap h={space.sm} />
      <T.Body>{o.reason}</T.Body>
      <Gap h={space.sm} />
      <Pill label={STAGE[o.status][0]} tone={STAGE[o.status][1]} />
      {o.rejection_reason ? <T.Muted style={{ marginTop: space.xs }}>Reason: {o.rejection_reason}</T.Muted> : null}
      {actionable ? (
        <>
          <Gap />
          <Field label="Comment" value={comment[o.id] ?? ''} onChangeText={(v) => setComment({ ...comment, [o.id]: v })} placeholder="Required if rejecting" />
          <View style={{ flexDirection: 'row', gap: space.sm }}>
            <View style={{ flex: 1 }}><Button label="Reject" variant="danger" onPress={() => decide(o, false)} loading={busy === o.id + false} disabled={!!busy} /></View>
            <View style={{ flex: 1 }}><Button label={o.status === 'PENDING_L2' ? 'Approve & pay' : 'Approve'} onPress={() => decide(o, true)} loading={busy === o.id + true} disabled={!!busy} /></View>
          </View>
        </>
      ) : null}
    </Panel>
  );

  return (
    <Screen refreshing={refreshing} onRefresh={refresh}>
      <ScreenHeader title="Approvals" accessory={<AccountButton navigation={navigation} />}
        subtitle="Manual payments need a PFA checker and then a PenCom official. Nobody can approve their own request." />
      {msg ? <><Notice tone={msg.tone}>{msg.text}</Notice><Gap /></> : null}
      {!data ? (error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />) : (
        <>
          {error ? <Notice tone="error">{error}</Notice> : null}
          <Section title={`Waiting for you (${waiting.length})`}>
            {waiting.length ? waiting.map((o) => card(o, true)) : <Empty title="You’re all caught up" />}
          </Section>
          <Section title="Other requests">
            {rest.length ? rest.map((o) => card(o, false)) : <Empty title="No other requests" />}
          </Section>
        </>
      )}
      <T.Muted style={{ color: color.inkMuted, marginTop: space.lg }}>Request a manual payment from a pensioner’s record.</T.Muted>
    </Screen>
  );
}
