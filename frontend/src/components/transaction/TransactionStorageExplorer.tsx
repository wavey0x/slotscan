'use client';

import { memo, useDeferredValue, useEffect, useMemo, useState } from 'react';
import { usePathname, useSearchParams } from 'next/navigation';
import { TransactionHeader } from '@/components/transaction/TransactionHeader';
import { DataQuality } from '@/components/transaction/DataQuality';
import { WriteTable } from '@/components/transaction/WriteTable';
import { Loading } from '@/components/ui/Loading';
import { Notice } from '@/components/ui/Notice';
import { FilterInput, Toolbar } from '@/components/ui/Toolbar';
import { ViewSwitch } from '@/components/ui/ViewSwitch';
import { AddressNamesProvider, addressLabeler } from '@/lib/address-names';
import { APIError } from '@/lib/api';
import { useTransactionStorageHistory } from '@/lib/hooks/useTransactionStorageHistory';
import { useValueMode } from '@/lib/hooks/useValueMode';
import {
  ContractHistoryResponse,
  SlotChangeResponse,
} from '@/lib/types';
import {
  contractDisplayLabel,
  hasRetryableContractResolution,
} from '@/lib/contract-resolution';
import { groupByContract, groupInOrder, orderedWrites, WriteGroup, writesBySlot } from '@/lib/transaction-view';
import { cn, isAddress, removeRecentInspection, saveRecentInspection } from '@/lib/utils';

type ViewMode = 'order' | 'contract';

interface TransactionStorageExplorerProps {
  chain: string;
  txHash: string;
}

const VIEW_LABELS: Record<ViewMode, string> = { order: 'In order', contract: 'By contract' };

const MemoizedWriteTable = memo(WriteTable);

function searchableSlot(
  contract: ContractHistoryResponse,
  slot: SlotChangeResponse,
  labelOf: (address: string) => string,
) {
  const paths = [slot.variable_name, slot.variable_path, ...slot.resolved_paths];
  return [
    contractDisplayLabel(contract),
    contract.storage_address,
    ...contract.implementation_addresses,
    slot.slot,
    slot.slot_decimal,
    ...paths,
    // Keys show in-transaction contract names, so those names must match too.
    ...paths.flatMap((path) => path?.match(/0x[a-fA-F0-9]+/g) ?? []).filter(isAddress).map(labelOf),
    ...(slot.packed_fields ?? []).flatMap((field) => [field.name, field.type_label]),
  ].filter(Boolean).join(' ').toLowerCase();
}

function plural(count: number, noun: string) {
  return `${count.toLocaleString('en-US')} ${noun}${count === 1 ? '' : 's'}`;
}

export function TransactionStorageExplorer({ chain, txHash }: TransactionStorageExplorerProps) {
  const {
    data,
    isLoading,
    isFetching,
    error,
    refetch,
    resolutionAutoRetryFinished,
  } = useTransactionStorageHistory(chain, txHash);
  const [arrivedLater] = useState(!data);
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [search, setSearch] = useState('');
  const viewParam = searchParams.get('view');
  const focusParam = searchParams.get('focus')?.toLowerCase() || null;
  // A link to one contract opens on that contract's changes.
  const urlView: ViewMode = viewParam === 'contract' || (!viewParam && focusParam)
    ? 'contract'
    : 'order';
  const [requestedView, setRequestedView] = useState<ViewMode>(urlView);
  const [pendingView, setPendingView] = useState<ViewMode | null>(null);
  const [valueMode, selectValueMode] = useValueMode();
  const deferredSearch = useDeferredValue(search);
  // Assume an order until the data denies one, or the wrong view draws first.
  const hasOrder = data?.capabilities.execution_order_available ?? true;
  const view: ViewMode = hasOrder ? requestedView : 'contract';
  const selectedView = pendingView ?? view;
  const deferredRequest = useDeferredValue(requestedView);
  const deferredView: ViewMode = hasOrder ? deferredRequest : 'contract';
  const deferredValueMode = useDeferredValue(valueMode);
  const isViewPending = pendingView !== null || view !== deferredView;
  const showHex = deferredValueMode === 'hex';
  const loadedTxHash = data?.tx_hash;
  const transactionNotFound = error instanceof APIError && error.code === 'TX_NOT_FOUND';

  useEffect(() => {
    setRequestedView(urlView);
  }, [urlView]);

  useEffect(() => {
    if (!pendingView) return;

    let renderFrame: number | null = null;
    const paintFrame = window.requestAnimationFrame(() => {
      renderFrame = window.requestAnimationFrame(() => {
        setRequestedView(pendingView);
        setPendingView(null);
        const next = new URLSearchParams(window.location.search);
        next.set('view', pendingView);
        window.history.replaceState(null, '', `${pathname}?${next.toString()}`);
      });
    });

    return () => {
      window.cancelAnimationFrame(paintFrame);
      if (renderFrame !== null) window.cancelAnimationFrame(renderFrame);
    };
  }, [pathname, pendingView]);

  useEffect(() => {
    if (!loadedTxHash) return;
    saveRecentInspection({
      chain,
      kind: 'transaction',
      value: loadedTxHash,
    });
  }, [chain, loadedTxHash]);

  useEffect(() => {
    if (!transactionNotFound) return;
    removeRecentInspection({
      chain,
      kind: 'transaction',
      value: txHash,
    });
  }, [chain, transactionNotFound, txHash]);

  useEffect(() => {
    if (!data || !focusParam) return;
    const focused = data.contracts.find(
      (contract) => contract.storage_address.toLowerCase() === focusParam
    );
    if (!focused) return;
    requestAnimationFrame(() => {
      document.getElementById(`owner-${focused.storage_address.slice(2)}`)?.scrollIntoView({ block: 'start' });
    });
  }, [data, focusParam]);

  const selectView = (mode: ViewMode) => {
    if (mode === view) {
      setPendingView(null);
      return;
    }
    setPendingView(mode);
  };

  const report = useMemo(() => {
    if (!data) return null;
    const writes = orderedWrites(data);
    return {
      writes,
      bySlot: writesBySlot(writes),
      labelOf: addressLabeler(data.contracts),
      sharedNames: new Set(data.contracts.map((contract) => contract.name ?? '').filter(
        (name, index, names) => names.indexOf(name) !== index,
      )),
    };
  }, [data]);

  const groups = useMemo((): WriteGroup[] => {
    if (!data || !report) return [];
    const query = deferredSearch.trim().toLowerCase();
    const matches = (contract: ContractHistoryResponse, slot: SlotChangeResponse) => (
      !query || searchableSlot(contract, slot, report.labelOf).includes(query)
    );
    if (deferredView === 'order') {
      return groupInOrder(
        report.writes.filter(({ contract, slot }) => matches(contract, slot)),
        report.bySlot,
      );
    }
    return groupByContract(
      data.contracts.map((contract) => ({
        ...contract,
        slots: contract.slots.filter((slot) => matches(contract, slot)),
      })).filter((contract) => contract.slots.length > 0 || !query),
      report.bySlot,
      data.capabilities.execution_order_available,
    );
  }, [data, deferredSearch, deferredView, report]);

  if (isLoading) {
    return <Loading message="Analyzing transaction" subtitle="Large traces may take up to two minutes." />;
  }
  if (error) {
    return (
      <Notice tone="error" title="Transaction request failed">
        <p className="mt-1">{(error as Error).message}</p>
        <button
          type="button"
          onClick={() => { void refetch(); }}
          disabled={isFetching}
          aria-busy={isFetching}
          className="mt-3 text-gray-900 underline underline-offset-2 disabled:text-gray-500"
        >
          {isFetching ? 'Retrying…' : 'Retry'}
        </button>
      </Notice>
    );
  }
  if (!data) return null;
  if (data.trace_unavailable) {
    return (
      <Notice title="Tracing unavailable">
        The RPC could not provide complete execution-time storage history.
      </Notice>
    );
  }

  const warnings = [
    data.degraded_reason === 'trace_limit'
      && 'Execution history exceeded a safety limit; proven net storage changes are shown.',
    data.degraded_reason === 'tracer_unavailable'
      && 'Execution tracing is unavailable; proven net storage changes are shown.',
    !data.capabilities.write_history_complete && 'Write history is incomplete.',
    !data.capabilities.values_complete && 'Some event before-values are unknown.',
    !data.capabilities.rollback_classification_complete && 'Rollback classification is incomplete.',
    !data.capabilities.state_reconciliation_complete && 'Replayed values did not fully reconcile with final state.',
    !data.capabilities.execution_order_available && 'Global execution order is unavailable.',
    !data.capabilities.code_attribution_complete
      && 'Effective code attribution is unavailable; raw slots are shown.',
  ].filter(Boolean) as string[];
  const retryableResolution = hasRetryableContractResolution(data.contracts);

  const { summary, capabilities } = data;
  const showSearch = summary.slots_written > 15 || data.contracts.length > 3;

  return (
    <AddressNamesProvider contracts={data.contracts}>
      <div className="w-full" data-testid="transaction-report">
        <TransactionHeader
          chain={chain}
          data={data}
          resolutionRetry={retryableResolution && resolutionAutoRetryFinished ? {
            onClick: () => { void refetch(); },
            pending: isFetching,
          } : undefined}
        />

        <DataQuality warnings={warnings} />

        <Toolbar testId="transaction-controls">
          <ViewSwitch
            label="View"
            className="flex-1 sm:flex-none"
            value={selectedView}
            options={[
              { value: 'order', label: VIEW_LABELS.order, disabled: !capabilities.execution_order_available },
              { value: 'contract', label: VIEW_LABELS.contract },
            ]}
            onChange={selectView}
          />
          <div
            className="order-first w-full text-gray-400 sm:order-none sm:mr-auto sm:w-auto"
            data-testid="transaction-summary"
          >
            {summary.sstore_events > 0 && (
              <><span className="text-gray-500">{plural(summary.sstore_events, 'write')}</span> to </>
            )}
            {plural(summary.slots_written, 'slot')} in {plural(summary.storage_owners, 'contract')}
            {summary.reverted_writes > 0 && (
              <span className="text-amber-700 dark:text-amber-400"> · {summary.reverted_writes} reverted</span>
            )}
          </div>
          {showSearch && (
            <FilterInput
              className="order-last w-full sm:order-none sm:w-auto sm:flex-[0_1_14rem] lg:basis-[17rem]"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              aria-label="Filter writes"
              placeholder="Contract, variable, address or slot"
            />
          )}
          <ViewSwitch
            label="Values"
            className="flex-1 sm:flex-none"
            value={valueMode}
            options={[
              { value: 'decoded', label: 'Decoded' },
              { value: 'hex', label: 'Hex' },
            ]}
            onChange={selectValueMode}
          />
        </Toolbar>

        <div className="relative">
          {isViewPending && (
            <>
              <span className="sr-only" data-testid="view-loading-status" role="status">
                Loading {VIEW_LABELS[selectedView].toLowerCase()} view
              </span>
              <div
                className="view-loading-glimmer pointer-events-none z-10"
                data-testid="view-loading-glimmer"
                aria-hidden="true"
              />
            </>
          )}
          <div
            className={cn(
              'min-w-0',
              isViewPending && 'pointer-events-none select-none opacity-40',
            )}
            data-testid="transaction-results"
            aria-busy={isViewPending}
            aria-hidden={isViewPending}
          >
            {groups.length > 0 ? (
              <MemoizedWriteTable
                groups={groups}
                chain={chain}
                view={deferredView}
                showHex={showHex}
                isOrdered={capabilities.execution_order_available}
                sharedNames={report!.sharedNames}
                // Going back restores the scroll position, and a focus link
                // jumps to a contract. Both need every row in place at once.
                inParts={arrivedLater && !focusParam}
              />
            ) : (
              <Notice className="mt-4 text-center">
                {deferredSearch.trim()
                  ? 'No writes match the filter'
                  : 'This transaction wrote no storage'}
              </Notice>
            )}
          </div>
        </div>
      </div>
    </AddressNamesProvider>
  );
}
