import { Lightbulb } from 'lucide-react';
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
  return (
    <section aria-labelledby="examples-heading" data-testid="examples">
      <h2 id="examples-heading" className="mb-1.5 flex items-center gap-2.5 text-sm font-normal text-gray-500">
        <Lightbulb aria-hidden="true" size={15} strokeWidth={1.75} className="text-gray-400" />
        Try an example
      </h2>
      {EXAMPLES.map((example) => <InspectionRow key={example.href} quiet {...example} />)}
    </section>
  );
}
