import { ReactNode } from 'react';
import { cn } from '@/lib/utils';

interface PageFrameProps {
  children: ReactNode;
  variant?: 'form' | 'data';
  className?: string;
}

export function PageFrame({ children, variant = 'data', className }: PageFrameProps) {
  return (
    <div
      className={cn(
        'mx-auto w-full px-4 pb-16 pt-6 sm:px-6',
        variant === 'form' ? 'max-w-[43rem]' : 'max-w-[84rem]',
        className
      )}
    >
      {children}
    </div>
  );
}
