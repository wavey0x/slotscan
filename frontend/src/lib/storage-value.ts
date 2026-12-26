import { isAddress, truncateHash } from './utils';

export type StorageValueMode = 'decoded' | 'hex';

export interface StorageValuePresentation {
  /** One-line text that fits every viewport. */
  display: string;
  /** Digit groups of an integer short enough to show in full where there is room. */
  digits: string[] | null;
  /** Viewport from which a value cell has that room. */
  digitsFrom: 'lg' | 'xl';
  /** Complete value, used for disclosure and copying. */
  full: string;
  isInteger: boolean;
  isMissing: boolean;
}

const LONG_TEXT_LENGTH = 48;
/** Shorter integers read well as they are. */
const GROUPED_DIGITS = 11;
/** Integers at least this long use exponent form where space is tight. */
const COMPACT_DIGITS = 16;
/** Longest integers the value cells of a laptop and of a desktop can hold. */
const LAPTOP_DIGITS = 22;
const DESKTOP_DIGITS = 30;
/** By far the most common huge value: an unlimited approval. */
const MAX_UINT256 = ((BigInt(1) << BigInt(256)) - BigInt(1)).toString();

function compactText(value: string): string {
  if (/^0x[a-fA-F0-9]{16,}$/.test(value)) return truncateHash(value, 6);
  const line = value.replace(/\s*\n\s*/g, ' ');
  if (line.length <= LONG_TEXT_LENGTH) return line;
  return `${line.slice(0, 28)}…${line.slice(-16)}`;
}

/** Split an integer into three-digit groups, keeping its sign on the first. */
export function digitGroups(value: string): string[] {
  const digits = value.replace(/^-/, '');
  if (digits.length < GROUPED_DIGITS) return [value];
  const groups = digits.split(/(?=(?:\d{3})+$)/);
  return value.startsWith('-') ? [`-${groups[0]}`, ...groups.slice(1)] : groups;
}

function exponentForm(value: string): string {
  const digits = value.replace(/^-/, '');
  const fraction = digits.slice(1, 5).replace(/0+$/, '');
  return `${value.startsWith('-') ? '-' : ''}${digits[0]}${fraction && `.${fraction}`}e${digits.length - 1}`;
}

function serializeDecodedValue(decoded: unknown, encoded: string | null): string {
  if (typeof decoded === 'object' && decoded !== null) {
    try {
      return JSON.stringify(decoded) ?? String(decoded);
    } catch {
      return String(decoded);
    }
  }
  // JSON numbers past the safe range lose digits; the encoded word does not.
  if (typeof decoded === 'number' && !Number.isSafeInteger(decoded) && encoded) {
    return BigInt(encoded).toString();
  }
  const text = String(decoded);
  const digits = text.replace(/,/g, '');
  return /^-?\d+$/.test(digits) ? digits : text;
}

/** An integer as decoded, or null for anything else. */
export function integerValue(decoded: unknown, encoded: string | null): bigint | null {
  if (typeof decoded !== 'number' && typeof decoded !== 'string') return null;
  const { full, isInteger } = deriveStorageValue({ decoded, encoded });
  return isInteger ? BigInt(full) : null;
}

/** What to add when a change shortens to the same text on both sides. */
export function hiddenDifference(
  before: StorageValuePresentation,
  after: StorageValuePresentation,
): string | null {
  if (before.isMissing || after.isMissing) return null;
  if (before.full === after.full || before.display !== after.display) return null;
  if (before.isInteger && after.isInteger) {
    const difference = BigInt(after.full) - BigInt(before.full);
    const negative = difference < BigInt(0);
    const { display } = deriveStorageValue({
      decoded: (negative ? -difference : difference).toString(),
    });
    return `${negative ? '−' : '+'}${display}`;
  }
  return 'changed inside';
}

/**
 * Derive one canonical display, disclosure, and copy representation for a
 * scalar storage value.
 */
export function deriveStorageValue({
  decoded,
  encoded = null,
  mode = 'decoded',
  missing = 'unknown',
}: {
  decoded: unknown;
  encoded?: string | null;
  mode?: StorageValueMode;
  missing?: string;
}): StorageValuePresentation {
  const isKnown = decoded !== null && decoded !== undefined;
  const full = mode === 'hex' || !isKnown
    ? encoded
    : serializeDecodedValue(decoded, encoded);
  if (full === null) {
    return { display: missing, digits: null, digitsFrom: 'lg', full: missing, isInteger: false, isMissing: true };
  }

  if (mode === 'decoded' && /^-?\d+$/.test(full)) {
    const length = full.replace(/^-/, '').length;
    return {
      display: full === MAX_UINT256 ? 'max uint256' : length >= COMPACT_DIGITS ? exponentForm(full) : full,
      digits: length <= DESKTOP_DIGITS ? digitGroups(full) : null,
      digitsFrom: length <= LAPTOP_DIGITS ? 'lg' : 'xl',
      full,
      isInteger: true,
      isMissing: false,
    };
  }

  return {
    display: full === '' ? '""' : isAddress(full) ? full : compactText(full),
    digits: null,
    digitsFrom: 'lg',
    full,
    isInteger: false,
    isMissing: false,
  };
}
