import Link from 'next/link';
import Image from 'next/image';
import icon from '@/app/icon.svg';
import { GlobalLookup } from '@/components/search/GlobalLookup';
import { ThemeToggle } from '@/components/layout/ThemeToggle';

export function Header() {
  return (
    <header className="relative border-b border-gray-200">
      <div className="mx-auto flex h-14 w-full max-w-[84rem] items-center gap-4 px-4 sm:gap-8 sm:px-6">
        <Link href="/" className="flex shrink-0 items-center gap-2 text-base font-semibold tracking-tight text-gray-900 no-underline hover:no-underline">
          <Image
            src={icon}
            alt=""
            width={26}
            height={26}
            priority
            className="theme-logo shrink-0"
          />
          <span>SlotScan</span>
        </Link>
        <div className="flex min-w-0 flex-1 items-center justify-end gap-2 sm:justify-start">
          <GlobalLookup />
          <Link
            href="/1/compare"
            className="touch-hitbox px-2 font-medium text-gray-500 no-underline transition-colors hover:text-gray-900 hover:no-underline sm:ml-auto"
          >
            Compare
          </Link>
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}
