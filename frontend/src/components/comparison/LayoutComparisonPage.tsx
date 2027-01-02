'use client';

import { useMemo } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import {
  ComparisonForm,
  ComparisonUrlState,
  requestFromUrlState,
} from '@/components/comparison/ComparisonForm';
import { ComparisonResult } from '@/components/comparison/ComparisonResult';
import { FormSection } from '@/components/layout/PageFrame';
import { Notice } from '@/components/ui/Notice';
import { useLayoutComparison } from '@/lib/hooks/useLayoutComparison';

function value(params: URLSearchParams, key: string): string {
  return params.get(key) || '';
}

export function LayoutComparisonPage({ chain }: { chain: string }) {
  const pathname = usePathname();
  const router = useRouter();
  const searchParams = useSearchParams();
  const submitted = useMemo<ComparisonUrlState>(() => ({
    from: value(searchParams, 'from'),
    to: value(searchParams, 'to'),
    fromBlock: value(searchParams, 'fromBlock'),
    fromBlockHash: value(searchParams, 'fromBlockHash'),
    toBlock: value(searchParams, 'toBlock'),
    toBlockHash: value(searchParams, 'toBlockHash'),
  }), [searchParams]);
  const request = useMemo(
    () => requestFromUrlState(submitted),
    [submitted],
  );
  const query = useLayoutComparison(chain, request);

  const submit = (next: ComparisonUrlState) => {
    const params = new URLSearchParams();
    params.set('from', next.from);
    params.set('to', next.to);
    if (next.fromBlock) params.set('fromBlock', next.fromBlock);
    if (next.fromBlockHash) params.set('fromBlockHash', next.fromBlockHash);
    if (next.toBlock) params.set('toBlock', next.toBlock);
    if (next.toBlockHash) params.set('toBlockHash', next.toBlockHash);
    router.push(`${pathname}?${params}`);
  };

  return (
    <>
      <FormSection
        title="Compare layouts"
        description="Compare two contracts or the same contract at different blocks."
      >
        <ComparisonForm submitted={submitted} onSubmit={submit} />
      </FormSection>

      {query.isLoading && request && !query.data && (
        <Notice className="mt-8">Resolving exact layouts…</Notice>
      )}
      {query.error && !query.data && (
        <Notice className="mt-8" tone="error" title="Comparison request failed">
          <p className="mt-1">{(query.error as Error).message}</p>
          <button
            type="button"
            onClick={() => { void query.refetch(); }}
            className="mt-3 text-gray-900 underline underline-offset-2"
          >
            Retry
          </button>
        </Notice>
      )}
      {query.data && (
        <ComparisonResult
          chain={chain}
          report={query.data}
          refreshing={query.isFetching}
          refreshFailed={Boolean(query.error)}
          onRetry={() => { void query.refetch(); }}
        />
      )}
    </>
  );
}
