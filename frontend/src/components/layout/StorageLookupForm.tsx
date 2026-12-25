'use client';

import { FormEvent, useState } from 'react';
import { CornerDownLeft } from 'lucide-react';
import { queryStorage } from '@/lib/api';
import { accessError } from '@/lib/storage-access';
import type {
  StorageAccessDescriptor,
  StorageQueryLookup,
  StorageViewResponse,
} from '@/lib/types';
import { cn } from '@/lib/utils';

export interface StorageLookupTarget {
  chainId: string;
  address: string;
  blockRef: StorageViewResponse['block_ref'];
  layoutId: string;
}

function placeholder(accessor: StorageAccessDescriptor, position: number): string {
  if (position > 0) return `then ${accessor.label}`;
  if (accessor.kind === 'array_index') {
    return accessor.arrayLength ? `Index below ${accessor.arrayLength}` : 'Look up index';
  }
  return `Look up ${accessor.label}`;
}

/** Key and index fields that stand in for the value of a mapping or array. */
export function StorageLookupForm({
  declarationId,
  variableName,
  accessors,
  target,
  onResult,
}: {
  declarationId: string;
  variableName: string;
  accessors: StorageAccessDescriptor[];
  target: StorageLookupTarget;
  onResult: (lookup: StorageQueryLookup) => void;
}) {
  const [inputs, setInputs] = useState<string[]>(() => accessors.map(() => ''));
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const errorId = `lookup-error-${declarationId}`;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const values = inputs.map((value) => value.trim());
    for (const [index, accessor] of accessors.entries()) {
      const problem = accessError(values[index], accessor);
      if (problem) {
        setError(accessors.length > 1 ? `${accessor.name}: ${problem}` : problem);
        return;
      }
    }

    setIsLoading(true);
    setError(null);
    try {
      const result = await queryStorage({
        chain_id: target.chainId,
        address: target.address,
        block_ref: target.blockRef,
        layout_id: target.layoutId,
        access: {
          declaration_id: declarationId,
          steps: accessors.map((accessor, index) => ({ kind: accessor.kind, value: values[index] })),
        },
      });
      onResult({ ...result, inputs: values });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Lookup failed');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      aria-label={`Look up ${variableName}`}
      className={cn('w-full', accessors.length === 1 && 'max-w-[25rem]')}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        {accessors.map((accessor, index) => (
          <div key={`${accessor.kind}:${index}`} className="relative min-w-[7.5rem] flex-1 sm:max-w-[25rem]">
            <input
              value={inputs[index]}
              onChange={(event) => {
                setInputs(inputs.map((value, position) => (
                  position === index ? event.target.value : value
                )));
                setError(null);
              }}
              inputMode={accessor.kind === 'array_index' ? 'numeric' : undefined}
              aria-label={`${variableName} ${accessor.name.toLowerCase()} (${accessor.label})`}
              aria-invalid={error !== null}
              aria-describedby={error ? errorId : undefined}
              placeholder={placeholder(accessor, index)}
              disabled={isLoading}
              className={cn(
                'peer h-[26px] w-full rounded border border-dashed border-gray-300 bg-white pl-2 font-mono text-xs text-gray-900 placeholder:text-gray-400',
                'focus:border-solid focus:border-gray-900 focus-visible:ring-0 disabled:opacity-60',
                inputs[index] && 'border-solid',
                index === accessors.length - 1 ? 'pr-7' : 'pr-2',
              )}
            />
            {index === accessors.length - 1 && (
              <button
                type="submit"
                aria-label={`Look up ${variableName}`}
                disabled={isLoading}
                className={cn(
                  'touch-hitbox absolute right-1 top-1/2 inline-flex h-5 w-5 -translate-y-1/2 items-center justify-center text-gray-400 hover:text-gray-900 peer-focus:text-gray-900',
                  isLoading && 'animate-pulse',
                )}
              >
                <CornerDownLeft aria-hidden="true" size={13} strokeWidth={1.75} />
              </button>
            )}
          </div>
        ))}
      </div>
      {error && <p id={errorId} className="mt-1 text-xs text-red">{error}</p>}
    </form>
  );
}
