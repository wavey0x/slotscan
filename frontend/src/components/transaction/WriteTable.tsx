'use client';

import { memo, MouseEvent, ReactNode, startTransition, useEffect, useMemo, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { CompactValue } from '@/components/ui/CompactValue';
import { DataTable, dataTableHeadCellClass } from '@/components/ui/DataTable';
import { DetailPopover } from '@/components/ui/DetailPopover';
import { StorageLocationCell } from '@/components/ui/StorageLocationCell';
import { FullStoragePath, StoragePath } from '@/components/ui/StoragePath';
import {
  ContractAddress,
  ContractName,
  ContractNote,
  hasContractNote,
} from '@/components/transaction/ContractCell';
import { SlotDetail } from '@/components/transaction/SlotDetail';
import { Unchanged } from '@/components/transaction/Unchanged';
import { deriveStorageIdentity, storageIdentityMetadata } from '@/lib/storage-identity';
import { formatStorageLocation } from '@/lib/storage-location';
import { deriveStorageValue, hiddenDifference } from '@/lib/storage-value';
import type { FieldChange, WriteGroup, WriteRow } from '@/lib/transaction-view';
import type { ContractHistoryResponse } from '@/lib/types';
import { cn } from '@/lib/utils';

/*
 * One table for both views. From `sm` up it is a plain table; below that each
 * row becomes a two-line grid: number, variable and write, then the values.
 */
const lineClass = 'grid grid-cols-[1.75rem_fit-content(45%)_0.875rem_minmax(0,1fr)_auto] gap-x-2 py-1 sm:table-row sm:py-0';
const cellClass = 'block min-w-0 sm:table-cell sm:px-[7px] sm:py-[5px] sm:align-baseline';
/*
 * Columns that only wide screens show. They keep a zero-width cell in between,
 * because a detail panel that spans a removed column would bring it back.
 */
const wideCellClass = 'sm:max-lg:px-0';
const headClass = cn(dataTableHeadCellClass, 'px-[7px]');
const firstLineClass = 'sm:[&>td]:border-t sm:[&>td]:border-gray-200 sm:[&>td]:pt-2.5';
const lastLineClass = 'sm:[&>td]:pb-2.5';
const COLUMN_COUNT = 8;
/** More than a tall screen shows, and quick to draw. */
const FIRST_ROWS = 60;

/** Leave links, buttons, and text selection to themselves. */
function isRowClick(event: MouseEvent): boolean {
  if ((event.target as HTMLElement).closest('a, button')) return false;
  return !window.getSelection()?.toString();
}

function VariableCell({ row, field, chain }: {
  row: WriteRow;
  field: FieldChange;
  chain: string;
}) {
  const { slot } = row;
  const identity = deriveStorageIdentity(slot, field.member, {
    packed: Boolean(slot.packed_fields?.length) && !field.member,
  });
  const metadata = storageIdentityMetadata(identity);
  const location = formatStorageLocation({ slot: slot.slot });
  const color = field.unchanged ? 'text-gray-500' : 'font-medium text-gray-900';

  return (
    <DetailPopover
      hoverOnly
      delay={300}
      maxWidth="max-w-md"
      className="block w-fit max-w-full"
      dialogLabel={`Variable details: ${identity.path ?? slot.slot}`}
      content={(
        <div className="space-y-0.5">
          {identity.path
            ? <FullStoragePath path={identity.path} chainId={chain} />
            : <span className="block break-all font-mono text-gray-900">{slot.slot}</span>}
          {metadata && <div className="font-mono text-2xs text-gray-400">{metadata}</div>}
        </div>
      )}
    >
      <span className="flex min-w-0 max-w-full items-baseline gap-1.5">
        {identity.path ? (
          <StoragePath path={identity.path} className={color} />
        ) : (
          <span className={cn('truncate font-mono text-xs', color)}>
            <span className="text-gray-400">slot</span> {location.startSlot}
          </span>
        )}
        {identity.qualifier && (
          <span className="shrink-0 font-mono text-2xs text-gray-400">{identity.qualifier}</span>
        )}
      </span>
    </DetailPopover>
  );
}

function ValueCells({ row, field, chain, showHex, reverted }: {
  row: WriteRow;
  field: FieldChange;
  chain: string;
  showHex: boolean;
  reverted: string | null;
}) {
  const shared = { chainId: chain, mode: showHex ? 'hex' : 'decoded', hoverOnly: true } as const;
  // A packed member's own value is not the encoded word it lives in.
  const encoded = (side: 'before' | 'after') => (field.member ? null : row.word[side]);
  const present = (side: 'before' | 'after') => deriveStorageValue({
    decoded: field[side],
    encoded: encoded(side),
    mode: shared.mode,
  });
  const isStill = field.unchanged || Boolean(field.otherBytes);
  const before = present('before');
  const after = present('after');
  const difference = hiddenDifference(before, after);
  return (
    <>
      <td role="cell" className={cn(cellClass, 'col-start-2 row-start-2')} data-testid="value-before">
        {!field.isWholeWord && (
          <CompactValue
            {...shared}
            decoded={field.before}
            encoded={encoded('before')}
            copyLabel={isStill ? 'Copy value' : 'Copy previous value'}
            className="text-gray-500"
          />
        )}
      </td>
      <td role="cell" className={cn(cellClass, 'col-start-3 row-start-2 text-gray-400 sm:px-0')}>
        {/* A phone has no empty column to explain: a dimmed name without an arrow says it. */}
        {field.unchanged && <span className="max-sm:sr-only"><Unchanged /></span>}
        {!isStill && <span aria-hidden="true" data-testid="value-arrow">→</span>}
      </td>
      <td role="cell" className={cn(cellClass, 'row-start-2', field.isWholeWord ? 'col-span-4 col-start-2' : 'col-span-2 col-start-4')} data-testid="value-after">
        <span className="flex min-w-0 items-baseline gap-2">
          {field.otherBytes && <span className="whitespace-nowrap text-gray-400">other bytes changed</span>}
          {!isStill && (
            <CompactValue
              {...shared}
              decoded={field.after}
              encoded={encoded('after')}
              copyLabel="Copy new value"
              className={reverted === 'reverted' ? 'text-gray-500' : undefined}
            />
          )}
          {difference && (
            <span
              data-testid="hidden-difference"
              className={cn(
                'shrink-0 whitespace-nowrap text-xs text-gray-400',
                before.digits && after.digits
                  && ([before, after].some(({ digitsFrom }) => digitsFrom === 'xl') ? 'xl:hidden' : 'lg:hidden'),
              )}
            >
              {difference}
            </span>
          )}
          {reverted && (
            <span className="shrink-0 whitespace-nowrap text-xs text-amber-700 dark:text-amber-400">
              {reverted}
            </span>
          )}
        </span>
      </td>
    </>
  );
}

function WriteRowLines({
  row,
  contract,
  chain,
  showHex,
  isOrdered,
  contractCell,
  isFirst,
  isLast,
}: {
  row: WriteRow;
  contract: ContractHistoryResponse;
  chain: string;
  showHex: boolean;
  isOrdered: boolean;
  contractCell: (line: number) => ReactNode;
  isFirst: boolean;
  isLast: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const { slot, writes } = row;
  const fields: FieldChange[] = showHex ? [{
    member: null,
    before: null,
    after: null,
    unchanged: row.unchanged,
  }] : row.fields;
  const location = formatStorageLocation({ slot: slot.slot });
  const writeCount = Math.max(writes.length, slot.changes.length);
  const writeLabel = writeCount < 2 ? null
    : row.write ? `${row.write.index + 1}/${writeCount}` : `×${writeCount}`;
  const writeTitle = row.write
    ? `Write ${row.write.index + 1} of ${writeCount} to this slot`
    : `${writeCount} writes to this slot`;
  const toggle = () => setExpanded((open) => !open);

  return (
    <>
      {fields.map((field, line) => (
        <tr
          key={field.member?.name ?? line}
          role="row"
          data-testid={line === 0 ? 'write-row' : 'write-row-field'}
          onClick={(event) => { if (isRowClick(event)) toggle(); }}
          className={cn(
            lineClass,
            'group cursor-pointer hover:bg-gray-50',
            isFirst && line === 0 && firstLineClass,
            isLast && !expanded && line === fields.length - 1 && lastLineClass,
          )}
        >
          <td role="cell" className={cn(cellClass, 'col-start-1 row-start-1 text-right font-mono text-2xs sm:text-xs')}>
            {line === 0 && (
              <button
                type="button"
                aria-expanded={expanded}
                aria-label={`${expanded ? 'Hide' : 'Show'} details for ${row.number ? `write ${row.number}` : `slot ${location.startSlot}`}`}
                onClick={toggle}
                className="touch-hitbox text-gray-400 group-hover:text-gray-900"
              >
                <ChevronRight
                  aria-hidden="true"
                  size={12}
                  strokeWidth={2}
                  className={cn(
                    'mr-0.5 hidden align-[-2px] transition-transform sm:inline',
                    expanded ? 'rotate-90' : 'opacity-0 group-focus-within:opacity-100 group-hover:opacity-100',
                  )}
                />
                {row.number ?? <span aria-hidden="true">–</span>}
              </button>
            )}
          </td>
          <td role="cell" className={cn(cellClass, 'hidden')}>{contractCell(line)}</td>
          <td role="cell" className={cn(cellClass, 'col-span-3 col-start-2 row-start-1')} data-testid="write-variable">
            <VariableCell row={row} field={field} chain={chain} />
          </td>
          <ValueCells
            row={row}
            field={field}
            chain={chain}
            showHex={showHex}
            reverted={line === 0 ? row.reverted : null}
          />
          <td
            role="cell"
            data-testid="write-count"
            className={cn(cellClass, wideCellClass, 'col-start-5 row-start-1 whitespace-nowrap font-mono text-2xs text-gray-400')}
          >
            {line === 0 && writeLabel && <span title={writeTitle} className="sm:max-lg:hidden">{writeLabel}</span>}
          </td>
          <td role="cell" className={cn(cellClass, wideCellClass, 'hidden')} data-testid="write-slot">
            {line === 0 && (
              <div className="sm:max-lg:hidden">
                <StorageLocationCell location={location} hoverOnly className="text-2xs text-gray-400" />
              </div>
            )}
          </td>
        </tr>
      ))}
      {expanded && (
        <tr role="row" className={cn('block sm:table-row', isLast && lastLineClass)}>
          <td role="cell" className={cn(cellClass, 'hidden')} />
          <td role="cell" className={cn(cellClass, 'hidden')} />
          <td role="cell" colSpan={COLUMN_COUNT - 2} className={cellClass}>
            <SlotDetail row={row} contract={contract} chain={chain} isOrdered={isOrdered} />
          </td>
        </tr>
      )}
    </>
  );
}

const Group = memo(function Group({
  group,
  chain,
  showHex,
  isOrdered,
  sharedNames,
}: {
  group: WriteGroup;
  chain: string;
  showHex: boolean;
  isOrdered: boolean;
  sharedNames: ReadonlySet<string>;
}) {
  const { contract, rows } = group;
  const hasNote = group.isFirst && hasContractNote(contract);
  const lineCount = rows.reduce((count, row) => count + (showHex ? 1 : row.fields.length), 0);
  const suffix = lineCount === 1 && !hasNote && sharedNames.has(contract.name ?? '');
  const name = <ContractName contract={contract} chain={chain} suffix={suffix} />;
  const address = <ContractAddress contract={contract} chain={chain} />;

  return (
    <tbody
      role="rowgroup"
      id={group.isFirst ? `owner-${contract.storage_address.slice(2)}` : undefined}
      data-testid="write-group"
      className="block scroll-mt-10 sm:table-row-group"
    >
      <tr role="row" className="mt-1.5 flex items-baseline gap-2 border-t border-gray-200 pb-1 pt-2.5 sm:hidden">
        <td role="cell" className="min-w-0">
          <ContractName contract={contract} chain={chain} />
        </td>
        <td role="cell" className="shrink-0">{address}</td>
      </tr>
      {hasNote && (
        <tr role="row" className={cn('block pb-1 sm:table-row', firstLineClass)}>
          <td role="cell" className={cn(cellClass, 'hidden')} />
          <td role="cell" className={cn(cellClass, 'hidden')}>{name}</td>
          <td role="cell" colSpan={COLUMN_COUNT - 2} className={cellClass}>
            <ContractNote contract={contract} chain={chain} />
          </td>
        </tr>
      )}
      {rows.map((row, index) => {
        const linesBefore = (hasNote ? 1 : 0)
          + rows.slice(0, Math.min(index, 2)).reduce((count, previous) => (
            count + (showHex ? 1 : previous.fields.length)
          ), 0);
        return (
          <WriteRowLines
            key={row.id}
            row={row}
            contract={contract}
            chain={chain}
            showHex={showHex}
            isOrdered={isOrdered}
            contractCell={(line) => {
              const position = linesBefore + line;
              if (position === 0) return name;
              return position === 1 ? address : null;
            }}
            isFirst={index === 0 && !hasNote}
            isLast={index === rows.length - 1}
          />
        );
      })}
    </tbody>
  );
});

/** The groups that hold the first `count` rows, the last of them cut short. */
function firstRows(groups: WriteGroup[], count: number): WriteGroup[] {
  const first: WriteGroup[] = [];
  let left = count;
  for (const group of groups) {
    if (left <= 0) break;
    first.push(group.rows.length > left ? { ...group, rows: group.rows.slice(0, left) } : group);
    left -= group.rows.length;
  }
  return first;
}

export function WriteTable({
  groups,
  chain,
  showHex,
  isOrdered,
  view,
  sharedNames,
  inParts,
}: {
  groups: WriteGroup[];
  chain: string;
  showHex: boolean;
  isOrdered: boolean;
  view: 'order' | 'contract';
  sharedNames: ReadonlySet<string>;
  /** Show the first rows at once and draw the rest without blocking the page. */
  inParts: boolean;
}) {
  const [isWhole, setIsWhole] = useState(!inParts);
  useEffect(() => startTransition(() => setIsWhole(true)), []);
  const drawn = useMemo(
    () => (isWhole ? groups : firstRows(groups, FIRST_ROWS)),
    [groups, isWhole],
  );

  return (
    <DataTable minWidth="0" className="block text-sm sm:table">
      <thead role="rowgroup" className="hidden sm:table-header-group">
        <tr role="row">
          <th role="columnheader" className={cn(headClass, 'w-12 text-right')}>#</th>
          <th role="columnheader" className={cn(headClass, 'w-[150px] lg:w-[200px] xl:w-[168px]')}>Contract</th>
          <th role="columnheader" className={headClass}>Variable</th>
          <th role="columnheader" className={cn(headClass, 'w-[132px] lg:w-[206px] xl:w-[272px]')}>Before</th>
          <th role="columnheader" className={cn(headClass, 'w-5 px-0')}><span className="sr-only">Change</span></th>
          <th role="columnheader" className={cn(headClass, 'w-[150px] lg:w-[214px] xl:w-[272px]')}>After</th>
          <th role="columnheader" className={cn(headClass, wideCellClass, 'w-0 lg:w-[72px] xl:w-[60px]')}>
            <span className="max-lg:hidden">{view === 'order' ? 'Write' : 'Writes'}</span>
          </th>
          <th role="columnheader" className={cn(headClass, wideCellClass, 'w-0 lg:w-[96px]')}>
            <span className="max-lg:hidden">Slot</span>
          </th>
        </tr>
      </thead>
      {drawn.map((group) => (
        <Group
          key={group.id}
          group={group}
          chain={chain}
          showHex={showHex}
          isOrdered={isOrdered}
          sharedNames={sharedNames}
        />
      ))}
    </DataTable>
  );
}
