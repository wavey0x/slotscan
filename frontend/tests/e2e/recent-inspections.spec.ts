import { expect, test } from '@playwright/test';

const ADDRESS = '0x1234567890abcdef1234567890abcdef12345678';
const TX_HASH = `0x${'12'.repeat(32)}`;
const STORAGE_KEY = 'slotscan_recent_inspections';

test.beforeEach(async ({ page }) => {
  await page.route('**/api/slotscan/**', async (route) => {
    await route.fulfill({
      status: 404,
      json: {
        detail: {
          error: 'Transaction not found',
          code: 'TX_NOT_FOUND',
        },
      },
    });
  });
});

test('not-found transactions stay out of recently viewed', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(({ key, txHash }) => {
    localStorage.setItem(key, JSON.stringify([{
      chain: '1',
      kind: 'transaction',
      value: txHash,
      timestamp: Date.now(),
    }]));
  }, { key: STORAGE_KEY, txHash: TX_HASH });

  await page.goto(`/1/tx/${TX_HASH}`);
  await expect(page.getByText('Transaction not found')).toBeVisible();
  await expect.poll(() => page.evaluate((key) => {
    const stored = localStorage.getItem(key);
    return stored ? JSON.parse(stored).length : 0;
  }, STORAGE_KEY)).toBe(0);

  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Recent' })).toHaveCount(0);
});

test('contracts that loaded appear in recently viewed, and failed ones do not', async ({ page }) => {
  await page.goto(`/1/${ADDRESS}`);
  await expect(page.getByText('Storage view unavailable')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible();

  await page.route(`**/api/slotscan/contracts/1/${ADDRESS}/storage-view?*`, async (route) => {
    await route.fulfill({
      json: {
        block_ref: { number: '0x7b', hash: `0x${'ab'.repeat(32)}` },
        contract: {
          address: ADDRESS,
          storage_address: ADDRESS,
          effective_code_address: ADDRESS,
          name: 'Vault',
          is_proxy: false,
          is_verified: true,
          layout_provenance: 'verified_source',
          layout_source_address: null,
        },
        layout_id: null,
        layout: { status: 'unavailable', variables: [], types: {} },
        values: { status: 'ok', items: [] },
      },
    });
  });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Recent' })).toHaveCount(0);

  await page.goto(`/1/${ADDRESS}`);
  await expect(page.getByRole('heading', { name: 'Vault' })).toBeVisible();
  await page.goto('/');

  const recent = page.locator('section').filter({
    has: page.getByRole('heading', { name: 'Recent' }),
  });
  const links = recent.getByRole('link');
  await expect(links).toHaveCount(1);
  await expect(links).toHaveAttribute('href', `/1/${ADDRESS}`);
  await expect(links).toContainText('Vault');
});
