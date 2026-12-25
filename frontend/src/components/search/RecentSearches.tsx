'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import {
  clearRecentInspections,
  cn,
  getRecentInspections,
  RecentInspection,
  truncateAddress,
  truncateHash,
} from '@/lib/utils';

interface RecentSearchesProps {
  className?: string;
}

export function RecentSearches({ className }: RecentSearchesProps) {
  const [items, setItems] = useState<RecentInspection[]>([]);

  useEffect(() => {
    setItems(getRecentInspections());
  }, []);

  if (items.length === 0) return null;

  return (
    <section className={cn('w-full', className)}>
      <div className="mb-1.5 flex items-center justify-between">
        <h2 className="text-sm font-medium text-gray-500">Recent</h2>
        <button
          type="button"
          onClick={() => {
            clearRecentInspections();
            setItems([]);
          }}
          className="touch-hitbox text-gray-400 hover:text-gray-900"
        >
          Clear
        </button>
      </div>
      <div>
        {items.map((item) => {
          const isContract = item.kind === 'contract';
          const address = isContract ? truncateAddress(item.value) : truncateHash(item.value, 8);
          return (
            <Link
              key={`${item.kind}:${item.chain}:${item.value.toLowerCase()}`}
              href={isContract ? `/${item.chain}/${item.value}` : `/${item.chain}/tx/${item.value}`}
              className="flex items-baseline gap-3 border-t border-gray-200 py-2.5 no-underline hover:bg-gray-50 hover:no-underline"
            >
              {isContract && item.name && (
                <span className="min-w-0 truncate font-medium text-gray-900">{item.name}</span>
              )}
              <span className={cn('shrink-0 font-mono text-xs', isContract && item.name ? 'text-gray-500' : 'text-gray-900')}>
                {address}
              </span>
              <span className="ml-auto shrink-0 text-gray-400">{isContract ? 'Contract' : 'Transaction'}</span>
            </Link>
          );
        })}
      </div>
    </section>
  );
}
