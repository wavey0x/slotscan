import { ReactNode } from 'react';
import { Check, ExternalLink, X } from 'lucide-react';
import { buttonClass } from '@/components/ui/Button';
import { cn } from '@/lib/utils';

type StatusTone = 'ok' | 'neutral' | 'warning';

export function StatusPill({ tone = 'neutral', children }: { tone?: StatusTone; children: ReactNode }) {
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium',
        tone === 'warning'
          ? 'border-amber-600/30 text-amber-700 dark:text-amber-400'
          : 'border-gray-200 bg-gray-50 text-gray-500',
      )}
    >
      {tone === 'ok' && <Check aria-hidden="true" size={13} strokeWidth={2.25} />}
      {tone === 'warning' && <X aria-hidden="true" size={13} strokeWidth={2.25} />}
      {children}
    </span>
  );
}

export function ExplorerButton({ href }: { href: string }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={buttonClass({ size: 'sm' })}>
      Etherscan
      <ExternalLink aria-hidden="true" size={13} strokeWidth={1.75} />
    </a>
  );
}

export function MetadataItem({ label, children }: { label: string; children: ReactNode }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <span className="text-gray-400">{label}</span>
      {children}
    </span>
  );
}

export function EntityHeader({
  title,
  status,
  actions,
  meta,
}: {
  title: ReactNode;
  status?: ReactNode;
  actions?: ReactNode;
  meta?: ReactNode;
}) {
  return (
    <header className="mb-5" data-testid="entity-header">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-3">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          {title}
          {status}
        </div>
        {actions && (
          <div className="order-last flex w-full gap-2 [&>*]:flex-1 sm:order-none sm:ml-auto sm:w-auto sm:[&>*]:flex-none">
            {actions}
          </div>
        )}
        {meta && (
          <div className="flex w-full min-w-0 flex-wrap items-center gap-x-5 gap-y-1 text-gray-500 sm:order-last">
            {meta}
          </div>
        )}
      </div>
    </header>
  );
}
