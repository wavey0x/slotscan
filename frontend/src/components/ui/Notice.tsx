import { ReactNode } from 'react';
import { cn } from '@/lib/utils';

/** Bordered message for a result that is empty, unavailable, or failed. */
export function Notice({
  title,
  tone = 'neutral',
  children,
  className,
}: {
  title?: ReactNode;
  tone?: 'neutral' | 'error';
  children?: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        'rounded-lg border px-5 py-4 text-sm text-gray-500',
        tone === 'error' ? 'border-red/30' : 'border-gray-200',
        className,
      )}
    >
      {title && (
        <div className={cn('font-medium', tone === 'error' ? 'text-red' : 'text-gray-900')}>
          {title}
        </div>
      )}
      {children}
    </div>
  );
}
