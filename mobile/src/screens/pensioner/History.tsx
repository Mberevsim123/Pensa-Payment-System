import { useFocusEffect, useScrollToTop } from '@react-navigation/native';
import React, { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ActivityIndicator, RefreshControl, SectionList, Share, StyleSheet, View } from 'react-native';
import type { SectionListInstance } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { ApiError } from '../../api/client';
import { Wallet } from '../../api/endpoints';
import type { Transaction } from '../../api/types';
import { Empty, ErrorState, Gap, KeyValue, LinkButton, Loading, Notice, Panel, Pill, Screen, ScreenHeader, T } from '../../components/ui';
import { color, isIOS, radius, space } from '../../theme';
import { dateTime, naira } from '../../utils/format';
import { useLoad } from '../../utils/useLoad';
import { TxRow, txTitle } from './Home';

const monthKey = (iso: string) => new Date(iso).toLocaleDateString('en-NG', { month: 'long', year: 'numeric' });

/**
 * Full history with cursor pagination (infinite scroll), grouped by month.
 * Month headers stick on iOS (UITableView convention) and scroll away on
 * Android (Material lists don't pin subheaders).
 */
export default function History({ navigation }: any) {
  const [items, setItems] = useState<Transaction[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [state, setState] = useState<'loading' | 'idle' | 'more' | 'refreshing'>('loading');
  const [error, setError] = useState<string | null>(null);
  const listRef = useRef<SectionListInstance>(null);
  useScrollToTop(listRef as React.RefObject<never>);

  const load = useCallback(async (mode: 'first' | 'more' | 'refresh') => {
    setState(mode === 'more' ? 'more' : mode === 'refresh' ? 'refreshing' : 'loading');
    try {
      const page = await Wallet.transactions(mode === 'more' ? cursor : null);
      setItems((prev) => (mode === 'more' ? [...prev, ...page.items] : page.items));
      setCursor(page.next_cursor);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load history.');
    } finally {
      setState('idle');
    }
  }, [cursor]);

  useFocusEffect(useCallback(() => { load('first'); }, []));  // eslint-disable-line react-hooks/exhaustive-deps

  const sections = useMemo(() => {
    const out: { title: string; data: Transaction[] }[] = [];
    for (const t of items) {
      const k = monthKey(t.created_at);
      if (out.at(-1)?.title !== k) out.push({ title: k, data: [] });
      out.at(-1)!.data.push(t);
    }
    return out;
  }, [items]);

  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: color.wash }} edges={['top']}>
      <SectionList
        ref={listRef}
        sections={sections}
        keyExtractor={(t) => t.id}
        contentContainerStyle={{ padding: space.lg, paddingBottom: space.xxl }}
        stickySectionHeadersEnabled={isIOS}
        ListHeaderComponent={<View>
          <ScreenHeader title="History" />
          {error && items.length ? <><Notice tone="error">{error}</Notice><Gap /></> : null}
        </View>}
        renderSectionHeader={({ section }) => (
          <View style={styles.sectionHead} accessibilityRole="header"><T.Strong>{section.title}</T.Strong></View>
        )}
        renderItem={({ item, index, section }) => {
          const first = index === 0, last = index === section.data.length - 1;
          return (
            <View style={[styles.cell, first && styles.cellFirst, last && styles.cellLast]}>
              <TxRow t={item} last={last} onPress={() => navigation.navigate('TxDetail', { id: item.id })} />
            </View>
          );
        }}
        ListEmptyComponent={state === 'loading' ? <Loading />
          : error ? <ErrorState message={error} onRetry={() => load('first')} />
          : <Empty title="Nothing here yet" body="Pension payments and withdrawals will be listed here." />}
        ListFooterComponent={state === 'more' ? <ActivityIndicator style={{ margin: space.lg }} color={color.indigo} /> : undefined}
        onEndReached={() => cursor && state === 'idle' && load('more')}
        onEndReachedThreshold={0.4}
        refreshControl={<RefreshControl refreshing={state === 'refreshing'} onRefresh={() => load('refresh')} tintColor={color.indigo} colors={[color.indigo]} />}
      />
    </SafeAreaView>
  );
}

const STATUS = { SUCCESS: 'Completed', FAILED: 'Failed', PENDING: 'Processing', REVERSED: 'Reversed' } as const;

export function TxDetail({ route, navigation }: any) {
  const { data: t, error, retry, retrying } = useLoad(() => Wallet.transaction(route.params.id));

  // Native share sheet (UIActivityViewController / Android Sharesheet) for the receipt.
  useLayoutEffect(() => {
    if (!t) return;
    const share = () => Share.share({
      title: 'Pensa receipt',
      message: [
        `Pensa receipt — ${txTitle(t)}`,
        `Amount: ${naira(t.direction === 'CREDIT' ? t.amount : -t.amount, { sign: true })}`,
        `Status: ${STATUS[t.status]}`,
        `Date: ${dateTime(t.created_at)}`,
        t.description ? `Description: ${t.description}` : null,
        `Reference: ${t.reference}`,
      ].filter(Boolean).join('\n'),
    }).catch(() => {});
    navigation.setOptions({ headerRight: () => <LinkButton label="Share" onPress={share} /> });
  }, [t, navigation]);

  if (!t) return <Screen stack>{error ? <ErrorState message={error} onRetry={retry} retrying={retrying} /> : <Loading />}</Screen>;
  const tone = t.status === 'SUCCESS' ? 'credit' : t.status === 'FAILED' ? 'danger' : 'warn';
  return (
    <Screen stack>
      <T.Muted>{txTitle(t)}</T.Muted>
      <T.Hero style={{ color: t.direction === 'CREDIT' ? color.credit : color.ink }} numberOfLines={1} adjustsFontSizeToFit>
        {naira(t.direction === 'CREDIT' ? t.amount : -t.amount, { sign: true })}
      </T.Hero>
      <View style={{ marginVertical: space.md }}>
        <Pill tone={tone} label={STATUS[t.status]} />
      </View>
      {t.failure_reason ? <><Notice tone="error" title="Why it failed">{t.failure_reason}</Notice><Gap /></> : null}
      {t.status === 'PENDING' ? <><Notice tone="info">Your bank is confirming this transfer. We’ll notify you as soon as it lands.</Notice><Gap /></> : null}
      <Panel>
        <KeyValue k="Description" v={t.description || '—'} />
        <KeyValue k="Date" v={dateTime(t.created_at)} />
        {t.completed_at ? <KeyValue k="Completed" v={dateTime(t.completed_at)} /> : null}
        <KeyValue k="Reference" v={t.reference} last />
      </Panel>
      <T.Muted style={{ marginTop: space.md }}>Quote the reference if you contact your PFA about this payment. Press and hold it to copy.</T.Muted>
    </Screen>
  );
}

const styles = StyleSheet.create({
  sectionHead: { backgroundColor: color.wash, paddingTop: space.lg, paddingBottom: space.sm },
  cell: { backgroundColor: color.surface, paddingHorizontal: space.md, borderColor: color.line, borderLeftWidth: 1, borderRightWidth: 1, overflow: 'hidden' },
  cellFirst: { borderTopWidth: 1, borderTopLeftRadius: radius.md, borderTopRightRadius: radius.md },
  cellLast: { borderBottomWidth: 1, borderBottomLeftRadius: radius.md, borderBottomRightRadius: radius.md },
});
