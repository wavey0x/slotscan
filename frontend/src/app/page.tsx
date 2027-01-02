import { FormSection, PageFrame } from '@/components/layout/PageFrame';
import { SearchForm } from '@/components/search/SearchForm';
import { StartingPoints } from '@/components/search/StartingPoints';

export default function HomePage() {
  return (
    <PageFrame>
      <FormSection
        title="Inspect Ethereum storage"
        description="Paste a contract to read its layout, or a transaction to see every write."
      >
        <SearchForm />
        <StartingPoints />
      </FormSection>
    </PageFrame>
  );
}
