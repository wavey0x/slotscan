import {
  ContractHistoryResponse,
  PackedFieldResponse,
  SlotChangeResponse,
  StorageChangeResponse,
  TransactionStorageHistoryResponse,
} from './types';
import { valuesEqual } from './utils';

/** One physical SSTORE, numbered by its place in the transaction. */
export interface StorageWrite {
  number: number;
  contract: ContractHistoryResponse;
  slot: SlotChangeResponse;
  event: StorageChangeResponse;
  /** Place of this write among the writes to the same slot. */
  index: number;
}

interface WordPair {
  before: string | null;
  after: string | null;
}

/** One variable, or one member of a packed word, before and after. */
export interface FieldChange {
  member: PackedFieldResponse | null;
  before: unknown;
  after: unknown;
  unchanged: boolean;
  /** The named value held still while the rest of its word moved. */
  otherBytes?: boolean;
  /** Stands for a packed word none of whose members moved, so has no value itself. */
  isWholeWord?: boolean;
}

export interface WriteRow {
  id: string;
  slot: SlotChangeResponse;
  /** The single write in execution order; null for a slot's net change. */
  write: StorageWrite | null;
  writes: StorageWrite[];
  /** Place of the first write this row covers, when the order is known. */
  number: number | null;
  word: WordPair;
  /** The whole word ended as it began. */
  unchanged: boolean;
  fields: FieldChange[];
  reverted: string | null;
}

export interface WriteGroup {
  id: string;
  contract: ContractHistoryResponse;
  /** The first group of its contract, which carries its notes and anchor. */
  isFirst: boolean;
  rows: WriteRow[];
}

type SlotSource = Pick<SlotChangeResponse, 'packed_fields'>;

interface ValueSide {
  value_encoded: string | null;
  value_decoded: unknown;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isKnown(value: unknown): boolean {
  return value !== null && value !== undefined;
}

/** A value unknown on both sides proves nothing about a change. */
function sameValue(before: unknown, after: unknown): boolean {
  return isKnown(before) && isKnown(after) && valuesEqual(before, after);
}

function memberChanges(slot: SlotSource, before: ValueSide, after: ValueSide): FieldChange[] {
  const members = slot.packed_fields ?? [];
  const beforeRecord = isRecord(before.value_decoded) ? before.value_decoded : null;
  const afterRecord = isRecord(after.value_decoded) ? after.value_decoded : null;
  if (!beforeRecord && !afterRecord) return [];

  return Array.from(new Set([
    ...members.map((member) => member.name),
    ...Object.keys(beforeRecord ?? {}),
    ...Object.keys(afterRecord ?? {}),
  ])).flatMap((name) => {
    const member = members.find((candidate) => candidate.name === name) ?? {
      name, type_label: '', offset: 0, size: 32, before: { value_decoded: null }, after: { value_decoded: null },
    };
    const previous = beforeRecord?.[name];
    const next = afterRecord?.[name];
    if (!isKnown(previous) && !isKnown(next)) return [];
    return [{ member, before: previous, after: next, unchanged: sameValue(previous, next) }];
  });
}

/**
 * The changes worth a line: each member of a packed word that moved, or one
 * line for the whole word when none did.
 */
function fieldChanges(slot: SlotSource, before: ValueSide, after: ValueSide, unchanged: boolean): FieldChange[] {
  const members = memberChanges(slot, before, after);
  if (members.length > 0) {
    const changed = members.filter((field) => !field.unchanged);
    if (changed.length > 0) return changed;
    return members.length === 1 ? members : [{
      member: null, before: null, after: null, unchanged, otherBytes: !unchanged, isWholeWord: true,
    }];
  }
  return [{
    member: null,
    before: before.value_decoded,
    after: after.value_decoded,
    unchanged,
    otherBytes: !unchanged && sameValue(before.value_decoded, after.value_decoded),
  }];
}

function writeUnchanged({ before, after, changed_value, effect }: StorageChangeResponse): boolean {
  return effect === 'noop'
    || changed_value === false
    || sameValue(before.value_encoded, after.value_encoded);
}

export function writeFields(slot: SlotSource, event: StorageChangeResponse): FieldChange[] {
  return fieldChanges(slot, event.before, event.after, writeUnchanged(event));
}

function netUnchanged({ before, after, net_changed }: SlotChangeResponse): boolean {
  return net_changed === false || sameValue(before.value_encoded, after.value_encoded);
}

function netFields(slot: SlotChangeResponse): FieldChange[] {
  // A net packed change arrives per member rather than as one decoded record.
  const side = (key: 'before' | 'after'): ValueSide => ({
    value_encoded: slot[key].value_encoded,
    value_decoded: slot.packed_fields?.length
      ? Object.fromEntries(slot.packed_fields.map((field) => [field.name, field[key].value_decoded]))
      : slot[key].value_decoded,
  });
  return fieldChanges(slot, side('before'), side('after'), netUnchanged(slot));
}

/** Every write, in execution order when the trace proves one. */
export function orderedWrites(data: TransactionStorageHistoryResponse): StorageWrite[] {
  const contracts = new Map(data.contracts.map((contract) => [
    contract.storage_address.toLowerCase(),
    { contract, slots: new Map(contract.slots.map((slot) => [slot.slot, slot])) },
  ]));
  const references = data.global_order?.length ? data.global_order : data.contracts.flatMap((contract) => (
    contract.slots.flatMap((slot) => slot.changes.map((event, index) => ({
      ordinal: event.step ?? Number.MAX_SAFE_INTEGER,
      step: event.step,
      storage_address: contract.storage_address,
      slot: slot.slot,
      event_index: index,
    })))
  ));

  return references
    .flatMap((reference) => {
      const owner = contracts.get(reference.storage_address.toLowerCase());
      const slot = owner?.slots.get(reference.slot);
      const event = slot?.changes[reference.event_index];
      if (!owner || !slot || !event) return [];
      return [{ contract: owner.contract, slot, event, index: reference.event_index, ordinal: reference.ordinal }];
    })
    .sort((a, b) => (
      (a.event.step ?? Number.MAX_SAFE_INTEGER) - (b.event.step ?? Number.MAX_SAFE_INTEGER)
      || a.ordinal - b.ordinal
    ))
    .map(({ contract, slot, event, index }, position) => ({
      contract, slot, event, index, number: position + 1,
    }));
}

function slotKey(contract: ContractHistoryResponse, slot: SlotChangeResponse): string {
  return `${contract.storage_address.toLowerCase()}:${slot.namespace}:${slot.slot}`;
}

export function writesBySlot(writes: StorageWrite[]): Map<string, StorageWrite[]> {
  const grouped = new Map<string, StorageWrite[]>();
  for (const write of writes) {
    const key = slotKey(write.contract, write.slot);
    const existing = grouped.get(key);
    if (existing) existing.push(write);
    else grouped.set(key, [write]);
  }
  return grouped;
}

/** Consecutive writes to one contract form a run. */
export function groupInOrder(writes: StorageWrite[], bySlot: Map<string, StorageWrite[]>): WriteGroup[] {
  const groups: WriteGroup[] = [];
  const seen = new Set<string>();
  for (const write of writes) {
    const { contract, slot, event, number } = write;
    let group = groups.at(-1);
    if (group?.contract !== contract) {
      group = { id: `run-${number}`, contract, isFirst: !seen.has(contract.storage_address), rows: [] };
      seen.add(contract.storage_address);
      groups.push(group);
    }
    group.rows.push({
      id: String(number),
      slot,
      write,
      writes: bySlot.get(slotKey(contract, slot)) ?? [write],
      number,
      word: { before: event.before.value_encoded, after: event.after.value_encoded },
      unchanged: writeUnchanged(event),
      fields: writeFields(slot, event),
      reverted: event.frame_outcome === 'reverted' ? 'reverted' : null,
    });
  }
  return groups;
}

function revertedLabel(slot: SlotChangeResponse): string | null {
  const reverted = slot.changes.filter((change) => change.frame_outcome === 'reverted').length;
  if (reverted === 0) return null;
  return reverted === slot.changes.length ? 'reverted' : `${reverted} reverted`;
}

/** One net change per slot, contracts and slots ordered by first write. */
export function groupByContract(
  contracts: ContractHistoryResponse[],
  bySlot: Map<string, StorageWrite[]>,
  isOrdered: boolean,
): WriteGroup[] {
  const first = (row: WriteRow) => row.writes[0]?.number ?? Number.MAX_SAFE_INTEGER;
  return contracts
    .map((contract) => ({
      id: contract.storage_address,
      contract,
      isFirst: true,
      rows: contract.slots.map((slot): WriteRow => {
        const writes = bySlot.get(slotKey(contract, slot)) ?? [];
        return {
          id: `${slot.namespace}:${slot.slot}`,
          slot,
          write: null,
          writes,
          number: isOrdered ? writes[0]?.number ?? null : null,
          word: { before: slot.before.value_encoded, after: slot.after.value_encoded },
          unchanged: netUnchanged(slot),
          fields: netFields(slot),
          reverted: revertedLabel(slot),
        };
      }).sort((a, b) => first(a) - first(b) || a.slot.slot.localeCompare(b.slot.slot)),
    }))
    .sort((a, b) => (
      Math.min(...a.rows.map(first), Number.MAX_SAFE_INTEGER)
      - Math.min(...b.rows.map(first), Number.MAX_SAFE_INTEGER)
    ));
}
