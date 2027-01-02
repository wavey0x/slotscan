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

test('the nav marks inspecting or comparing on every page and fits a small phone', async ({ page }) => {
  await page.route('**/api/slotscan/**', (route) => route.abort());
  await page.setViewportSize({ width: 320, height: 640 });
  const current = page.getByRole('navigation', { name: 'Main' }).locator('[aria-current]');

  for (const [path, label] of [
    ['/', 'Inspect'],
    [`/1/${ADDRESS}`, 'Inspect'],
    [`/1/tx/0x${'12'.repeat(32)}`, 'Inspect'],
    ['/1/compare', 'Compare'],
  ]) {
    await page.goto(path);
    await expect(current).toHaveText([label]);
    expect(await page.evaluate(() => {
      const root = document.documentElement;
      return root.scrollWidth <= root.clientWidth;
    })).toBe(true);
  }

  const header = page.getByRole('banner');
  await header.getByRole('button', { name: 'Search' }).click();
  await expect(header.getByRole('textbox')).toBeFocused();
  await page.getByRole('link', { name: 'Inspect', exact: true }).click();
  await expect(page).toHaveURL('/');
  await expect(current).toHaveText(['Inspect']);
  await page.getByRole('link', { name: 'Compare', exact: true }).click();
  await expect(page.getByLabel('From', { exact: true })).toBeVisible();
  await expect(header.getByRole('textbox')).toHaveCount(0);
});

test('Inspect and Compare keep the header, title and entry form anchored', async ({ page }) => {
  // A full history needs a scrollbar. The blank comparison form does not.
  await page.addInitScript((key) => {
    localStorage.setItem(key, JSON.stringify(Array.from({ length: 10 }, (_, index) => ({
      chain: '1',
      kind: 'contract',
      value: '0x' + String(index).repeat(40),
      timestamp: Date.now() - index,
    }))));
  }, STORAGE_KEY);
  const anchors = () => page.locator('body > header a, body > header button, main h1, main form')
    .evaluateAll((nodes) => nodes.map((node) => {
      const { x, y, width } = node.getBoundingClientRect();
      return [x, y, width];
    }));
  const nav = page.getByRole('navigation', { name: 'Main' });
  for (const width of [320, 430, 1440]) {
    await page.setViewportSize({ width, height: 600 });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Recent' })).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const start = await anchors();
    await nav.getByRole('link', { name: 'Compare' }).click();
    const from = page.getByLabel('From', { exact: true });
    await expect(from).toBeVisible();
    await expect(from).not.toBeFocused();
    expect(await anchors()).toEqual(start);
    await nav.getByRole('link', { name: 'Inspect' }).click();
    await expect(page.getByRole('heading', { name: 'Recent' })).toBeVisible();
    expect(await anchors()).toEqual(start);
  }
});

test('the search shortcut uses the current page and respects typing and Escape', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByTestId('examples')).toBeVisible();
  await page.keyboard.press('/');
  await expect(page.getByRole('main').getByRole('textbox')).toBeFocused();
  await page.getByRole('link', { name: 'Compare', exact: true }).click();
  const from = page.getByLabel('From', { exact: true });
  await from.press('/');
  await expect(from).toHaveValue('/');

  const header = page.getByRole('banner');
  const search = header.getByRole('button', { name: 'Search', exact: true });
  const input = header.getByRole('textbox');
  await search.click();
  await expect(input).toBeFocused();
  await input.press('Escape');
  await expect(search).toBeFocused();
  await page.keyboard.press('/');
  await expect(input).toBeFocused();
  await input.fill(ADDRESS);
  await input.press('Enter');
  await expect(page).toHaveURL(`/1/${ADDRESS}`);
  await expect(input).toHaveCount(0);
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
  await expect(links).toHaveAccessibleName(/^Contract Vault/);

  // Clearing history leaves the examples open.
  const headings = page.getByRole('heading', { level: 2 });
  await expect(headings).toHaveText(['Recent', /^New here\?/]);
  await page.getByRole('button', { name: /^New here\?/ }).click();
  await page.getByRole('button', { name: 'Clear' }).click();
  await expect(headings).toHaveText([/^New here\?/]);
  await expect(page.getByTestId('examples').getByRole('link')).toHaveCount(4);
});
