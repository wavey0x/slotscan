'use client';

import { memo, ReactNode, useMemo, useState, useSyncExternalStore } from 'react';
import { ChevronRight, X } from 'lucide-react';
import { StorageLookupForm, StorageLookupTarget } from '@/components/layout/StorageLookupForm';
import { ByteWord, byteRangeLabel, WordField } from '@/components/ui/ByteWord';
import { CompactValue } from '@/components/ui/CompactValue';
import { CopyButton } from '@/components/ui/CopyButton';
import { DataTable, dataTableHeadCellClass } from '@/components/ui/DataTable';
import { DetailPopover } from '@/components/ui/DetailPopover';
import { Notice } from '@/components/ui/Notice';
import { StorageLocationCell } from '@/components/ui/StorageLocationCell';
import { storageAccessors } from '@/lib/storage-access';
import { formatStorageLocation } from '@/lib/storage-location';
import { shortKey } from '@/lib/storage-path';
import { deriveStorageValue } from '@/lib/storage-value';
import type {
  StorageProvenance,
  StorageQueryLookup,
  StorageViewResponse,
  StorageViewType,
  StorageViewValueItem,
  StorageViewVariable,
} from '@/lib/types';
import { cn, isAddress, shouldShowCopyAction, truncateAddress } from '@/lib/utils';

type Types = Record<string, StorageViewType>;

interface SlotVariables {
  slot: string;
  variables: StorageViewVariable[];
}

const cellClass = 'px-1 py-[5px] align-baseline sm:px-2';
/** Slot details, slot, variable and value always show; copy and type need room. */
function visibleColumns(): number {
  return 4 + ['(min-width: 640px)', '(min-width: 768px)'].filter((query) => matchMedia(query).matches).length;
}

function onResize(listener: () => void) {
  window.addEventListener('resize', listener);
  return () => window.removeEventListener('resize', listener);
}

/** Neighbors packed into one word read as one slot. */
function groupBySlot(variables: StorageViewVariable[]): SlotVariables[] {
  const groups: SlotVariables[] = [];
  for (const variable of variables) {
    const group = groups.at(-1);
    if (group && BigInt(group.slot) === BigInt(variable.slot)) group.variables.push(variable);
    else groups.push({ slot: variable.slot, variables: [variable] });
  }
  return groups;
}

function memberType(rootType: StorageViewType, relativePath: string, types: Types) {
  let currentType: StorageViewType | undefined = rootType;
  let label = 'unknown';
  let byteSize: string | null = null;

  for (const segment of relativePath.split('.')) {
    const member: StorageViewType['members'][number] | undefined = currentType?.members.find(
      (candidate) => candidate.name === segment,
    );
    if (!member) return { label, byteSize };
    label = member.label;
    byteSize = member.byte_size;
    currentType = types[member.type_id];
  }

  return {
    label: currentType?.label ?? label,
    byteSize: currentType?.num_bytes ?? byteSize,
  };
}

function isQuietValue(value: unknown): boolean {
  return value === false || value === '' || /^(0|0x0+)$/.test(String(value));
}

/** Shared cells after the disclosure column, so every kind of row lines up. */
function LayoutCells({
  slot,
  byteOffset,
  byteSize,
  provenance,
  showSlot = true,
  name,
  type,
  children,
  copy,
}: {
  slot: string;
  byteOffset: number;
  byteSize: string | number | null;
  provenance?: StorageProvenance | null;
  showSlot?: boolean;
  name: ReactNode;
  type: string;
  children: ReactNode;
  copy?: { value: string; label: string } | null;
}) {
  const location = formatStorageLocation({ slot, byteOffset, byteSize });
  const range = location.byteRange
    ? byteRangeLabel({ offset: location.byteRange.start, size: location.byteRange.end - location.byteRange.start + 1 })
    : null;

  return (
    <>
      <td className={cellClass} data-testid="layout-slot">
        <span className="flex items-baseline gap-2">
          <span className={cn('min-w-0 sm:min-w-[1.75rem]', !showSlot && 'hidden sm:inline')}>
            {showSlot && <StorageLocationCell location={location} provenance={provenance} />}
          </span>
          {range && (
            <span className="hidden shrink-0 font-mono text-2xs text-gray-400 sm:inline">
              {showSlot ? range : (
                <StorageLocationCell
                  location={location}
                  provenance={provenance}
                  display={range}
                  className="text-2xs text-gray-400"
                />
              )}
            </span>
          )}
        </span>
      </td>
      <td className={cn(cellClass, 'font-mono text-xs')} data-testid="layout-variable">{name}</td>
      <td className={cn(cellClass, 'hidden md:table-cell')} data-testid="layout-type">
        <DetailPopover
          className="block w-fit max-w-full"
          dialogLabel={`Full type: ${type}`}
          content={<span className="block font-mono [overflow-wrap:anywhere]">{type}</span>}
        >
          <span className="block truncate font-mono text-xs text-gray-500">{type}</span>
        </DetailPopover>
      </td>
      <td className={cellClass} data-testid="layout-value">
        <div className="flex min-w-0 justify-end sm:justify-start">{children}</div>
      </td>
      <td className={cn(cellClass, 'hidden pr-0 text-right sm:table-cell')}>
        {copy && shouldShowCopyAction(copy.value) && (
          <CopyButton value={copy.value} label={copy.label} className="-my-1" />
        )}
      </td>
    </>
  );
}

function VariableName({ variable }: { variable: Pick<StorageViewVariable, 'name' | 'type_label'> }) {
  return (
    <DetailPopover
      className="block w-fit max-w-full"
      dialogLabel={`Variable details: ${variable.name}`}
      content={(
        <div className="font-mono [overflow-wrap:anywhere]">
          <div className="text-gray-900">{variable.name}</div>
          <div className="text-2xs text-gray-500">{variable.type_label}</div>
        </div>
      )}
    >
      <span className="block truncate font-medium text-gray-900">{variable.name}</span>
    </DetailPopover>
  );
}

function StoredValue({ value, showHex, chainId }: {
  value: StorageViewValueItem | undefined;
  showHex: boolean;
  chainId: string;
}) {
  if (value?.status === 'ok' && value.value_encoded) {
    return (
      <CompactValue
        decoded={value.value_decoded}
        encoded={value.value_encoded}
        mode={showHex ? 'hex' : 'decoded'}
        chainId={chainId}
        copyLabel={`Copy ${value.path}`}
        fullAddress
        className={!showHex && isQuietValue(value.value_decoded) ? 'text-gray-500' : undefined}
      />
    );
  }
  return (
    <span data-testid="compact-value" className="text-xs text-gray-400">
      {value?.status === 'deferred_budget' ? 'deferred by read limit' : '—'}
    </span>
  );
}

function storedCopy(value: StorageViewValueItem | undefined, showHex: boolean) {
  if (value?.status !== 'ok' || !value.value_encoded) return null;
  return {
    value: deriveStorageValue({
      decoded: value.value_decoded,
      encoded: value.value_encoded,
      mode: showHex ? 'hex' : 'decoded',
    }).full,
    label: `Copy ${value.path} value`,
  };
}

/** Rows for one mapping or array element, aligned with its declaration. */
function LookupRows({ lookup, showHex, target, onDismiss }: {
  lookup: StorageQueryLookup;
  showHex: boolean;
  target: StorageLookupTarget;
  onDismiss: () => void;
}) {
  const { chainId } = target;
  const isOlderBlock = lookup.block_ref.hash !== target.blockRef.hash;
  const keys = lookup.inputs.map((input, index) => (
    <span key={index} className="inline-flex min-w-0 items-center">
      [<span className="truncate">{isAddress(input) ? truncateAddress(input) : shortKey(input)}</span>
      {shouldShowCopyAction(input) && (
        <CopyButton value={input} label={`Copy key ${index + 1}`} className="-my-1" />
      )}]
    </span>
  ));
  const access = (
    <span className="flex min-w-0 flex-wrap items-baseline gap-x-2 text-gray-500 sm:pl-3.5">
      <span className="flex min-w-0 flex-wrap">{keys}</span>
      {isOlderBlock && (
        <span className="whitespace-nowrap font-sans text-2xs text-gray-400">
          at block {BigInt(lookup.block_ref.number).toLocaleString('en-US')}
        </span>
      )}
    </span>
  );
  const dismiss = (
    <button
      type="button"
      onClick={onDismiss}
      aria-label="Dismiss result"
      title="Dismiss result"
      className="touch-hitbox inline-flex h-4 w-4 items-center justify-center align-text-bottom text-gray-400 hover:text-gray-900"
    >
      <X aria-hidden="true" size={12} strokeWidth={2} />
    </button>
  );
  const isRecord = lookup.items.length !== 1 || Boolean(lookup.items[0].relative_path);

  return (
    <tbody data-testid="lookup-result">
      {isRecord && (
        <tr>
          <td className={cn(cellClass, 'px-0 sm:px-0')}>{dismiss}</td>
          <LayoutCells
            slot={lookup.location.slot}
            byteOffset={lookup.location.byte_offset}
            byteSize={lookup.location.byte_size}
            provenance={lookup.storage}
            name={access}
            type={lookup.type_label}
          >
            <span className="text-xs text-gray-400">
              {lookup.items.length} {lookup.items.length === 1 ? 'field' : 'fields'}
            </span>
          </LayoutCells>
        </tr>
      )}
      {lookup.items.map((item, index) => {
        const previousSlot = index > 0
          ? lookup.items[index - 1].location.slot
          : isRecord ? lookup.location.slot : null;
        const mode = showHex ? 'hex' as const : 'decoded' as const;
        return (
          <tr key={item.path} className="last:[&>td]:pb-2.5">
            <td className={cn(cellClass, 'px-0 sm:px-0')}>{!isRecord && dismiss}</td>
            <LayoutCells
              slot={item.location.slot}
              byteOffset={item.location.byte_offset}
              byteSize={item.location.byte_size}
              provenance={item.storage}
              showSlot={item.location.slot !== previousSlot}
              name={isRecord ? (
                <span className="block truncate pl-2 text-gray-500 sm:pl-7" title={item.relative_path}>
                  .{item.relative_path}
                </span>
              ) : access}
              type={item.type_label}
              copy={{
                value: deriveStorageValue({ decoded: item.value_decoded, encoded: item.value_encoded, mode }).full,
                label: `Copy ${item.path} value`,
              }}
            >
              <CompactValue
                decoded={item.value_decoded}
                encoded={item.value_encoded}
                mode={mode}
                chainId={chainId}
                copyLabel={`Copy ${item.path}`}
                fullAddress
                className={!showHex && isQuietValue(item.value_decoded) ? 'text-gray-500' : undefined}
              />
            </LayoutCells>
          </tr>
        );
      })}
    </tbody>
  );
}

function WordRow({ word, fields }: { word: string; fields: WordField[] }) {
  // Spanning a hidden column would bring it back as empty space.
  const columns = useSyncExternalStore(onResize, visibleColumns, () => 6);
  return (
    <tr data-testid="word-detail">
      <td colSpan={columns} className="pb-2.5 pt-1">
        <div className="flex items-start gap-1 rounded-lg bg-gray-50 px-3 py-3 text-xs sm:pl-8">
          <div className="min-w-0 max-w-[40rem] flex-1">
            <ByteWord word={word} fields={fields} label="Stored word" />
            <div className="mt-1.5 flex flex-wrap gap-x-4 font-mono text-gray-500">
              {[...fields].reverse().map((field) => (
                <span key={field.name}>
                  {field.name} <span className="text-gray-400">{byteRangeLabel(field)}</span>
                </span>
              ))}
            </div>
          </div>
          <CopyButton value={word} label="Copy word" className="mt-0.5" />
        </div>
      </td>
    </tr>
  );
}

const SlotRows = memo(function SlotRows({
  group,
  types,
  values,
  showHex,
  target,
}: {
  group: SlotVariables;
  types: Types;
  values: Map<string, StorageViewValueItem[]>;
  showHex: boolean;
  target: StorageLookupTarget;
}) {
  const [expanded, setExpanded] = useState(false);
  const [lookup, setLookup] = useState<StorageQueryLookup | null>(null);
  const { chainId } = target;
  const valuesOf = (variable: StorageViewVariable) => values.get(variable.declaration_id) ?? [];
  const [first] = group.variables;
  const firstType = types[first.type_id];
  const members = firstType?.kind === 'struct'
    ? valuesOf(first).filter((value) => value.path !== first.name)
    : [];
  const accessors = valuesOf(first)[0]?.status === 'on_demand'
    ? storageAccessors(firstType, types)
    : [];
  const word = members.length === 0
    ? group.variables.flatMap(valuesOf).find((value) => value.status === 'ok')?.value_encoded ?? null
    : null;
  const canExpand = members.length > 0 || word !== null;
  const names = group.variables.map((variable) => variable.name).join(', ');

  return (
    <>
      <tbody
        data-testid="layout-group"
        className="[&>tr:first-child>td]:border-t [&>tr:first-child>td]:border-gray-200 [&>tr:first-child>td]:pt-2.5 [&>tr:last-child>td]:pb-2.5"
      >
        {group.variables.map((variable, index) => {
          const [value] = valuesOf(variable);
          const isStruct = index === 0 && members.length > 0;
          return (
            <tr key={variable.declaration_id} data-testid="layout-row">
              <td className={cn(cellClass, 'px-0 sm:px-0')}>
                {index === 0 && canExpand && (
                  <button
                    type="button"
                    onClick={() => setExpanded((open) => !open)}
                    aria-expanded={expanded}
                    aria-label={`${expanded ? 'Collapse' : 'Expand'} ${names}`}
                    className="touch-hitbox inline-flex h-4 w-4 items-center justify-center align-text-bottom text-gray-400 hover:text-gray-900"
                  >
                    <ChevronRight
                      aria-hidden="true"
                      size={13}
                      strokeWidth={2}
                      className={cn('transition-transform', expanded && 'rotate-90')}
                    />
                  </button>
                )}
              </td>
              <LayoutCells
                slot={variable.slot}
                byteOffset={variable.byte_offset}
                byteSize={variable.byte_size}
                provenance={valuesOf(variable).find((item) => item.path === variable.name)?.storage}
                showSlot={index === 0}
                name={<VariableName variable={variable} />}
                type={variable.type_label}
                copy={isStruct ? null : storedCopy(value, showHex)}
              >
                {isStruct ? (
                  <span className="text-xs text-gray-400">
                    {members.length} {members.length === 1 ? 'field' : 'fields'}
                  </span>
                ) : accessors.length > 0 ? (
                  <StorageLookupForm
                    declarationId={variable.declaration_id}
                    variableName={variable.name}
                    accessors={accessors}
                    target={target}
                    onResult={setLookup}
                  />
                ) : <StoredValue value={value} showHex={showHex} chainId={chainId} />}
              </LayoutCells>
            </tr>
          );
        })}
        {expanded && members.map((value, index) => {
          const relativePath = value.path.startsWith(`${first.name}.`)
            ? value.path.slice(first.name.length + 1)
            : value.path;
          const member = memberType(firstType!, relativePath, types);
          return (
            <tr key={value.path} data-testid="layout-member">
              <td />
              <LayoutCells
                slot={value.slot}
                byteOffset={value.byte_offset}
                byteSize={member.byteSize}
                provenance={value.storage}
                showSlot={value.slot !== (index === 0 ? first.slot : members[index - 1].slot)}
                name={(
                  <span className="block truncate pl-2 text-gray-700 sm:pl-3.5" title={value.path}>
                    .{relativePath}
                  </span>
                )}
                type={member.label}
                copy={storedCopy(value, showHex)}
              >
                <StoredValue value={value} showHex={showHex} chainId={chainId} />
              </LayoutCells>
            </tr>
          );
        })}
        {expanded && word && (
          <WordRow
            word={word}
            fields={group.variables.map((variable) => ({
              name: variable.name,
              offset: variable.byte_offset,
              size: Math.min(Number(variable.byte_size), 32),
            }))}
          />
        )}
      </tbody>
      {lookup && (
        <LookupRows lookup={lookup} showHex={showHex} target={target} onDismiss={() => setLookup(null)} />
      )}
    </>
  );
});

export function LayoutTable({
  target,
  layout,
  values,
  showHex,
  filter,
}: {
  target: StorageLookupTarget;
  layout: StorageViewResponse['layout'];
  values: StorageViewValueItem[];
  showHex: boolean;
  filter: string;
}) {
  const valuesByDeclaration = useMemo(() => {
    const grouped = new Map<string, StorageViewValueItem[]>();
    for (const value of values) {
      const existing = grouped.get(value.declaration_id);
      if (existing) existing.push(value);
      else grouped.set(value.declaration_id, [value]);
    }
    return grouped;
  }, [values]);
  const allGroups = useMemo(() => groupBySlot(layout.variables), [layout.variables]);
  const query = filter.trim().toLowerCase();
  // A packed neighbor stays with its match, since both live in one word.
  const groups = query
    ? allGroups.filter((group) => group.variables.some((variable) => (
        `${variable.name} ${variable.type_label} ${variable.slot} ${formatStorageLocation({ slot: variable.slot }).slot}`
          .toLowerCase().includes(query)
      )))
    : allGroups;
  const hasLongSlots = layout.variables.some(
    (variable) => formatStorageLocation({ slot: variable.slot }).startSlot.length > 4,
  );

  if (groups.length === 0) {
    return (
      <Notice className="mt-4 text-center">
        {query ? 'No variables match the filter' : 'No storage variables found'}
      </Notice>
    );
  }

  return (
    <DataTable minWidth="0">
      <thead>
        <tr>
          <th className={cn(dataTableHeadCellClass, 'w-5 px-0 sm:w-6')}><span className="sr-only">Details</span></th>
          <th className={cn(dataTableHeadCellClass, 'px-1 sm:px-2', hasLongSlots ? 'w-[92px] sm:w-[152px]' : 'w-9 sm:w-[108px]')}>Slot</th>
          <th className={cn(dataTableHeadCellClass, 'px-1 sm:w-[34%] sm:px-2 md:w-[21%]')}>Variable</th>
          <th className={cn(dataTableHeadCellClass, 'hidden md:table-cell md:w-[24%] lg:w-[28%]')}>Type</th>
          <th className={cn(dataTableHeadCellClass, 'w-[48%] px-1 text-right sm:w-auto sm:px-2 sm:text-left')}>Value</th>
          <th className={cn(dataTableHeadCellClass, 'hidden w-7 px-0 sm:table-cell')}><span className="sr-only">Copy</span></th>
        </tr>
      </thead>
      {groups.map((group) => (
        <SlotRows
          key={group.variables[0].declaration_id}
          group={group}
          types={layout.types}
          values={valuesByDeclaration}
          showHex={showHex}
          target={target}
        />
      ))}
    </DataTable>
  );
}
