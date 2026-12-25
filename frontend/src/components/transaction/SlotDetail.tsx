import { ReactNode } from 'react';
import { ByteWord, byteRangeLabel, changedByteCount } from '@/components/ui/ByteWord';
import { CompactValue, DigitGroups } from '@/components/ui/CompactValue';
import { CopyButton } from '@/components/ui/CopyButton';
import { FullStoragePath } from '@/components/ui/StoragePath';
import { FullAddress, writtenBy } from '@/components/transaction/ContractCell';
import { deriveStorageIdentity, storageIdentityMetadata } from '@/lib/storage-identity';
import { digitGroups, integerValue } from '@/lib/storage-value';
import { FieldChange, StorageWrite, WriteRow, writeFields } from '@/lib/transaction-view';
import type { ContractHistoryResponse } from '@/lib/types';
import { cn, truncateAddress } from '@/lib/utils';

function Entry({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-gray-400">{label}</dt>
      <dd className="mb-2 min-w-0 md:mb-0">{children}</dd>
    </>
  );
}

/** How far an integer moved. */
function Difference({ field, write }: { field: FieldChange; write: StorageWrite }) {
  const { event } = write;
  const before = integerValue(field.before, field.member ? null : event.before.value_encoded);
  const after = integerValue(field.after, field.member ? null : event.after.value_encoded);
  if (before === null || after === null || before === after) return null;
  const difference = after - before;
  const negative = difference < BigInt(0);
  return (
    <span className="whitespace-nowrap text-gray-400" data-testid="value-difference">
      {negative ? '−' : '+'}
      <DigitGroups groups={digitGroups((negative ? -difference : difference).toString(), 5)} />
    </span>
  );
}

function WriteLine({
  write,
  current,
  chain,
  showNumber,
}: {
  write: StorageWrite;
  current: boolean;
  chain: string;
  showNumber: boolean;
}) {
  const { event, slot, number, index } = write;
  return (
    <li
      className="grid grid-cols-[1.75rem_minmax(0,1fr)_auto] gap-x-3 font-mono text-xs"
      data-testid="slot-write"
      aria-current={current || undefined}
    >
      <span className={cn('text-right', current ? 'text-gray-900' : 'text-gray-400')}>
        {showNumber ? number : index + 1}
      </span>
      <span className="min-w-0 space-y-0.5">
        {writeFields(slot, event).map((field, position) => (
          <span key={field.member?.name ?? position} className="flex min-w-0 flex-wrap gap-x-3">
            {field.member && <span className="text-gray-500">{field.member.name}</span>}
            {field.memberCount ? (
              <span className="font-sans text-gray-500">{field.memberCount} fields</span>
            ) : (
              <CompactValue
                decoded={field.after}
                encoded={field.member ? null : event.after.value_encoded}
                chainId={chain}
                hoverOnly
              />
            )}
            {field.unchanged || field.otherBytes ? (
              <span className="font-sans text-gray-400">
                {field.unchanged ? 'no change' : 'other bytes changed'}
              </span>
            ) : <Difference field={field} write={write} />}
            {event.frame_outcome === 'reverted' && position === 0 && (
              <span className="font-sans text-amber-700 dark:text-amber-400">reverted</span>
            )}
          </span>
        ))}
      </span>
      {event.step !== null && (
        <span className="whitespace-nowrap text-2xs text-gray-400">
          <span className="font-sans">step</span> {event.step}
        </span>
      )}
    </li>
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
  const changedBytes = word.before !== null && word.after !== null
    ? changedByteCount(word.before, word.after)
    : null;

  return (
    <dl
      data-testid="slot-detail"
      className="grid grid-cols-1 gap-x-4 rounded-lg bg-gray-50 px-4 py-3.5 text-xs md:grid-cols-[auto_minmax(0,1fr)] md:gap-y-2.5"
    >
      {(identity.path || metadata) && (
        <Entry label="Variable">
          {identity.path && <FullStoragePath path={identity.path} chainId={chain} />}
          {metadata && <span className="font-mono text-2xs text-gray-400">{metadata}</span>}
        </Entry>
      )}
      {writes.length > 0 && (
        <Entry label={writes.length === 1 ? 'Write' : 'Writes'}>
          <ol className="max-w-[40rem] space-y-1">
            {writes.map((write) => (
              <WriteLine
                key={write.number}
                write={write}
                current={writes.length > 1 && write === row.write}
                chain={chain}
                showNumber={isOrdered}
              />
            ))}
          </ol>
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
        <div className="mt-1.5 flex flex-wrap gap-x-4 text-gray-500">
          {changedBytes !== null && (
            <span>{changedBytes === 0 ? 'No bytes changed' : `${changedBytes} of 32 bytes changed`}</span>
          )}
          {packed && [...packed].reverse().map((field) => (
            <span key={field.name} className="font-mono">
              {field.name} <span className="text-gray-400">{byteRangeLabel(field)}</span>
            </span>
          ))}
        </div>
      </Entry>
      <Entry label="Slot">
        <span className="flex min-w-0 items-center gap-0.5 font-mono text-gray-700">
          <span className="min-w-0 [overflow-wrap:anywhere]">{slot.slot}</span>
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
