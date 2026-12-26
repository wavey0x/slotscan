import type { Metadata } from 'next';
import { ContractPage } from '@/components/contract/ContractPage';
import { PageFrame } from '@/components/layout/PageFrame';
import { preloadData, storageViewUrl } from '@/lib/apiUrls';
import { truncateAddress } from '@/lib/utils';

interface ContractRouteProps {
  params: Promise<{ chain: string; address: string }>;
}

export async function generateMetadata({ params }: ContractRouteProps): Promise<Metadata> {
  const { address } = await params;
  return { title: `${truncateAddress(address)} · SlotScan` };
}

export default async function ContractRoute({ params }: ContractRouteProps) {
  const { chain, address } = await params;
  preloadData(storageViewUrl(chain, address));
  return (
    <PageFrame>
      <ContractPage chain={chain} address={address} />
    </PageFrame>
  );
}
