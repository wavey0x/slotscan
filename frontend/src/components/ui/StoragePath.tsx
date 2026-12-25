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
            <span key={`${key}:${keyIndex}`} className="text-gray-500">
              <wbr />[
              {isAddress(key) ? (
                <a href={getAddressExplorerUrl(chainId, key)} target="_blank" rel="noopener noreferrer">
                  {key}
                </a>
              ) : key}
              {shouldShowCopyAction(key) && (
                <CopyButton
                  value={key}
                  label={`Copy mapping key ${isAddress(key) ? truncateAddress(key) : shortKey(key)}`}
                  className="-my-1"
                />
              )}
              ]
            </span>
          ))}
        </Fragment>
      ))}
    </span>
  );
}
