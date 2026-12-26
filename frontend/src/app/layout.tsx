import type { Metadata } from 'next';
import { Geist, JetBrains_Mono } from 'next/font/google';
import { preconnect } from 'react-dom';
import './globals.css';
import { Providers } from './providers';
import { Header } from '@/components/layout/Header';
import { API_BASE } from '@/lib/apiUrls';

const sans = Geist({
  subsets: ['latin'],
  variable: '--font-sans',
});

const mono = JetBrains_Mono({
  subsets: ['latin'],
  variable: '--font-mono',
});

const themeScript = `
  (() => {
    let saved = null;
    try { saved = localStorage.getItem('slotscan-theme'); } catch (_) {}
    const preference = saved === 'light' || saved === 'dark' ? saved : null;
    const dark = preference ? preference === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
    document.documentElement.classList.toggle('dark', dark);
    document.documentElement.style.colorScheme = dark ? 'dark' : 'light';
  })();
`;

export const metadata: Metadata = {
  title: 'SlotScan',
  description: 'Ethereum smart contract storage analyzer',
  metadataBase: new URL('https://slotscan.info'),
  openGraph: {
    title: 'SlotScan',
    description: 'Ethereum smart contract storage analyzer',
    siteName: 'SlotScan',
    type: 'website',
  },
  twitter: {
    card: 'summary_large_image',
    title: 'SlotScan',
    description: 'Ethereum smart contract storage analyzer',
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  // Every page asks the API for something, so have the connection ready.
  preconnect(new URL(API_BASE).origin, { crossOrigin: 'anonymous' });
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>
        <Providers>
          <Header />
          <main>{children}</main>
        </Providers>
      </body>
    </html>
  );
}
