import React, { useState } from 'react';
import { Alert, View } from 'react-native';
import { ApiError } from '../../api/client';
import { Admin } from '../../api/endpoints';
import type { RunItem } from '../../api/types';
import { useAuth } from '../../auth/AuthContext';
import { currentPeriod, MonthStepper } from '../../components/DateInputs';
import { Button, Choice, Empty, ErrorState, Gap, KeyValue, Loading, Notice, Panel, Pill, Progress, Row, Screen, ScreenHeader, Section, T } from '../../components/ui';
import { color, space } from '../../theme';
import { haptic } from '../../utils/haptics';
import { dateTime, monthLabel, naira, shortDate } from '../../utils/format';
import { useLoad } from '../../utils/useLoad';
import { AccountButton, RUN_LABEL } from './Overview';

const REASON: Record<string, string> = {
  NOT_REGISTERED: 'Hasn’t set up Pensa', KYC_NOT_VERIFIED: 'Identity not verified', LIVENESS_EXPIRED: 'Proof of life overdue',
  PENSIONER_INACTIVE: 'Suspended', WALLET_UNAVAILABLE: 'Wallet on hold', INSUFFICIENT_POOL_FUNDS: 'Pool ran out of funds',
};

export default function Runs({ navigation }: any) {
  const { me, can } = useAuth();
  const { data: runs, error, refresh, refreshing, retry, retrying } = useLoad(Admin.runs);
  const { data: pfas } = useLoad(Admin.pfas);
  const [period, setPeriod] = useState(currentPeriod);
  const [pfaId, setPfaId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const create = async () => {
    setMsg(null);
    setBusy(true);
    try {
      const r = await Admin.createRun(period, me?.pfa_id ? undefined : pfaId ?? pfas?.[0]?.id);
      haptic.success();
      navigation.navigate('RunDetail', { id: r.id });
      refresh();
    } catch (e) { haptic.error(); setMsg((e as ApiError).message); } finally { setBusy(false); }
  };

  return (
    <Screen refreshing={refreshing} onRefresh={refresh}>
      <ScreenHeader title="Disbursements" accessory={<AccountButton navigation={navigation} />} />
      {can('run:create') ? (
        <Section title="Prepare a monthly run">
          <T.Muted style={{ marginBottom: space.sm }}>We check every pensioner’s eligibility. A second administrator must approve before anyone is paid.</T.Muted>
          {!me?.pfa_id && pfas && pfas.length > 1 ? (
            <Choice value={pfaId ?? pfas[0].id} onChange={setPfaId} options={pfas.map((p) => ({ value: p.id, label: p.code }))} />
          ) : null}
          <MonthStepper value={period} onChange={setPeriod} />
          {msg ? <><Notice tone="error">{msg}</Notice><Gap /></> : null}
          <Button label={`Prepare ${monthLabel(period)} run`} onPress={create} loading={busy} />
        </Section>
      ) : null}
      <Section title="All runs">
        {!runs ? (error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />) : runs.length === 0 ? <Empty title="No runs yet" /> : (
          <Panel>
            {runs.map((r, i) => (
              <Row key={r.id} title={monthLabel(r.period)} subtitle={`${naira(r.total_amount)} · ${r.eligible_count} eligible`}
                right={<Pill label={RUN_LABEL[r.status][0]} tone={RUN_LABEL[r.status][1]} />} last={i === runs.length - 1}
                onPress={() => navigation.navigate('RunDetail', { id: r.id })} />
            ))}
          </Panel>
        )}
      </Section>
    </Screen>
  );
}

export function RunDetail({ route }: any) {
  const { me, can } = useAuth();
  const id = route.params.id as string;
  const { data, error, refresh, refreshing, retry, retrying } = useLoad(async () => {
    const [run, exceptions] = await Promise.all([Admin.run(id), Admin.runItems(id, ['FAILED', 'SKIPPED'])]);
    return { run, exceptions: exceptions.items as RunItem[] };
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  if (!data) return <Screen stack>{error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />}</Screen>;
  const { run, exceptions } = data;

  const act = async (name: string, fn: () => Promise<unknown>) => {
    setMsg(null);
    setBusy(name);
    try { await fn(); haptic.success(); await refresh(); } catch (e) { haptic.error(); setMsg((e as ApiError).message); } finally { setBusy(null); }
  };
  const confirmPay = () => {
    haptic.warn();
    Alert.alert('Pay pensioners now?', `${run.eligible_count} pensioners will receive ${naira(run.total_amount)} in total. This can’t be undone.`, [
      { text: 'Not yet', style: 'cancel' }, { text: 'Pay now', onPress: () => act('execute', () => Admin.executeRun(run.id)) },
    ]);
  };
  const confirmCancel = () => {
    haptic.warn();
    Alert.alert('Cancel this run?', `Nobody will be paid from the ${monthLabel(run.period)} run. You can prepare a new one afterwards.`, [
      { text: 'Keep run', style: 'cancel' }, { text: 'Cancel run', style: 'destructive', onPress: () => act('cancel', () => Admin.cancelRun(run.id)) },
    ]);
  };
  const isMaker = run.created_by === me?.id;
  const progress = run.eligible_count ? run.paid_count / run.eligible_count : 0;
  const showProgress = ['PROCESSING', 'COMPLETED', 'COMPLETED_WITH_ERRORS'].includes(run.status);

  return (
    <Screen stack refreshing={refreshing} onRefresh={refresh}>
      <Pill label={RUN_LABEL[run.status][0]} tone={RUN_LABEL[run.status][1]} />
      <T.Display style={{ marginTop: space.sm }}>{monthLabel(run.period)}</T.Display>
      <T.Muted>{run.trigger === 'SCHEDULED' ? 'Started automatically on pay day' : 'Prepared manually'} · pay date {shortDate(run.scheduled_date)}</T.Muted>
      <Gap />
      {showProgress ? (
        <View style={{ marginBottom: space.md, gap: space.xs }}>
          <Progress value={progress} tone={run.failed_count ? color.danger : color.credit}
            label={`${run.paid_count} of ${run.eligible_count} paid`} />
          <T.Muted>{run.paid_count.toLocaleString()} of {run.eligible_count.toLocaleString()} paid ({Math.round(progress * 100)}%)</T.Muted>
        </View>
      ) : null}
      <Panel>
        <KeyValue k="To pay" v={`${run.eligible_count} · ${naira(run.total_amount)}`} />
        <KeyValue k="Paid" v={`${run.paid_count} · ${naira(run.paid_amount)}`} />
        <KeyValue k="Skipped (not eligible)" v={String(run.skipped_count)} />
        <KeyValue k="Failed" v={String(run.failed_count)} last={!run.completed_at} />
        {run.completed_at ? <KeyValue k="Finished" v={dateTime(run.completed_at)} last /> : null}
      </Panel>
      <Gap />
      {msg ? <><Notice tone="error">{msg}</Notice><Gap /></> : null}

      {run.status === 'PENDING_APPROVAL' ? (
        isMaker ? <Notice tone="info" title="Waiting for a second administrator">You prepared this run, so another administrator has to approve it.</Notice>
          : can('run:approve') ? <Button label="Approve run" onPress={() => act('approve', () => Admin.approveRun(run.id))} loading={busy === 'approve'} disabled={!!busy} /> : null
      ) : null}
      {(run.status === 'APPROVED' || run.status === 'PROCESSING') && can('run:execute')
        ? <Button label={run.status === 'PROCESSING' ? 'Resume payments' : 'Pay pensioners'} onPress={confirmPay} loading={busy === 'execute'} disabled={!!busy} /> : null}
      {(run.status === 'PENDING_APPROVAL' || run.status === 'APPROVED') && can('run:create') ? (
        <><Gap h={space.sm} /><Button label="Cancel run" variant="danger" loading={busy === 'cancel'} disabled={!!busy} onPress={confirmCancel} /></>
      ) : null}

      <Section title={`Exceptions${exceptions.length ? ` (${exceptions.length})` : ''}`}>
        {exceptions.length === 0 ? <Empty title="No exceptions" body="Everyone in this run was eligible." /> : (
          <Panel>
            {exceptions.map((x, i) => (
              <Row key={x.id} title={x.pensioner_name} subtitle={`${x.rsa_pin}\n${REASON[x.reason ?? ''] ?? x.reason}`}
                value={naira(x.amount)} valueColor={x.status === 'FAILED' ? color.danger : color.inkMuted} last={i === exceptions.length - 1} />
            ))}
          </Panel>
        )}
      </Section>
    </Screen>
  );
}
