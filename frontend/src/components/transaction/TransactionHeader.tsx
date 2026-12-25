import { RefreshCw } from 'lucide-react';
import {
  EntityHeader,
  ExplorerButton,
  MetadataItem,
  StatusPill,
} from '@/components/layout/EntityHeader';
import { CopyButton } from '@/components/ui/CopyButton';
import { getAddressExplorerUrl, getBlockExplorerUrl, getTxExplorerUrl } from '@/lib/constants';
import { TransactionStorageHistoryResponse } from '@/lib/types';
import { truncateAddress, truncateHash } from '@/lib/utils';

function AddressLink({ chain, address, name, copyLabel }: {
  chain: string;
  address: string | null;
  name?: string | null;
  copyLabel: string;
}) {
  if (!address) return <span>—</span>;
  return (
    <span className="inline-flex min-w-0 items-center gap-1">
      {name && <span className="truncate text-gray-700">{name}</span>}
      <a
        href={getAddressExplorerUrl(chain, address)}
        target="_blank"
        rel="noopener noreferrer"
        title={address}
        className="font-mono text-xs text-gray-500"
      >
        {truncateAddress(address)}
      </a>
      <CopyButton value={address} label={copyLabel} className="-my-1 -ml-0.5" />
    </span>
  );
}

export function TransactionHeader({
  chain,
  data,
  resolutionRetry,
}: {
  chain: string;
  data: TransactionStorageHistoryResponse;
  resolutionRetry?: {
    onClick: () => void;
    pending: boolean;
  };
}) {
  const toAddress = data.to_address ?? data.created_contract;
  const nameOf = (address: string | null) => data.contracts.find(
    (contract) => contract.storage_address.toLowerCase() === address?.toLowerCase(),
  )?.name;

  return (
    <EntityHeader
      title={(
        <div className="flex min-w-0 items-center gap-1.5">
          <h1 className="min-w-0 truncate font-mono text-lg font-semibold tracking-tight sm:text-xl" title={data.tx_hash}>
            <span className="hidden sm:inline">{truncateHash(data.tx_hash, 8)}</span>
            <span className="sm:hidden">{truncateHash(data.tx_hash, 6)}</span>
          </h1>
          <CopyButton value={data.tx_hash} label="Copy transaction hash" size="md" />
          {resolutionRetry && (
            <button
              type="button"
              onClick={resolutionRetry.onClick}
              disabled={resolutionRetry.pending}
              aria-label="Retry contract resolution"
              aria-busy={resolutionRetry.pending}
              title={resolutionRetry.pending
                ? 'Retrying contract resolution…'
                : 'Retry unresolved contract names and storage layouts.'}
              className="touch-hitbox inline-flex h-5 w-5 shrink-0 items-center justify-center text-gray-400 transition-colors hover:text-gray-900 focus-visible:text-gray-900 disabled:cursor-wait"
            >
              <RefreshCw
                size={14}
                strokeWidth={1.75}
                className={resolutionRetry.pending ? 'animate-spin' : undefined}
              />
            </button>
          )}
        </div>
      )}
      status={data.status === 'reverted'
        ? <StatusPill tone="warning">Reverted</StatusPill>
        : <StatusPill tone="ok">Success</StatusPill>}
      actions={<ExplorerButton href={getTxExplorerUrl(chain, data.tx_hash)} />}
      meta={(
        <>
          <MetadataItem label="Block">
            <a
              href={getBlockExplorerUrl(chain, data.block_number)}
              target="_blank"
              rel="noopener noreferrer"
              className="text-gray-500"
            >
              {data.block_number.toLocaleString('en-US')}
            </a>
          </MetadataItem>
          <MetadataItem label="From">
            <AddressLink
              chain={chain}
              address={data.from_address}
              name={nameOf(data.from_address)}
              copyLabel="Copy sender address"
            />
          </MetadataItem>
          <MetadataItem label={data.to_address ? 'To' : 'Created'}>
            <AddressLink
              chain={chain}
              address={toAddress}
              name={nameOf(toAddress)}
              copyLabel={data.to_address ? 'Copy recipient address' : 'Copy created contract address'}
            />
          </MetadataItem>
        </>
      )}
    />
  );
}
