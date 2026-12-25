import type { StorageAccessDescriptor, StorageViewType } from './types';

function keyTypeLabel(keyType: string): string {
  const lower = keyType.toLowerCase();
  if (lower.includes('address')) return 'address';
  if (lower.includes('uint')) return lower.match(/uint\d+/)?.[0] ?? 'uint';
  if (lower.includes('int')) return lower.match(/int\d+/)?.[0] ?? 'int';
  if (lower.includes('bytes')) return lower.match(/bytes\d+/)?.[0] ?? 'bytes';
  if (lower.includes('bool')) return 'bool';
  return 'key';
}

/** Keys and indexes needed to reach one element, outermost first. */
export function storageAccessors(
  rootType: StorageViewType | undefined,
  types: Record<string, StorageViewType>,
): StorageAccessDescriptor[] {
  const accessors: StorageAccessDescriptor[] = [];
  const visited = new Set<string>();
  let current = rootType;

  while (current && (current.encoding === 'mapping' || current.kind === 'array')) {
    if (visited.has(current.id)) return [];
    visited.add(current.id);

    if (current.encoding === 'mapping') {
      if (!current.key_type || !current.value_type) return [];
      const type = types[current.key_type]?.label ?? current.key_type;
      accessors.push({
        kind: 'mapping_key',
        type,
        label: keyTypeLabel(type),
        name: 'Key',
        arrayLength: null,
      });
      current = types[current.value_type];
      continue;
    }

    if (!current.element_type) return [];
    accessors.push({
      kind: 'array_index',
      type: 'uint256',
      label: 'index',
      name: 'Index',
      arrayLength: current.array_length,
    });
    current = types[current.element_type];
  }

  for (const kind of ['mapping_key', 'array_index'] as const) {
    const matches = accessors.filter((accessor) => accessor.kind === kind);
    if (matches.length > 1) {
      matches.forEach((accessor, index) => { accessor.name = `${accessor.name} ${index + 1}`; });
    }
  }
  return accessors;
}

/** The first problem with a typed key or index, or null when it can be sent. */
export function accessError(value: string, accessor: StorageAccessDescriptor): string | null {
  if (!value.trim()) return 'A value is required';
  if (accessor.kind === 'array_index') {
    return /^(?:0x[0-9a-fA-F]+|\d+)$/.test(value)
      ? null
      : 'Enter a non-negative decimal or hexadecimal index';
  }

  const normalized = accessor.type.toLowerCase();
  if (normalized.includes('address') && !/^0x[0-9a-fA-F]{40}$/.test(value)) {
    return 'Enter a 20-byte hexadecimal address';
  }
  if (normalized.includes('bool') && !/^(true|false|0|1)$/i.test(value)) {
    return 'Enter true, false, 0, or 1';
  }
  if (normalized.includes('uint') && !/^(?:0x[0-9a-fA-F]+|\d+)$/.test(value)) {
    return 'Enter a non-negative decimal or hexadecimal integer';
  }
  if (normalized.includes('int') && !/^-?(?:0x[0-9a-fA-F]+|\d+)$/.test(value)) {
    return 'Enter a decimal or hexadecimal integer';
  }
  return null;
}
