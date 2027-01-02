'use client';

import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import { Search, X } from 'lucide-react';
import { usePathname, useRouter } from 'next/navigation';
import { inspectionPath } from '@/lib/navigation';
import { cn } from '@/lib/utils';

function isEditable(target: EventTarget | null): boolean {
  return target instanceof HTMLElement
    && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
}

export function GlobalLookup() {
  const pathname = usePathname();
  // A search panel and its draft belong only to the page that opened it.
  return <Lookup key={pathname} atHome={pathname === '/'} />;
}

function Lookup({ atHome }: { atHome: boolean }) {
  const router = useRouter();
  const trigger = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [invalid, setInvalid] = useState(false);

  const focusLookup = useCallback(() => {
    if (atHome) {
      document.getElementById('inspection-query')?.focus();
    } else if (input.current) {
      input.current.focus();
    } else {
      setInvalid(false);
      setOpen(true);
    }
  }, [atHome]);

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return;
      if (isEditable(event.target)) return;
      event.preventDefault();
      focusLookup();
    };
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, [focusLookup]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const destination = inspectionPath(input.current?.value ?? '');
    if (!destination) {
      setInvalid(true);
      return;
    }
    setOpen(false);
    router.push(destination);
  };

  return (
    <div
      className="flex min-w-0 flex-1 items-center justify-end gap-2"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (open && event.key === 'Escape') {
          setOpen(false);
          trigger.current?.focus({ preventScroll: true });
        }
      }}
    >
      {open && (
        <form
          onSubmit={submit}
          className="absolute inset-x-0 top-full z-30 bg-white px-4 py-2 sm:static sm:min-w-0 sm:max-w-[25rem] sm:flex-1 sm:p-0"
        >
          <div className={cn(
            'relative flex h-9 items-center gap-2 rounded-md border pl-2.5 pr-2 sm:h-8',
            invalid ? 'border-red' : 'border-gray-300 focus-within:border-gray-900',
          )}>
            <Search aria-hidden="true" size={14} strokeWidth={1.75} className="shrink-0 text-gray-400" />
            <input
              id="global-lookup"
              ref={input}
              autoFocus
              autoComplete="off"
              spellCheck={false}
              onChange={() => setInvalid(false)}
              aria-label="Contract address or transaction hash"
              aria-invalid={invalid}
              aria-describedby={invalid ? 'global-lookup-error' : undefined}
              placeholder="Address or tx hash"
              className="h-full min-w-0 flex-1 bg-transparent text-sm text-gray-900 placeholder:text-gray-400 focus-visible:outline-none focus-visible:ring-0 [@media(pointer:coarse)]:text-[16px]"
            />
            {invalid && (
              <p
                id="global-lookup-error"
                role="alert"
                className="absolute left-0 top-full mt-1.5 rounded-md border border-gray-300 bg-white px-2.5 py-1 text-xs text-red shadow-sm"
              >
                Enter a contract address or transaction hash
              </p>
            )}
          </div>
        </form>
      )}
      <button
        ref={trigger}
        type="button"
        aria-label={open ? 'Close search' : 'Search'}
        aria-keyshortcuts="/"
        aria-expanded={atHome ? undefined : open}
        aria-controls={atHome ? 'inspection-query' : open ? 'global-lookup' : undefined}
        onMouseDown={(event) => { if (open) event.preventDefault(); }}
        onClick={() => open ? setOpen(false) : focusLookup()}
        className="touch-hitbox inline-flex h-8 min-w-8 shrink-0 items-center justify-center gap-2 rounded-md text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-900 sm:px-2"
      >
        {open ? <X aria-hidden="true" size={16} /> : (
          <>
            <Search aria-hidden="true" size={16} strokeWidth={1.75} />
            <span className="hidden sm:inline">Search</span>
            <kbd aria-hidden="true" className="hidden rounded-sm border border-gray-300 px-1.5 font-sans text-2xs leading-4 text-gray-400 sm:inline">
              /
            </kbd>
          </>
        )}
      </button>
    </div>
  );
}
