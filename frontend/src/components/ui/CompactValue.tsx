'use client';

import { ReactNode } from 'react';
import { HoverCell } from '@/components/ui/HoverCell';
import { useAddressLabel } from '@/lib/address-names';
import { digitGroups, deriveStorageValue } from '@/lib/storage-value';
import type { StorageValueMode, StorageValuePresentation } from '@/lib/storage-value';
import { getAddressExplorerUrl } from '@/lib/constants';
import { cn, isAddress } from '@/lib/utils';

function DigitGroups({ groups }: { groups: string[] }) {
  return (
    <>
      {groups.map((group, index) => (
        <span key={index} className="digit-group">{group}</span>
      ))}
    </>
  );
}

/** Every digit where they fit, the compact form where they do not. */
function integerDisplay(
  { display, digits, digitsFrom, full }: StorageValuePresentation,
  fits: boolean | undefined,
): ReactNode {
  if (!digits) return display;
  const grouped = <DigitGroups groups={digits} />;
  if (display === full || fits) return grouped;
  if (fits === false) return display;
  const [wide, narrow] = digitsFrom === 'lg'
    ? ['hidden lg:inline', 'lg:hidden']
    : ['hidden xl:inline', 'xl:hidden'];
  return (
    <>
      <span className={wide}>{grouped}</span>
      <span className={narrow}>{display}</span>
    </>
  );
}

/**
 * The one renderer for an individual decoded or encoded storage value. It owns
 * compact display, in-transaction address names, full disclosure, and copying.
 */
export function CompactValue({
  decoded,
  encoded = null,
  mode = 'decoded',
  missing = 'unknown',
  chainId,
  copyLabel = 'Copy value',
  className,
  fullAddress = false,
  digitsFit,
  hoverOnly = false,
}: {
  decoded: unknown;
  encoded?: string | null;
  mode?: StorageValueMode;
  missing?: string;
  chainId: string;
  copyLabel?: string;
  className?: string;
  /** Show all 42 characters of an address where the viewport has room. */
  fullAddress?: boolean;
  /** Whether every digit fits, when the caller knows better than the viewport. */
  digitsFit?: boolean;
  hoverOnly?: boolean;
}) {
  const addressLabel = useAddressLabel();
  const presentation = deriveStorageValue({ decoded, encoded, mode, missing });
  const { full, isInteger, isMissing } = presentation;
  const address = mode === 'decoded' && isAddress(full) ? full : null;
  const label = address ? addressLabel(address) : presentation.display;
  const explorerUrl = address ? getAddressExplorerUrl(chainId, address) : undefined;

  return (
    <span data-testid="compact-value" className="block min-w-0 max-w-full">
      <HoverCell
        display={address && fullAddress ? (
          <>
            <span className="hidden md:inline">{address}</span>
            <span className="md:hidden">{label}</span>
          </>
        ) : isInteger ? integerDisplay(presentation, digitsFit) : label}
        displayText={label}
        value={full}
        href={hoverOnly ? undefined : explorerUrl}
        detail={isMissing ? undefined : isInteger && label !== full ? (
          <span className="block whitespace-normal break-all font-mono">
            <DigitGroups groups={digitGroups(full)} />
          </span>
        ) : address && hoverOnly ? (
          <a
            href={explorerUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="block whitespace-normal break-all font-mono"
          >
            {address}
          </a>
        ) : undefined}
        copyLabel={copyLabel}
        className={cn('text-xs text-gray-900', isMissing && 'text-gray-400', className)}
        hoverOnly={hoverOnly}
      />
    </span>
  );
}
