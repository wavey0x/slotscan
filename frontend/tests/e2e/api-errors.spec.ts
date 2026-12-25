import { expect, test, type Page } from '@playwright/test';

const ADDRESS = '0x1234567890abcdef1234567890abcdef12345678';
const HASH = `0x${'ab'.repeat(32)}`;

async function failStorageView(page: Page, status: number, code: string) {
  let requests = 0;
  await page.route('**/storage-view?**', async (route) => {
    requests += 1;
    await route.fulfill({
      status,
      contentType: 'application/json',
      body: JSON.stringify({ detail: { error: `Failed with ${code}`, code } }),
    });
  });
  await page.goto(`/1/${ADDRESS}`);
  await expect(page.getByText(`Failed with ${code}`).first()).toBeVisible();
  // A retry would start about a second after the first failure.
  await page.waitForTimeout(1_500);
  return requests;
}

test('a definite answer is not asked for twice', async ({ page }) => {
  expect(await failStorageView(page, 404, 'NOT_CONTRACT')).toBe(1);
});

test('a failed upstream request is tried once more', async ({ page }) => {
  expect(await failStorageView(page, 502, 'RPC_ERROR')).toBe(2);
});

test('each page names what it shows in its title', async ({ page }) => {
  await page.route('**/api/slotscan/**', (route) => route.abort());
  await page.goto(`/1/${ADDRESS}`);
  await expect(page).toHaveTitle(/^0x1234\S+5678 · SlotScan$/);
  await page.goto(`/1/tx/${HASH}`);
  await expect(page).toHaveTitle(/^Tx 0xabab\S+abab · SlotScan$/);
  await page.goto('/1/compare');
  await expect(page).toHaveTitle('Compare layouts · SlotScan');
});
