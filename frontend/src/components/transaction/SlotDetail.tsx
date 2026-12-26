import { ReactNode } from 'react';
import { ByteWord, byteRangeLabel } from '@/components/ui/ByteWord';
import { CompactValue } from '@/components/ui/CompactValue';
import { CopyButton } from '@/components/ui/CopyButton';
import { FullStoragePath } from '@/components/ui/StoragePath';
import { FullAddress, writtenBy } from '@/components/transaction/ContractCell';
import { Unchanged } from '@/components/transaction/Unchanged';
import { useRoom } from '@/lib/hooks/useRoom';
import { deriveStorageIdentity, storageIdentityMetadata } from '@/lib/storage-identity';
import { deriveStorageValue, integerValue } from '@/lib/storage-value';
import type { StorageValuePresentation } from '@/lib/storage-value';
import { FieldChange, StorageWrite, WriteRow, writeFields } from '@/lib/transaction-view';
import type { ContractHistoryResponse } from '@/lib/types';
import { cn, truncateAddress, truncateHash } from '@/lib/utils';

function Entry({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-gray-400">{label}</dt>
      <dd className="mb-2 min-w-0 md:mb-0">{children}</dd>
    </>
  );
}

/** How far an integer moved, as an integer. */
function differenceOf(field: FieldChange, { event }: StorageWrite): string | null {
  const before = integerValue(field.before, field.member ? null : event.before.value_encoded);
  const after = integerValue(field.after, field.member ? null : event.after.value_encoded);
  return before === null || after === null || before === after ? null : (after - before).toString();
}

/* Widths in em. Everything on a write's line but "reverted" is monospace. */
const CHARACTER_WIDTH = 0.6;
const DIGIT_GROUP_GAP = 0.28;
const ITEM_GAP = 0.5;
const NAME_GAP = 0.75;
const REVERTED_WIDTH = 4.5;

/** Which of a line's numbers have room for every digit; the value goes first. */
function digitsThatFit(room: number, value: StorageValuePresentation, difference: StorageValuePresentation | null, rest: number) {
  const width = (groups: string[]) => (
    groups.join('').length * CHARACTER_WIDTH + (groups.length - 1) * DIGIT_GROUP_GAP
  );
  const line = (full: boolean, fullDifference: boolean) => rest
    + width(full && value.digits ? value.digits : [value.display])
    + (difference ? ITEM_GAP + CHARACTER_WIDTH + width(
      fullDifference && difference.digits ? difference.digits : [difference.display],
    ) : 0);
  const fits = line(true, false) <= room;
  return { value: fits, difference: fits && line(true, true) <= room };
}

function WriteField({ field, write, chain, room, reverted }: {
  field: FieldChange;
  write: StorageWrite;
  chain: string;
  room: number;
  reverted: boolean;
}) {
  const encoded = field.member ? null : write.event.after.value_encoded;
  const difference = differenceOf(field, write);
  const fits = digitsThatFit(
    room,
    deriveStorageValue({ decoded: field.after, encoded }),
    difference === null ? null : deriveStorageValue({ decoded: difference }),
    (field.member ? field.member.name.length * CHARACTER_WIDTH + NAME_GAP : 0)
      + (reverted ? REVERTED_WIDTH + ITEM_GAP : 0),
  );

  return (
    <span className="flex min-w-0 flex-wrap items-baseline gap-x-[0.5em]">
      {field.member && <span className="mr-[0.25em] text-gray-500">{field.member.name}</span>}
      {!field.isWholeWord && (
        <CompactValue decoded={field.after} encoded={encoded} chainId={chain} digitsFit={fits.value} />
      )}
      {field.unchanged && <Unchanged />}
      {field.otherBytes && <span className="font-sans text-gray-400">other bytes changed</span>}
      {reverted && <span className="font-sans text-amber-700 dark:text-amber-400">reverted</span>}
      {difference !== null && (
        <span className="ml-auto flex text-gray-400" data-testid="value-difference">
          {!difference.startsWith('-') && '+'}
          <CompactValue
            decoded={difference}
            chainId={chain}
            copyLabel="Copy difference"
            className="text-gray-400"
            digitsFit={fits.difference}
          />
        </span>
      )}
    </span>
  );
}

function WriteList({ writes, current, chain, showNumbers }: {
  writes: StorageWrite[];
  current: StorageWrite | null;
  chain: string;
  showNumbers: boolean;
}) {
  const [lineRef, room] = useRoom<HTMLSpanElement>();
  return (
    <ol className="max-w-[40rem] space-y-1">
      {writes.map((write, position) => {
        const { event, slot, number, index } = write;
        const isCurrent = write === current;
        return (
          <li
            key={number}
            className="grid grid-cols-[minmax(1.5rem,auto)_minmax(0,1fr)] gap-x-2 font-mono text-xs sm:gap-x-3"
            data-testid="slot-write"
            aria-current={isCurrent || undefined}
          >
            <span
              className={cn('text-right', isCurrent ? 'text-gray-900' : 'text-gray-400')}
              title={event.step === null ? undefined : `Trace step ${event.step}`}
            >
              {showNumbers ? number : index + 1}
            </span>
            <span ref={position === 0 ? lineRef : undefined} className="block min-w-0 space-y-0.5">
              {writeFields(slot, event).map((field, line) => (
                <WriteField
                  key={field.member?.name ?? line}
                  field={field}
                  write={write}
                  chain={chain}
                  room={room}
                  reverted={line === 0 && event.frame_outcome === 'reverted'}
                />
              ))}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function Word({ word, previous, label, copyLabel, fields }: {
  word: string | null;
  previous?: string | null;
  label: string;
  copyLabel: string;
  fields?: React.ComponentProps<typeof ByteWord>['fields'];
}) {
  if (word === null) return <span className="text-gray-400">unknown</span>;
  return (
    <span className="flex items-start gap-1">
      <ByteWord word={word} previous={previous} fields={fields} label={label} />
      <CopyButton value={word} label={copyLabel} className="mt-0.5" />
    </span>
  );
}

/** Everything behind one row: each write to the slot, then the raw words. */
export function SlotDetail({
  row,
  contract,
  chain,
  isOrdered,
}: {
  row: WriteRow;
  contract: ContractHistoryResponse;
  chain: string;
  isOrdered: boolean;
}) {
  const { slot, word, writes } = row;
  const packed = slot.packed_fields?.length ? slot.packed_fields : undefined;
  const member = row.fields.length === 1 ? row.fields[0].member : null;
  const identity = deriveStorageIdentity(slot, member, { packed: Boolean(packed) && !member });
  const metadata = [
    storageIdentityMetadata(identity),
    slot.confidence === 'inferred' ? 'inferred' : null,
  ].filter(Boolean).join(' · ');
  const implementations = writtenBy(contract);

  return (
    <dl
      data-testid="slot-detail"
      className="grid grid-cols-1 gap-x-4 rounded-lg bg-gray-50 px-3 py-3.5 text-xs sm:px-4 md:grid-cols-[auto_minmax(0,1fr)] md:gap-y-2.5"
    >
      {(identity.path || metadata) && (
        <Entry label="Variable">
          <span className="flex flex-wrap items-baseline gap-x-3 sm:block">
            {identity.path && <FullStoragePath path={identity.path} chainId={chain} />}
            {metadata && <span className="font-mono text-2xs text-gray-400">{metadata}</span>}
          </span>
        </Entry>
      )}
      {writes.length > 0 && (
        <Entry label={writes.length === 1 ? 'Write' : 'Writes'}>
          <WriteList
            writes={writes}
            current={writes.length > 1 ? row.write : null}
            chain={chain}
            showNumbers={isOrdered}
          />
        </Entry>
      )}
      <Entry label="Before">
        <Word word={word.before} fields={packed} label="Before" copyLabel="Copy previous word" />
      </Entry>
      <Entry label="After">
        <Word
          word={word.after}
          previous={word.before}
          fields={packed}
          label="After"
          copyLabel="Copy new word"
        />
        {packed && (
          <div className="mt-1.5 flex flex-wrap gap-x-4 font-mono text-gray-500">
            {[...packed].reverse().map((field) => (
              <span key={field.name}>
                {field.name} <span className="text-gray-400">{byteRangeLabel(field)}</span>
              </span>
            ))}
          </div>
        )}
      </Entry>
      <Entry label="Slot">
        <span className="flex min-w-0 items-center gap-0.5 font-mono text-gray-700">
          <span className="sm:hidden">{truncateHash(slot.slot, 8)}</span>
          <span className="hidden min-w-0 [overflow-wrap:anywhere] sm:inline">{slot.slot}</span>
          <CopyButton value={slot.slot} label="Copy slot" className="-my-0.5" />
        </span>
      </Entry>
      {implementations.length > 0 && (
        <Entry label="Written by">
          {implementations.map((address) => (
            <FullAddress
              key={address}
              address={address}
              chain={chain}
              copyLabel={`Copy implementation address ${truncateAddress(address)}`}
            />
          ))}
        </Entry>
      )}
    </dl>
  );
}
