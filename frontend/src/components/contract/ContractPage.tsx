'use client';

import { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import Link from 'next/link';
import {
  EntityHeader,
  ExplorerLink,
  MetadataItem,
  StatusPill,
} from '@/components/layout/EntityHeader';
import { LayoutTable } from '@/components/layout/LayoutTable';
import { buttonClass } from '@/components/ui/Button';
import { CopyButton } from '@/components/ui/CopyButton';
import { Loading } from '@/components/ui/Loading';
import { Notice } from '@/components/ui/Notice';
import { FilterInput, Toolbar } from '@/components/ui/Toolbar';
import { ViewSwitch } from '@/components/ui/ViewSwitch';
import { APIError } from '@/lib/api';
import { getAddressExplorerUrl, getBlockExplorerUrl } from '@/lib/constants';
import { useStorageView } from '@/lib/hooks/useStorageView';
import { useValueMode } from '@/lib/hooks/useValueMode';
import {
  saveRecentInspection,
  truncateAddress,
  truncateHash,
  updateRecentSearchName,
} from '@/lib/utils';

/** Below this a filter costs more attention than it saves. */
const FILTER_MIN_VARIABLES = 8;

interface ContractPageProps {
  chain: string;
  address: string;
}

function addressLink(chain: string, value: string, copyLabel: string) {
  return (
    <span className="inline-flex items-center gap-0.5">
      <a
        href={getAddressExplorerUrl(chain, value)}
        target="_blank"
        rel="noopener noreferrer"
        title={value}
        className="font-mono text-xs text-gray-500"
      >
        {truncateAddress(value)}
      </a>
      <CopyButton value={value} label={copyLabel} className="-my-1" />
    </span>
  );
}

export function ContractPage({ chain, address }: ContractPageProps) {
  const {
    data: view,
    isLoading,
    isFetching,
    error,
    refetch,
  } = useStorageView(chain, address, 'latest');
  const [valueMode, selectValueMode] = useValueMode();
  const [filter, setFilter] = useState('');
  const contract = view?.contract;
  const displayName = contract?.name || null;

  const isLoaded = Boolean(contract);

  useEffect(() => {
    if (!isLoaded) return;
    saveRecentInspection({
      chain,
      kind: 'contract',
      value: address,
    });
  }, [address, chain, isLoaded]);

  useEffect(() => {
    if (displayName) {
      updateRecentSearchName(chain, address, displayName);
    }
  }, [address, chain, displayName]);

  if (isLoading && !view) {
    return <Loading message="Loading storage layout" />;
  }

  if (!view) {
    const message = error instanceof APIError
      ? error.message
      : 'The contract storage view could not be loaded.';
    return (
      <Notice title="Storage view unavailable">
        <p>{message}</p>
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

  const isDelegated = !contract!.is_proxy
    && contract!.effective_code_address.toLowerCase() !== contract!.storage_address.toLowerCase();
  const blockNumber = BigInt(view.block_ref.number).toString();
  const layoutSource = contract!.layout_provenance === 'bytecode_equivalent'
    ? contract!.layout_source_address
    : null;
  const variableCount = view.layout.variables.length;
  const hasLayout = view.layout.status === 'ok' && Boolean(view.layout_id);

  return (
    <>
      <EntityHeader
        title={(
          <h1 className="min-w-0 truncate text-xl font-semibold tracking-tight sm:text-2xl">
            {displayName ?? <span className="font-mono">{truncateAddress(address)}</span>}
          </h1>
        )}
        status={(
          <>
            {isDelegated && <StatusPill>Delegated EOA</StatusPill>}
            {contract!.is_proxy && <StatusPill>Proxy</StatusPill>}
            {contract!.is_verified
              ? <StatusPill tone="ok">Verified</StatusPill>
              : <StatusPill>Unverified</StatusPill>}
          </>
        )}
        actions={(
          <Link
            href={`/${chain}/compare?from=${encodeURIComponent(address)}`}
            aria-label="Compare storage layout"
            className={buttonClass({ size: 'sm' })}
          >
            Compare with…
          </Link>
        )}
        meta={(
          <>
            <span className="inline-flex min-w-0 items-center gap-1 font-mono text-xs" title={address}>
              <span className="hidden sm:inline">{address}</span>
              <span className="sm:hidden">{truncateHash(address, 8)}</span>
              <CopyButton value={address} label="Copy contract address" />
              <ExplorerLink href={getAddressExplorerUrl(chain, address)} />
            </span>
            {isDelegated && (
              <>
                <MetadataItem label="Storage at">
                  {addressLink(chain, contract!.storage_address, 'Copy storage address')}
                </MetadataItem>
                <MetadataItem label="Executing code from">
                  {addressLink(chain, contract!.effective_code_address, 'Copy delegate address')}
                </MetadataItem>
              </>
            )}
            {contract!.is_proxy && (
              <MetadataItem label="Implementation">
                {addressLink(chain, contract!.effective_code_address, 'Copy implementation address')}
              </MetadataItem>
            )}
            {layoutSource && (
              <MetadataItem label="Layout from verified bytecode-equivalent">
                {addressLink(chain, layoutSource, 'Copy layout source address')}
              </MetadataItem>
            )}
          </>
        )}
      />

      <section>
        <Toolbar testId="layout-controls">
          <div className="flex w-full flex-wrap items-baseline gap-x-3 gap-y-0.5 text-gray-400 sm:mr-auto sm:w-auto">
            <h2 className="text-sm font-semibold">Storage layout</h2>
            <span className="relative whitespace-nowrap pr-4 tabular-nums">
              at block{' '}
              <a
                href={getBlockExplorerUrl(chain, blockNumber)}
                target="_blank"
                rel="noopener noreferrer"
                className="text-gray-500"
              >
                {BigInt(blockNumber).toLocaleString('en-US')}
              </a>
              {isFetching && (
                <span role="status" className="absolute inset-y-0 right-0 flex items-center">
                  <RefreshCw aria-hidden="true" size={12} className="motion-safe:animate-spin" />
                  <span className="sr-only">Refreshing…</span>
                </span>
              )}
            </span>
            {error && <span className="text-red">Refresh failed · showing last exact block</span>}
          </div>
          {hasLayout && variableCount > FILTER_MIN_VARIABLES && (
            <FilterInput
              className="flex-1 sm:flex-[0_1_13rem]"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              aria-label="Filter variables"
              placeholder="Filter variables"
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

        {!hasLayout ? (
          <Notice className="mt-4" title="Storage layout unavailable">
            {view.layout.status === 'unverified'
              ? 'Published source code is unavailable for this contract.'
              : 'The published source could not produce a supported storage layout.'}
          </Notice>
        ) : (
          <>
            {view.values.status === 'error' && (
              <Notice className="my-4" tone="error" title="Values could not be read at this block.">
                The verified layout remains available.
              </Notice>
            )}
            <LayoutTable
              key={`${address}:${view.layout_id}`}
              target={{
                chainId: chain,
                address,
                blockRef: view.block_ref,
                layoutId: view.layout_id!,
              }}
              layout={view.layout}
              values={view.values.items}
              showHex={valueMode === 'hex'}
              filter={filter}
            />
          </>
        )}
      </section>
    </>
  );
}
