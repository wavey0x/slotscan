import { PageFrame } from '@/components/layout/PageFrame';
import { Examples } from '@/components/search/Examples';
import { RecentSearches } from '@/components/search/RecentSearches';
import { SearchForm } from '@/components/search/SearchForm';

export default function HomePage() {
  return (
    <PageFrame variant="form">
      <div className="pt-6 sm:pt-[12vh]">
        <h1 className="text-2xl font-semibold tracking-tight text-gray-900 sm:text-[28px] sm:leading-9">
          Inspect Ethereum storage
        </h1>
        <p className="mb-6 mt-1.5 text-gray-500 sm:text-base">
          Paste a contract to read its layout, or a transaction to see every write.
        </p>
        <SearchForm />
        <Examples />
        <RecentSearches className="mt-9" />
      </div>
    </PageFrame>
  );
}
