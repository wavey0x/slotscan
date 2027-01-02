'use client';

import { FormEvent, useState } from 'react';
import { Search } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/Button';
import { inspectionPath } from '@/lib/navigation';
import { cn } from '@/lib/utils';

export function SearchForm() {
  const router = useRouter();
  const [value, setValue] = useState('');
  const [invalid, setInvalid] = useState(false);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const destination = inspectionPath(value);
    if (!destination) {
      setInvalid(true);
      return;
    }
    router.push(destination);
  };

  return (
    <form onSubmit={handleSubmit}>
      <div
        className={cn(
          'flex h-[52px] items-center gap-2 rounded-lg border bg-white pl-4 pr-2 sm:gap-3',
          invalid ? 'border-red' : 'border-gray-300 focus-within:border-gray-900',
        )}
      >
        <Search aria-hidden="true" size={18} strokeWidth={1.75} className="hidden shrink-0 text-gray-400 sm:block" />
        <input
          id="inspection-query"
          value={value}
          onChange={(event) => {
            setValue(event.target.value);
            setInvalid(false);
          }}
          aria-label="Contract address or transaction hash"
          aria-invalid={invalid}
          aria-describedby={invalid ? 'search-error' : undefined}
          placeholder="0x address or tx hash"
          autoComplete="off"
          spellCheck={false}
          className="h-full min-w-0 flex-1 bg-transparent font-mono text-sm text-gray-900 placeholder:text-sm placeholder:text-gray-400 focus-visible:outline-none focus-visible:ring-0 [@media(pointer:coarse)]:text-[16px]"
        />
        <Button type="submit">Inspect</Button>
      </div>
      {invalid && (
        <p id="search-error" role="alert" className="mt-2 text-red">Enter a contract address or transaction hash</p>
      )}
    </form>
  );
}
