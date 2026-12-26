'use client';

import { useEffect, useState } from 'react';
import { Examples } from '@/components/search/Examples';
import { RecentSearches } from '@/components/search/RecentSearches';
import { clearRecentInspections, cn, getRecentInspections, RecentInspection } from '@/lib/utils';

/** What to open without a hash at hand: your own history first, then examples. */
export function StartingPoints() {
  const [recent, setRecent] = useState<RecentInspection[] | null>(null);

  useEffect(() => {
    setRecent(getRecentInspections());
  }, []);

  return (
    // Only the browser knows the history. Waiting for it keeps the examples from jumping.
    <div className={cn('mt-9 space-y-9', recent === null && 'invisible')}>
      {recent && recent.length > 0 && (
        <RecentSearches
          items={recent}
          onClear={() => {
            clearRecentInspections();
            setRecent([]);
          }}
        />
      )}
      <Examples />
    </div>
  );
}
