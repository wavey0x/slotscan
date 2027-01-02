'use client';

import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { ArrowUpDown } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { CopyButton } from '@/components/ui/CopyButton';
import { Input } from '@/components/ui/Input';
import type { LayoutComparisonRequest } from '@/lib/types';
import { truncateHash } from '@/lib/utils';

export interface ComparisonUrlState {
  from: string;
  to: string;
  fromBlock: string;
  fromBlockHash: string;
  toBlock: string;
  toBlockHash: string;
}

const ADDRESS_PATTERN = /^0x[0-9a-fA-F]{40}$/;
const BLOCK_PATTERN = /^(0|[1-9][0-9]*)$/;
const BLOCK_HASH_PATTERN = /^0x[0-9a-fA-F]{64}$/;

function validAddress(value: string): boolean {
  return ADDRESS_PATTERN.test(value.trim());
}

function validBlock(value: string): boolean {
  return !value.trim() || BLOCK_PATTERN.test(value.trim());
}

function validBlockHash(value: string): boolean {
  return !value.trim() || BLOCK_HASH_PATTERN.test(value.trim());
}

export function requestFromUrlState(
  state: ComparisonUrlState,
): LayoutComparisonRequest | null {
  if (!validAddress(state.from) || !validAddress(state.to)) return null;
  if (!validBlock(state.fromBlock) || !validBlock(state.toBlock)) return null;
  if (!validBlockHash(state.fromBlockHash) || !validBlockHash(state.toBlockHash)) {
    return null;
  }
  if (state.fromBlockHash && !state.fromBlock) return null;
  if (state.toBlockHash && !state.toBlock) return null;
  return {
    fromAddress: state.from,
    toAddress: state.to,
    ...(state.fromBlock ? { fromBlock: state.fromBlock } : {}),
    ...(state.fromBlockHash ? { fromBlockHash: state.fromBlockHash } : {}),
    ...(state.toBlock ? { toBlock: state.toBlock } : {}),
    ...(state.toBlockHash ? { toBlockHash: state.toBlockHash } : {}),
  };
}

function initialErrors(state: ComparisonUrlState) {
  return {
    from: state.from && !validAddress(state.from) ? 'Enter a valid Ethereum address.' : '',
    to: state.to && !validAddress(state.to) ? 'Enter a valid Ethereum address.' : '',
    fromBlock: !validBlock(state.fromBlock)
      ? 'Use a non-negative decimal block number.'
      : !validBlockHash(state.fromBlockHash)
        ? 'The exact block hash is invalid; edit this block to refresh it.'
      : state.fromBlockHash && !state.fromBlock
        ? 'The exact hash requires a block number.'
        : '',
    toBlock: !validBlock(state.toBlock)
      ? 'Use a non-negative decimal block number.'
      : !validBlockHash(state.toBlockHash)
        ? 'The exact block hash is invalid; edit this block to refresh it.'
      : state.toBlockHash && !state.toBlock
        ? 'The exact hash requires a block number.'
        : '',
  };
}

export function ComparisonForm({
  submitted,
  onSubmit,
}: {
  submitted: ComparisonUrlState;
  onSubmit: (state: ComparisonUrlState) => void;
}) {
  const [draft, setDraft] = useState(submitted);
  const [errors, setErrors] = useState(() => initialErrors(submitted));
  const [blocksOpen, setBlocksOpen] = useState(
    Boolean(
      submitted.fromBlock
      || submitted.fromBlockHash
      || submitted.toBlock
      || submitted.toBlockHash
    ),
  );
  const toRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setDraft(submitted);
    setErrors(initialErrors(submitted));
    if (
      submitted.fromBlock
      || submitted.fromBlockHash
      || submitted.toBlock
      || submitted.toBlockHash
    ) {
      setBlocksOpen(true);
    }
    // Only continue a prefilled inspection. Plain navigation should keep focus
    // on the page without scrolling to a field or summoning a mobile keyboard.
    if (submitted.from && !submitted.to && window.matchMedia('(pointer: fine)').matches) {
      toRef.current?.focus({ preventScroll: true });
    }
  }, [submitted]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const nextErrors = initialErrors(draft);
    if (!draft.from) nextErrors.from = 'Enter a From address.';
    if (!draft.to) nextErrors.to = 'Enter a To address.';
    setErrors(nextErrors);
    if (Object.values(nextErrors).some(Boolean)) return;
    onSubmit({
      ...draft,
      from: draft.from.trim(),
      to: draft.to.trim(),
      fromBlock: draft.fromBlock.trim(),
      toBlock: draft.toBlock.trim(),
    });
  };

  const setAddress = (side: 'from' | 'to', value: string) => {
    setDraft((current) => ({
      ...current,
      [side]: value,
      [side === 'from' ? 'fromBlockHash' : 'toBlockHash']: '',
    }));
    setErrors((current) => ({ ...current, [side]: '' }));
  };

  const setBlock = (side: 'from' | 'to', value: string) => {
    const blockKey = side === 'from' ? 'fromBlock' : 'toBlock';
    const hashKey = side === 'from' ? 'fromBlockHash' : 'toBlockHash';
    setDraft((current) => ({
      ...current,
      [blockKey]: value,
      [hashKey]: '',
    }));
    setErrors((current) => ({ ...current, [blockKey]: '' }));
  };

  const swap = () => {
    setDraft((current) => ({
      from: current.to,
      to: current.from,
      fromBlock: current.toBlock,
      fromBlockHash: current.toBlockHash,
      toBlock: current.fromBlock,
      toBlockHash: current.fromBlockHash,
    }));
    setErrors({ from: '', to: '', fromBlock: '', toBlock: '' });
  };

  return (
    <form onSubmit={submit} noValidate>
      <div className="grid gap-3">
        {(['from', 'to'] as const).map((side) => (
          <div key={side} className="min-w-0">
            <div className="relative">
              <label
                htmlFor={`comparison-${side}-address`}
                className="absolute inset-y-0 left-4 flex items-center text-gray-500"
              >
                {side === 'from' ? 'From' : 'To'}
              </label>
              <Input
                id={`comparison-${side}-address`}
                ref={side === 'to' ? toRef : undefined}
                value={draft[side]}
                onChange={(event) => setAddress(side, event.target.value)}
                placeholder="0x address"
                autoComplete="off"
                spellCheck={false}
                aria-invalid={Boolean(errors[side])}
                aria-describedby={errors[side] ? `${side}-address-error` : undefined}
                className="peer h-[52px] rounded-lg pl-16 pr-12 font-mono placeholder:text-sm aria-[invalid=true]:border-red sm:pr-4 [@media(pointer:coarse)]:text-[16px]"
              />
              {validAddress(draft[side]) && (
                <>
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-y-px left-16 right-12 flex items-center bg-white font-mono text-gray-900 peer-focus:hidden sm:hidden"
                  >
                    {truncateHash(draft[side].trim())}
                  </span>
                  <div className="absolute inset-y-0 right-4 flex items-center sm:hidden">
                    <CopyButton value={draft[side].trim()} label={`Copy ${side} address`} />
                  </div>
                </>
              )}
            </div>
            {errors[side] && (
              <span id={`${side}-address-error`} role="alert" className="mt-1 block text-xs text-red">
                {errors[side]}
              </span>
            )}
          </div>
        ))}
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={swap}>
            <ArrowUpDown aria-hidden="true" size={14} />
            Swap
          </Button>
          <button
            type="button"
            aria-expanded={blocksOpen}
            onClick={() => setBlocksOpen((open) => !open)}
            className="touch-hitbox inline-flex h-8 items-center text-xs text-gray-500 hover:text-gray-900"
          >
            {blocksOpen ? 'Hide blocks' : 'Specific blocks'}
            <span className="ml-1 text-2xs" aria-hidden="true">
              {blocksOpen ? '−' : '+'}
            </span>
          </button>
        </div>
        <Button type="submit" size="sm">Compare</Button>
      </div>

      {blocksOpen && (
        <div className="mt-3 grid gap-3 md:grid-cols-2">
          <div>
            <label
              htmlFor="comparison-from-block"
              className="mb-1 block text-2xs text-gray-500"
            >
              From block
            </label>
            <Input
              id="comparison-from-block"
              inputMode="numeric"
              value={draft.fromBlock}
              onChange={(event) => setBlock('from', event.target.value)}
              placeholder="Latest"
              aria-invalid={Boolean(errors.fromBlock)}
              aria-describedby={
                errors.fromBlock ? 'from-block-error' : undefined
              }
              className="font-mono text-xs [@media(pointer:coarse)]:text-[16px]"
            />
            {errors.fromBlock && (
              <span
                id="from-block-error"
                className="mt-1 block text-xs text-red"
              >
                {errors.fromBlock}
              </span>
            )}
          </div>
          <div>
            <label
              htmlFor="comparison-to-block"
              className="mb-1 block text-2xs text-gray-500"
            >
              To block
            </label>
            <Input
              id="comparison-to-block"
              inputMode="numeric"
              value={draft.toBlock}
              onChange={(event) => setBlock('to', event.target.value)}
              placeholder="Latest"
              aria-invalid={Boolean(errors.toBlock)}
              aria-describedby={
                errors.toBlock ? 'to-block-error' : undefined
              }
              className="font-mono text-xs [@media(pointer:coarse)]:text-[16px]"
            />
            {errors.toBlock && (
              <span
                id="to-block-error"
                className="mt-1 block text-xs text-red"
              >
                {errors.toBlock}
              </span>
            )}
          </div>
        </div>
      )}
    </form>
  );
}
