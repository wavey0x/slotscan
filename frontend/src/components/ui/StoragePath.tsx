'use client';

import { Fragment } from 'react';
import { CopyButton } from '@/components/ui/CopyButton';
import { useAddressLabel } from '@/lib/address-names';
import { getAddressExplorerUrl } from '@/lib/constants';
import { parseStoragePath, shortKey } from '@/lib/storage-path';
import { cn, isAddress, shouldShowCopyAction, truncateAddress } from '@/lib/utils';

/**
 * One-line variable path. When space runs out the parents shorten first, so
 * the member that was written stays readable.
 */
export function StoragePath({ path, className }: { path: string; className?: string }) {
  const addressLabel = useAddressLabel();
  const segments = parseStoragePath(path).map(({ name, keys }) => (
    name + keys.map((key) => `[${isAddress(key) ? addressLabel(key) : shortKey(key)}]`).join('')
  ));
  const parents = segments.slice(0, -1).join('.');

  return (
    <span
      data-testid="storage-path"
      className={cn('flex min-w-0 max-w-full whitespace-nowrap font-mono text-xs', className)}
    >
      {parents && <span className="min-w-[4ch] shrink-[10000] truncate">{parents}</span>}
      <span className="min-w-0 truncate">{parents && '.'}{segments.at(-1)}</span>
    </span>
  );
}

/** One key with its own copy action. Phones show the middle-truncated form. */
function PathKey({ value, chainId }: { value: string; chainId: string }) {
  const address = isAddress(value);
  const compact = address ? truncateAddress(value) : shortKey(value);
  const text = compact === value ? value : (
    <>
      <span className="sm:hidden">{compact}</span>
      <span className="hidden sm:inline">{value}</span>
    </>
  );

  return (
    // An address fits any line whole; longer keys may still wrap on wide screens.
    <span className={cn('whitespace-nowrap text-gray-500', !address && 'sm:whitespace-normal')}>
      [
      {address ? (
        <a href={getAddressExplorerUrl(chainId, value)} target="_blank" rel="noopener noreferrer">
          {text}
        </a>
      ) : text}
      {shouldShowCopyAction(value) && (
        <CopyButton value={value} label={`Copy mapping key ${compact}`} className="-my-1 max-sm:w-3.5" />
      )}
      ]
    </span>
  );
}

/** The complete path. Keys copy one by one; names are structure, not values. */
export function FullStoragePath({ path, chainId }: { path: string; chainId: string }) {
  return (
    <span
      data-testid="full-storage-path"
      className="block min-w-0 font-mono text-xs text-gray-900 [overflow-wrap:anywhere]"
    >
      {parseStoragePath(path).map((segment, index) => (
        <Fragment key={`${segment.name}:${index}`}>
          {index > 0 && <><wbr />.</>}{segment.name}
          {segment.keys.map((key, keyIndex) => (
            <Fragment key={`${key}:${keyIndex}`}>
              <wbr /><PathKey value={key} chainId={chainId} />
            </Fragment>
          ))}
        </Fragment>
      ))}
    </span>
  );
}
