'use client';

import { useState } from 'react';
import { ChevronDown, Hand } from 'lucide-react';
import { InspectionRow } from '@/components/search/InspectionRow';

interface Example {
  kind: 'contract' | 'transaction';
  href: string;
  title: string;
  detail: string;
}

/** Public pages that show each view at its best, in the order worth trying. */
const EXAMPLES: Example[] = [
  {
    kind: 'transaction',
    href: '/1/tx/0x8e37bdd5003c883a684cd6c944c5fac24cc7f29b15ef23c5f6d7adf41c222f82',
    title: 'A Safe funds four vesting escrows',
    detail: '71 writes',
  },
  {
    kind: 'transaction',
    href: '/1/tx/0xc310a0affe2169d1f6feec1c63dbc7f7c62a887fa48795d327d4d2da2d6b111d',
    title: 'The 2023 Euler exploit',
    detail: '95 writes',
  },
  {
    kind: 'contract',
    href: '/1/0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640',
    title: 'Uniswap V3 USDC/WETH pool',
    detail: 'packed slots',
  },
  {
    kind: 'contract',
    href: '/1/0xdac17f958d2ee523a2206206994597c13d831ec7',
    title: 'USDT',
    detail: 'balance lookups',
  },
];

export function Examples() {
  const [expanded, setExpanded] = useState(false);

  return (
    <section aria-labelledby="examples-heading" data-testid="examples">
      <h2 id="examples-heading" className="text-sm font-normal">
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls="example-links"
          onClick={() => setExpanded((open) => !open)}
          className="group flex min-h-11 w-full items-center gap-2 py-2 text-left text-gray-500 focus-visible:ring-offset-2 focus-visible:ring-offset-white"
        >
          <Hand
            aria-hidden="true"
            size={17}
            viewBox="-1 -1 27 27"
            strokeWidth={1.75}
            className="-rotate-[24deg] shrink-0 text-gray-400"
          >
            <path key="wave" d="M1 9a8 8 0 0 1 3-6M19 0a8 8 0 0 1 6 5" />
          </Hand>
          <span>
            New here?{' '}
            <span className="inline-block text-balance text-gray-700 underline-offset-2 group-hover:text-gray-900 [@media(hover:hover)]:group-hover:underline">
              Explore real transactions and contracts
            </span>
          </span>
          <ChevronDown
            aria-hidden="true"
            size={15}
            strokeWidth={1.75}
            className="shrink-0 group-hover:text-gray-900 group-aria-expanded:rotate-180 motion-safe:transition-transform"
          />
        </button>
      </h2>
      <div id="example-links" hidden={!expanded}>
        {EXAMPLES.map(({ detail, ...example }) => (
          <InspectionRow
            key={example.href}
            quiet
            {...example}
            detail={<span className="hidden min-[360px]:inline">{detail}</span>}
          />
        ))}
      </div>
    </section>
  );
}
