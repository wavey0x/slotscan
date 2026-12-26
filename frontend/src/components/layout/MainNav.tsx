'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { cn } from '@/lib/utils';

/** The two things SlotScan does. Contract and transaction pages are inspections. */
export function MainNav() {
  const pathname = usePathname();
  const comparing = /^\/[^/]+\/compare$/.test(pathname);
  const items = [
    { href: '/', label: 'Inspect', current: !comparing },
    { href: '/1/compare', label: 'Compare', current: comparing },
  ];

  return (
    <nav aria-label="Main" className="flex h-full shrink-0 items-stretch gap-3.5 sm:gap-5">
      {items.map(({ href, label, current }) => (
        <Link
          key={href}
          href={href}
          aria-current={current ? (pathname === href ? 'page' : 'true') : undefined}
          className={cn(
            // The current item's rule sits on the header's own bottom border.
            '-mb-px flex items-center border-y border-t-transparent font-medium no-underline transition-colors hover:text-gray-900 hover:no-underline',
            current ? 'border-b-gray-900 text-gray-900' : 'border-b-transparent text-gray-500',
          )}
        >
          {label}
        </Link>
      ))}
    </nav>
  );
}
