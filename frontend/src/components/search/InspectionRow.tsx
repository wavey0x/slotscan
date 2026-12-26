import type { ReactNode } from 'react';
import Link from 'next/link';
import { ArrowRightLeft, FileCode2 } from 'lucide-react';
import { cn } from '@/lib/utils';

const KINDS = {
  contract: { Icon: FileCode2, label: 'Contract' },
  transaction: { Icon: ArrowRightLeft, label: 'Transaction' },
};

interface InspectionRowProps {
  href: string;
  kind: keyof typeof KINDS;
  title: ReactNode;
  detail?: ReactNode;
  quiet?: boolean;
}

/** One contract or transaction to open. The icon says which. */
export function InspectionRow({ href, kind, title, detail, quiet = false }: InspectionRowProps) {
  const { Icon, label } = KINDS[kind];
  return (
    <Link
      href={href}
      className={cn(
        'flex items-center gap-2.5 border-t border-gray-200 py-2.5 no-underline transition-colors hover:bg-gray-50 hover:text-gray-900 hover:no-underline',
        quiet ? 'text-gray-500' : 'text-gray-900',
      )}
    >
      <span title={label} className="shrink-0 text-gray-400">
        <Icon aria-hidden="true" size={15} strokeWidth={1.75} />
        <span className="sr-only">{label}</span>
      </span>
      <span className="min-w-0 truncate">{title}</span>
      {detail && <span className="ml-auto shrink-0 text-xs text-gray-400">{detail}</span>}
    </Link>
  );
}
