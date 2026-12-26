'use client';

import { FormEvent, useEffect, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { usePathname, useRouter } from 'next/navigation';
import { inspectionPath } from '@/lib/navigation';
import { cn } from '@/lib/utils';

function isEditable(target: EventTarget | null): boolean {
  return target instanceof HTMLElement
    && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
}

export function GlobalLookup() {
  const pathname = usePathname();
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const [value, setValue] = useState('');
  const [invalid, setInvalid] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const hidden = pathname === '/';

  useEffect(() => {
    if (hidden) return;
    const focusLookup = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return;
      if (isEditable(event.target)) return;
      event.preventDefault();
      setMobileOpen(true);
      inputRef.current?.focus();
    };
    window.addEventListener('keydown', focusLookup);
    return () => window.removeEventListener('keydown', focusLookup);
  }, [hidden]);

  if (hidden) return null;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const destination = inspectionPath(value);
    if (!destination) {
      setInvalid(true);
      return;
    }
    setValue('');
    setInvalid(false);
    setMobileOpen(false);
    router.push(destination);
  };

  const input = (id: string, mobile = false) => (
    <div
      className={cn(
        'relative flex h-8 min-w-0 flex-1 items-center gap-2 rounded-md border bg-white pl-2.5 pr-2 focus-within:border-gray-900',
        invalid ? 'border-red' : 'border-gray-300',
      )}
    >
      <Search aria-hidden="true" size={14} strokeWidth={1.75} className="shrink-0 text-gray-400" />
      <label htmlFor={id} className="sr-only">Contract address or transaction hash</label>
      <input
        id={id}
        ref={mobile ? undefined : inputRef}
        value={value}
        onChange={(event) => {
          setValue(event.target.value);
          setInvalid(false);
        }}
        autoFocus={mobile}
        aria-invalid={invalid}
        aria-describedby={invalid ? `${id}-error` : undefined}
        placeholder="Search address or transaction"
        className="peer h-full min-w-0 flex-1 bg-transparent text-sm text-gray-900 placeholder:text-gray-400 focus-visible:outline-none focus-visible:ring-0"
      />
      {!mobile && (
        <kbd
          aria-hidden="true"
          className="shrink-0 rounded-sm border border-gray-300 px-1.5 font-sans text-2xs leading-4 text-gray-400 peer-focus:hidden"
        >
          /
        </kbd>
      )}
      {invalid && (
        <p
          id={`${id}-error`}
          role="alert"
          className="absolute left-0 top-full z-30 mt-1.5 rounded-md border border-gray-300 bg-white px-2.5 py-1 text-xs text-red shadow-sm"
        >
          Enter a contract address or transaction hash
        </p>
      )}
    </div>
  );

  return (
    <>
      <form onSubmit={submit} className="mr-auto hidden w-full max-w-[25rem] sm:flex">
        {input('global-lookup')}
      </form>
      <button
        type="button"
        aria-label={mobileOpen ? 'Close search' : 'Search'}
        aria-expanded={mobileOpen}
        onClick={() => setMobileOpen((open) => !open)}
        className="touch-hitbox inline-flex h-8 w-8 items-center justify-center text-gray-500 hover:text-gray-900 sm:hidden"
      >
        <Search size={17} strokeWidth={1.75} />
      </button>
      {mobileOpen && (
        <form
          onSubmit={submit}
          className="absolute inset-x-0 top-full z-20 flex border-b border-gray-200 bg-white px-4 py-2 sm:hidden"
          data-testid="mobile-lookup"
        >
          {input('global-lookup-mobile', true)}
        </form>
      )}
    </>
  );
}
