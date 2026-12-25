import { cn } from '@/lib/utils';

const WORD_BYTES = 32;

export interface WordField {
  name: string;
  /** Offset from the low-order end of the word, as compilers report it. */
  offset: number;
  size: number;
}

function wordBytes(word: string): string[] {
  return word.replace(/^0x/, '').padStart(WORD_BYTES * 2, '0').match(/../g) ?? [];
}

export function changedByteCount(before: string, after: string): number {
  const beforeBytes = wordBytes(before);
  return wordBytes(after).filter((byte, index) => byte !== beforeBytes[index]).length;
}

export function byteRangeLabel({ offset, size }: Pick<WordField, 'offset' | 'size'>): string {
  return size === 1 ? `b${offset}` : `b${offset}–${offset + size - 1}`;
}

/**
 * A 32-byte storage word, high-order byte first. Fields draw as separate boxes
 * and, given the previous word, changed bytes invert.
 */
export function ByteWord({
  word,
  previous,
  fields,
  label,
}: {
  word: string;
  previous?: string | null;
  fields?: WordField[];
  label: string;
}) {
  const bytes = wordBytes(word);
  const previousBytes = previous ? wordBytes(previous) : null;
  const fieldAt = (index: number): WordField | null => {
    const offset = WORD_BYTES - 1 - index;
    return fields?.find((field) => offset >= field.offset && offset < field.offset + field.size) ?? null;
  };

  return (
    <div
      role="img"
      aria-label={`${label}: ${word}`}
      data-testid="byte-word"
      className="grid w-full max-w-[40rem] grid-cols-[repeat(16,minmax(0,1fr))] gap-y-1 font-mono text-[11px] leading-none xl:grid-cols-[repeat(32,minmax(0,1fr))]"
    >
      {bytes.map((byte, index) => {
        const changed = previousBytes !== null && previousBytes[index] !== byte;
        const zero = byte === '00';
        const field = fieldAt(index);
        const unused = Boolean(fields) && !field;
        const startsBox = index === 0 || (fields && fieldAt(index - 1) !== field);
        const endsBox = index === WORD_BYTES - 1 || (fields && fieldAt(index + 1) !== field);
        return (
          <span
            key={index}
            data-changed={changed || undefined}
            className={cn(
              'flex h-6 items-center justify-center border-y border-gray-300 text-gray-400',
              unused && 'border-dashed',
              startsBox && 'rounded-l-sm border-l',
              endsBox && 'rounded-r-sm border-r',
              // Two lines of sixteen close their own edges.
              index === 15 && 'max-xl:rounded-r-sm max-xl:border-r',
              index === 16 && 'max-xl:ml-0 max-xl:rounded-l-sm max-xl:border-l',
              fields && startsBox && index > 0 && 'ml-[3px]',
              !zero && 'bg-gray-200 text-gray-900',
              changed && 'bg-gray-900 font-semibold text-white',
            )}
          >
            {zero && !changed ? '·' : byte}
          </span>
        );
      })}
    </div>
  );
}
