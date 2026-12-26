import { InspectionRow } from '@/components/search/InspectionRow';
import { RecentInspection, truncateAddress, truncateHash } from '@/lib/utils';

interface RecentSearchesProps {
  items: RecentInspection[];
  onClear: () => void;
}

export function RecentSearches({ items, onClear }: RecentSearchesProps) {
  return (
    <section aria-labelledby="recent-heading">
      <div className="mb-1.5 flex items-center justify-between">
        <h2 id="recent-heading" className="text-sm font-medium text-gray-500">Recent</h2>
        <button type="button" onClick={onClear} className="touch-hitbox text-gray-400 hover:text-gray-900">
          Clear
        </button>
      </div>
      {items.map(({ kind, chain, value, name }) => {
        const isContract = kind === 'contract';
        const short = (
          <span className="font-mono text-xs">
            {isContract ? truncateAddress(value) : truncateHash(value, 8)}
          </span>
        );
        const named = isContract && name;
        return (
          <InspectionRow
            key={`${kind}:${chain}:${value.toLowerCase()}`}
            kind={kind}
            href={isContract ? `/${chain}/${value}` : `/${chain}/tx/${value}`}
            title={named ? <span className="font-medium">{name}</span> : short}
            detail={named ? short : undefined}
          />
        );
      })}
    </section>
  );
}
