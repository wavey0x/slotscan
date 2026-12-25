import Link from 'next/link';
import { CopyButton } from '@/components/ui/CopyButton';
import { DetailPopover, DetailSection } from '@/components/ui/DetailPopover';
import { getAddressExplorerUrl } from '@/lib/constants';
import {
  contractDisplayLabel,
  contractResolutionNotice,
  contractResolutionStatus,
} from '@/lib/contract-resolution';
import type { ContractHistoryResponse } from '@/lib/types';
import { cn, truncateAddress, truncateHash } from '@/lib/utils';

export function FullAddress({
  address,
  chain,
  copyLabel,
}: {
  address: string;
  chain: string;
  copyLabel: string;
}) {
  return (
    <span className="flex min-w-0 max-w-full items-center gap-0.5 font-mono text-xs">
      <a
        href={getAddressExplorerUrl(chain, address)}
        target="_blank"
        rel="noopener noreferrer"
        title="View on Etherscan"
        className="min-w-0 text-gray-700 [overflow-wrap:anywhere]"
      >
        <span className="sm:hidden">{truncateHash(address, 8)}</span>
        <span className="hidden sm:inline">{address}</span>
      </a>
      <CopyButton value={address} label={copyLabel} className="-my-0.5" />
    </span>
  );
}

/** Code addresses that wrote through this contract's storage. */
export function writtenBy(contract: ContractHistoryResponse): string[] {
  const storage = contract.storage_address.toLowerCase();
  return Array.from(new Set(
    contract.implementation_addresses.map((address) => address.toLowerCase()),
  )).filter((address) => address !== storage);
}

function ContractPopover({
  contract,
  chain,
  children,
}: {
  contract: ContractHistoryResponse;
  chain: string;
  children: React.ReactNode;
}) {
  const implementations = writtenBy(contract);
  return (
    <DetailPopover
      hoverOnly
      delay={300}
      className="block w-fit max-w-full"
      dialogLabel={`Contract details: ${contractDisplayLabel(contract)}`}
      content={(
        <div className="space-y-1.5">
          <DetailSection title={contractDisplayLabel(contract)}>
            <FullAddress address={contract.storage_address} chain={chain} copyLabel="Copy contract address" />
          </DetailSection>
          {implementations.length > 0 && (
            <DetailSection title="Written by">
              {implementations.map((address) => (
                <FullAddress
                  key={address}
                  address={address}
                  chain={chain}
                  copyLabel={`Copy implementation address ${truncateAddress(address)}`}
                />
              ))}
            </DetailSection>
          )}
        </div>
      )}
    >
      {children}
    </DetailPopover>
  );
}

/** A contract's name, or its address when it has none. */
export function ContractName({
  contract,
  chain,
  suffix = false,
}: {
  contract: ContractHistoryResponse;
  chain: string;
  /** Tell apart contracts that share a name when no address follows. */
  suffix?: boolean;
}) {
  return (
    <ContractPopover contract={contract} chain={chain}>
      <Link
        href={`/${chain}/${contract.storage_address}`}
        data-testid="contract-name"
        className={cn('block truncate font-semibold text-gray-900', !contract.name && 'font-mono text-xs font-medium')}
      >
        {contract.name ?? truncateAddress(contract.storage_address)}
        {suffix && contract.name && (
          <span className="font-mono text-2xs font-normal text-gray-400">
            ·{contract.storage_address.slice(-4)}
          </span>
        )}
      </Link>
    </ContractPopover>
  );
}

export function ContractAddress({ contract, chain }: { contract: ContractHistoryResponse; chain: string }) {
  if (!contract.name) return null;
  return (
    <ContractPopover contract={contract} chain={chain}>
      <span className="block truncate font-mono text-2xs text-gray-400">
        {truncateAddress(contract.storage_address)}
      </span>
    </ContractPopover>
  );
}

export function hasContractNote(contract: ContractHistoryResponse): boolean {
  return contractResolutionNotice(contract) !== null
    || contract.layout_provenance === 'bytecode_equivalent';
}

/** What limits the evidence for a contract, said once. */
export function ContractNote({ contract, chain }: { contract: ContractHistoryResponse; chain: string }) {
  const notice = contractResolutionNotice(contract);
  const status = contractResolutionStatus(contract);
  const source = contract.layout_provenance === 'bytecode_equivalent'
    ? contract.layout_source_address
    : null;
  return (
    <span data-testid="contract-note" className="flex flex-wrap gap-x-3 text-gray-400">
      {notice && (
        <span className={cn((status === 'timed_out' || status === 'failed') && 'text-amber-700 dark:text-amber-400')}>
          {notice}
        </span>
      )}
      {source && (
        <span>
          Layout from verified bytecode-equivalent{' '}
          <a
            href={getAddressExplorerUrl(chain, source)}
            target="_blank"
            rel="noopener noreferrer"
            title={source}
            className="font-mono text-xs text-gray-500"
          >
            {truncateAddress(source)}
          </a>
          <CopyButton value={source} label="Copy layout source address" className="-my-1" />
        </span>
      )}
    </span>
  );
}
