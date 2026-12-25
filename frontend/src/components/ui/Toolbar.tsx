import { InputHTMLAttributes, ReactNode } from 'react';
import { Search } from 'lucide-react';
import { Input } from '@/components/ui/Input';
import { cn } from '@/lib/utils';

/** One row of page controls between rules. Whole controls wrap when narrow. */
export function Toolbar({ children, testId }: { children: ReactNode; testId?: string }) {
  return (
    <div
      className="flex flex-wrap items-center gap-x-3 gap-y-2 border-gray-200 pb-2 sm:border-y sm:py-2"
      data-testid={testId}
    >
      {children}
    </div>
  );
}

export function FilterInput({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <div className={cn('relative min-w-0', className)}>
      <Search
        aria-hidden="true"
        size={13}
        strokeWidth={1.75}
        className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-400"
      />
      <Input type="search" className="h-[30px] py-0 pl-8 pr-2" {...props} />
    </div>
  );
}
