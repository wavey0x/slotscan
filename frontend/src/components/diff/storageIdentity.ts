import type { SlotChangeResponse } from '@/lib/types';
import { formatStorageLocation } from '@/lib/storage-location';

export interface StorageIdentityMember {
  name: string;
  type_label: string;
}

export interface StorageIdentity {
  primary: string;
  path: string | null;
  detail: string;
  type: string | null;
  qualifier: string | null;
  isRaw: boolean;
}

export function canonicalVariablePath(path: string): string {
  return path
    .replace(/\[\+\d+\]/g, '')
    .replace(/\s+\([^)]+\)\s*$/, '')
    .trim();
}

function pathQualifier(path: string | null): string | null {
  return path?.match(/\(([^)]+)\)\s*(?:\[\+\d+\])?$/)?.[1] ?? null;
}

function dataPartQualifier(
  slot: Pick<SlotChangeResponse, 'data_part_index' | 'data_part_count'>,
): string | null {
  const index = slot.data_part_index;
  const count = slot.data_part_count;
  if (
    index === null
    || index === undefined
    || count === null
    || count === undefined
    || count <= 0
    || index < 0
    || index >= count
  ) {
    return null;
  }
  return `${index + 1}/${count}`;
}

/** Names shown for a word shared by variables that have no common container. */
const MAX_SHARED_NAMES = 3;

function sharedVariableNames(names: string[]): string {
  if (names.length <= MAX_SHARED_NAMES) return names.join(', ');
  const shown = names.slice(0, MAX_SHARED_NAMES - 1);
  return `${shown.join(', ')} +${names.length - shown.length} more`;
}

function variablePath(
  slot: Pick<SlotChangeResponse, 'variable_name' | 'variable_path' | 'packed_fields'>,
  member?: StorageIdentityMember | null,
): string | null {
  if (!slot.variable_path) {
    // Separate top-level variables can share one word. Each is already a full
    // path, and naming only the first would misattribute the others.
    if (member) return member.name;
    const names = slot.packed_fields?.map((field) => field.name) ?? [];
    return names.length > 0 ? sharedVariableNames(names) : slot.variable_name;
  }

  const base = canonicalVariablePath(slot.variable_path);
  if (!base) return null;
  if (!member || base.endsWith(`.${member.name}`)) return base;
  // Packed array elements arrive as "[3]" and struct members as "name".
  return member.name.startsWith('[') ? `${base}${member.name}` : `${base}.${member.name}`;
}

export function deriveStorageIdentity(
  slot: SlotChangeResponse,
  member?: StorageIdentityMember | null,
  { packed = false }: { packed?: boolean } = {},
): StorageIdentity {
  const rawPath = slot.variable_path || slot.variable_name;
  const path = variablePath(slot, member);
  const fallback = formatStorageLocation({ slot: slot.slot });
  const qualifiers = [
    pathQualifier(rawPath),
    dataPartQualifier(slot),
    packed ? 'packed' : null,
  ].filter((value): value is string => Boolean(value));
  const rawType = member?.type_label
    || slot.value_type
    || slot.type_label
    || slot.struct_definition?.name
    || null;
  const type = rawType === 'packed'
    ? slot.struct_definition?.name ?? null
    : rawType;

  return {
    primary: path || fallback.slot,
    path,
    detail: path || slot.slot,
    type,
    qualifier: qualifiers.length > 0 ? qualifiers.join(' · ') : null,
    isRaw: !path,
  };
}

export function storageIdentityMetadata(identity: StorageIdentity): string | null {
  const parts = [identity.type, identity.qualifier].filter(
    (value): value is string => Boolean(value),
  );
  return parts.length > 0 ? parts.join(' · ') : null;
}
