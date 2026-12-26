import { expect, test } from '@playwright/test';

const PAGES = [
  {
    name: 'transaction',
    path: '/1/tx/0xc310a0affe2169d1f6feec1c63dbc7f7c62a887fa48795d327d4d2da2d6b111d',
    api: '/api/slotscan/tx/',
    ready: 'write-row',
  },
  {
    name: 'contract',
    path: '/1/0xa696a63cc78dffa1a63e9e50587c197387ff6c7e',
    api: '/api/slotscan/contracts/',
    ready: 'compact-value',
  },
];

for (const { name, path, api, ready } of PAGES) {
  test(`a ${name} page asks for its data with the HTML, and only once`, async ({ page }) => {
    const requests: string[] = [];
    page.on('request', (request) => {
      if (request.url().includes(api)) requests.push(request.url());
    });

    await page.goto(path);
    await expect(page.getByTestId(ready).first()).toBeAttached();

    const initiators = await page.evaluate((part) => (
      performance.getEntriesByType('resource')
        .filter((entry) => entry.name.includes(part))
        .map((entry) => (entry as PerformanceResourceTiming).initiatorType)
    ), api);
    expect(requests).toHaveLength(1);
    expect(initiators).toEqual(['link']);
  });
}
