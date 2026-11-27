import React, { useState } from 'react';
import { ApiError } from '../../api/client';
import { Admin } from '../../api/endpoints';
import type { AuditEntry } from '../../api/types';
import { Button, ErrorState, Gap, Loading, Notice, Panel, Row, Screen, ScreenHeader, Section } from '../../components/ui';
import { haptic } from '../../utils/haptics';
import { dateTime } from '../../utils/format';
import { useLoad } from '../../utils/useLoad';
import { AccountButton } from './Overview';

const humanise = (a: string) => a.replace(/[._]/g, ' ').replace(/^\w/, (c) => c.toUpperCase());

/** PenCom compliance view: tamper-evident audit trail. */
export default function Audit({ navigation }: any) {
  const { data, error, refresh, refreshing, retry, retrying, setData } = useLoad(() => Admin.audit());
  const [check, setCheck] = useState<{ valid: boolean; checked: number; broken_at_id?: number } | null>(null);
  const [busy, setBusy] = useState<'verify' | 'more' | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [exhausted, setExhausted] = useState(false);

  const verify = async () => {
    setBusy('verify'); setMsg(null);
    try {
      const r = await Admin.verifyAudit();
      setCheck(r);
      if (r.valid) haptic.success(); else haptic.error();
    } catch (e) { setMsg((e as ApiError).message); } finally { setBusy(null); }
  };
  const more = async () => {
    if (!data?.length) return;
    setBusy('more'); setMsg(null);
    try {
      const next = await Admin.audit(data[data.length - 1].id);
      if (next.length < 40) setExhausted(true);
      setData([...data, ...next]);
    } catch (e) { setMsg((e as ApiError).message); } finally { setBusy(null); }
  };

  return (
    <Screen refreshing={refreshing} onRefresh={() => { setExhausted(false); refresh(); }}>
      <ScreenHeader title="Audit trail" accessory={<AccountButton navigation={navigation} />}
        subtitle="Every record is chained to the one before it, so any edit or deletion is detectable." />
      <Button label="Verify integrity" variant="secondary" onPress={verify} loading={busy === 'verify'} />
      {check ? <><Gap /><Notice tone={check.valid ? 'success' : 'error'} title={check.valid ? 'Audit trail intact' : 'Tampering detected'}>
        {check.valid ? `${check.checked.toLocaleString()} records checked.` : `Chain breaks at record #${check.broken_at_id}.`}
      </Notice></> : null}
      {msg || (error && data) ? <><Gap /><Notice tone="error">{msg || error}</Notice></> : null}
      <Section title="Latest activity">
        {!data ? (error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />) : (
          <Panel>
            {data.map((a: AuditEntry, i) => (
              <Row key={a.id} title={humanise(a.action)} subtitle={`${a.actor_role ?? 'SYSTEM'} · ${dateTime(a.created_at)}\n#${a.id} · ${a.hash.slice(0, 12)}`}
                last={i === data.length - 1} />
            ))}
          </Panel>
        )}
      </Section>
      {data && data.length >= 40 && !exhausted ? <><Gap /><Button label="Load older" variant="secondary" onPress={more} loading={busy === 'more'} /></> : null}
    </Screen>
  );
}
