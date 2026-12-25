import Link from 'next/link';
import { ArrowRight } from 'lucide-react';

interface Example {
  href: string;
  title: string;
  detail: string;
}

/** Public pages that show each view at its best, in the order worth trying. */
const EXAMPLES: Example[] = [
  {
    href: '/1/tx/0x8e37bdd5003c883a684cd6c944c5fac24cc7f29b15ef23c5f6d7adf41c222f82',
    title: 'A Safe funds four vesting escrows',
    detail: '71 writes',
  },
  {
    href: '/1/tx/0xc310a0affe2169d1f6feec1c63dbc7f7c62a887fa48795d327d4d2da2d6b111d',
    title: 'The 2023 Euler exploit',
    detail: '95 writes',
  },
  {
    href: '/1/0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640',
    title: 'Uniswap V3 USDC/WETH pool',
    detail: 'packed slots',
  },
  {
    href: '/1/0xdac17f958d2ee523a2206206994597c13d831ec7',
    title: 'USDT',
    detail: 'balance lookups',
  },
];

export function Examples() {
  return (
    <section
      aria-labelledby="examples-heading"
      className="mt-6 rounded-lg border border-gray-200 bg-gray-50 px-4 pb-2 pt-3"
      data-testid="examples"
    >
      <h2 id="examples-heading" className="text-sm font-normal text-gray-500">
        No hash handy? Try one of these.
      </h2>
      <ul className="mt-1.5 grid gap-x-6 sm:grid-cols-2">
        {EXAMPLES.map(({ href, title, detail }) => (
          <li key={href} className="min-w-0">
            <Link
              href={href}
              className="group flex min-w-0 items-center gap-2 py-1.5 text-gray-900 no-underline hover:no-underline"
            >
              <span className="truncate font-medium group-hover:underline">{title}</span>
              <span className="shrink-0 text-xs text-gray-400">{detail}</span>
              <ArrowRight
                aria-hidden="true"
                size={13}
                strokeWidth={1.75}
                className="ml-auto shrink-0 text-gray-400 transition-transform group-hover:translate-x-0.5 group-hover:text-gray-900"
              />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
