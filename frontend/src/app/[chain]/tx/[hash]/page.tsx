import type { Metadata } from 'next';
import { PageFrame } from '@/components/layout/PageFrame';
import { TransactionStorageExplorer } from '@/components/transaction/TransactionStorageExplorer';
import { preloadData, transactionHistoryUrl } from '@/lib/apiUrls';
import { truncateHash } from '@/lib/utils';

interface TransactionPageProps {
  params: Promise<{ chain: string; hash: string }>;
}

export async function generateMetadata({ params }: TransactionPageProps): Promise<Metadata> {
  const { hash } = await params;
  return { title: `Tx ${truncateHash(hash, 4)} · SlotScan` };
}

export default async function TransactionPage({ params }: TransactionPageProps) {
  const { chain, hash } = await params;
  preloadData(transactionHistoryUrl(chain, hash));
  return (
    <PageFrame>
      <TransactionStorageExplorer chain={chain} txHash={hash} />
    </PageFrame>
  );
}
