import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function valuesEqual(before: unknown, after: unknown): boolean {
  if (Object.is(before, after)) return true;
  if (typeof before !== 'object' || typeof after !== 'object') return false;
  try {
    return JSON.stringify(before) === JSON.stringify(after);
  } catch {
    return false;
  }
}

export function isAddress(value: string): boolean {
  return /^0x[a-fA-F0-9]{40}$/.test(value);
}

const COPY_TEXT_LENGTH = 20;
const COPY_NUMERIC_DIGITS = 12;

export function shouldShowCopyAction(value: unknown, display?: string): boolean {
  if (value === null || value === undefined || typeof value === 'boolean') return false;

  let raw: string;
  try {
    raw = typeof value === 'object'
      ? JSON.stringify(value) ?? String(value)
      : String(value);
  } catch {
    raw = String(value);
  }
  if (display !== undefined && display !== raw) return true;
  if (/^0x[a-fA-F0-9]{8,}$/.test(raw)) return true;

  const numeric = raw.replace(/,/g, '');
  if (/^-?\d+$/.test(numeric)) {
    return numeric.replace(/^-/, '').length > COPY_NUMERIC_DIGITS;
  }

  return raw.length > COPY_TEXT_LENGTH;
}

export function truncateAddress(address: string): string {
  if (address.length !== 42) return address;
  return `${address.slice(0, 6)}…${address.slice(-4)}`;
}

export function truncateHash(hash: string, chars = 8): string {
  if (hash.length <= chars * 2 + 3) return hash;
  return `${hash.slice(0, chars + 2)}…${hash.slice(-chars)}`;
}

const RECENT_SEARCHES_KEY = 'slotscan_recent_inspections';
const MAX_RECENT = 10;

export interface RecentInspection {
  chain: string;
  kind: 'contract' | 'transaction';
  value: string;
  name?: string;
  timestamp: number;
}

export function saveRecentInspection(item: Omit<RecentInspection, 'timestamp'>) {
  try {
    const existing = getRecentInspections();
    const filtered = existing.filter(
      (candidate) => !(
        candidate.chain === item.chain
        && candidate.kind === item.kind
        && candidate.value.toLowerCase() === item.value.toLowerCase()
      )
    );
    const updated = [{ ...item, timestamp: Date.now() }, ...filtered].slice(
      0,
      MAX_RECENT
    );
    localStorage.setItem(RECENT_SEARCHES_KEY, JSON.stringify(updated));
  } catch {
    // localStorage not available
  }
}

export function getRecentInspections(): RecentInspection[] {
  try {
    const stored = localStorage.getItem(RECENT_SEARCHES_KEY);
    return stored ? JSON.parse(stored) : [];
  } catch {
    return [];
  }
}

export function removeRecentInspection(
  item: Pick<RecentInspection, 'chain' | 'kind' | 'value'>
) {
  try {
    const updated = getRecentInspections().filter(
      (candidate) => !(
        candidate.chain === item.chain
        && candidate.kind === item.kind
        && candidate.value.toLowerCase() === item.value.toLowerCase()
      )
    );
    if (updated.length > 0) {
      localStorage.setItem(RECENT_SEARCHES_KEY, JSON.stringify(updated));
    } else {
      localStorage.removeItem(RECENT_SEARCHES_KEY);
    }
  } catch {
    // localStorage not available
  }
}

export function clearRecentInspections() {
  try {
    localStorage.removeItem(RECENT_SEARCHES_KEY);
  } catch {
    // localStorage not available
  }
}

export function updateRecentSearchName(chain: string, address: string, name: string) {
  try {
    const existing = getRecentInspections();
    const updated = existing.map((item) =>
      item.kind === 'contract'
      && item.chain === chain
      && item.value.toLowerCase() === address.toLowerCase()
        ? { ...item, name }
        : item
    );
    localStorage.setItem(RECENT_SEARCHES_KEY, JSON.stringify(updated));
  } catch {
    // localStorage not available
  }
}
