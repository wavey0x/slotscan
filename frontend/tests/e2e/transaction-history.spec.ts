import { expect, Page, test } from '@playwright/test';
import type { GlobalStorageEventReferenceResponse } from '../../src/lib/types';

const SIMPLE_TX = '0x711899730951bad9b5b29d16c0ffd0be3a7aefcd96b9e1d376619f02bdd9c1d3';
const RESTORED_TX = '0x7fe79d06862f71a5809babfadac1c9a204b09dfbb8c40ac725d23b9bae2b7cac';
const REVERTED_WRITES_TX = '0x561dd631cb9eabc2ba595ca4410fd26ca3e6183d2b8ba4f55bbf4c4b9c742ae2';
const SOURCE_LAYOUT_TX = '0x3353c2009d984e15a2dd909d09f56f2833cfa99129fa834ea6eaf9349f14cd60';
const NESTED_STRUCT_MAPPING_TX = '0x8e37bdd5003c883a684cd6c944c5fac24cc7f29b15ef23c5f6d7adf41c222f82';
const LIDO_ADDRESS = '0xae7ab96520de3a18e5e111b5eaab095312d7fe84';
const TETHER_ADDRESS = '0xdac17f958d2ee523a2206206994597c13d831ec7';
const RESOLUTION_TX = `0x${'12'.repeat(32)}`;
const RESOLUTION_FROM = '0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
const RESOLUTION_TO = '0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';

function resolutionContract(overrides: Record<string, unknown>) {
  return {
    storage_address: '0x1111111111111111111111111111111111111111',
    name: null,
    is_proxy: false,
    is_verified: false,
    layout_provenance: null,
    layout_source_address: null,
    implementation_addresses: [],
    code_addresses: ['0x1111111111111111111111111111111111111111'],
    first_write_step: 1,
    last_write_step: 1,
    layout_available: false,
    resolution_status: 'resolved',
    resolution: { resolved: 0, total: 1 },
    counts: {
      slots_written: 1,
      sstore_events: 1,
      net_changed_slots: 1,
      restored_slots: 0,
      reverted_only_slots: 0,
      noop_only_slots: 0,
      reverted_writes: 0,
      noop_writes: 0,
    },
    errors: [],
    slots: [] as any[],
    ...overrides,
  };
}

function resolutionResponse(contracts: ReturnType<typeof resolutionContract>[]) {
  return {
    chain_id: 1,
    tx_hash: RESOLUTION_TX,
    block_number: 1,
    status: 'success',
    from_address: RESOLUTION_FROM,
    to_address: RESOLUTION_TO,
    created_contract: null,
    capabilities: {
      write_history_complete: true,
      values_complete: true,
      rollback_classification_complete: true,
      execution_order_available: true,
      final_state_values_available: true,
      state_reconciliation_complete: true,
      address_attribution_complete: true,
      code_attribution_complete: true,
    },
    summary: {
      storage_owners: contracts.length,
      slots_written: contracts.length,
      sstore_events: contracts.length,
      net_changed_slots: contracts.length,
      restored_slots: 0,
      reverted_only_slots: 0,
      noop_only_slots: 0,
      reverted_writes: 0,
      noop_writes: 0,
      resolved_slots: 0,
    },
    contracts,
    global_order: [] as GlobalStorageEventReferenceResponse[],
    is_complete: true,
    trace_unavailable: false,
    degraded_reason: null as 'trace_limit' | 'tracer_unavailable' | null,
  };
}

/** Serve a report whose summary and order follow from its contracts. */
async function openReport(
  page: Page,
  contracts: ReturnType<typeof resolutionContract>[],
  query = '',
) {
  const response = resolutionResponse(contracts);
  const slots = contracts.flatMap((contract) => contract.slots);
  response.global_order = contracts.flatMap((contract) => contract.slots.flatMap(
    (slot) => slot.changes.map((change: { step: number }, index: number) => ({
      ordinal: 0,
      step: change.step,
      storage_address: contract.storage_address,
      slot: slot.slot,
      event_index: index,
    })),
  ));
  response.summary.slots_written = slots.length;
  response.summary.sstore_events = response.global_order.length;
  await page.route(`**/api/slotscan/tx/1/${RESOLUTION_TX}*`, async (route) => {
    await route.fulfill({ json: response });
  });
  await page.goto(`/1/tx/${RESOLUTION_TX}${query}`);
}

function namedContract(name: string, byte: string, slots: unknown[]) {
  const address = `0x${byte.repeat(20)}`;
  return resolutionContract({
    storage_address: address,
    code_addresses: [address],
    name,
    is_verified: true,
    layout_available: true,
    slots,
  });
}

function scalar(variable: string, slot: number, step: number, before: unknown, after: unknown) {
  return configScalarSlot({
    slot,
    variable,
    typeLabel: typeof before === 'boolean' ? 'bool' : 'uint256',
    beforeValue: before as string,
    afterValue: after as string,
    beforeEncoded: `0x${'00'.repeat(31)}01`,
    afterEncoded: `0x${'00'.repeat(31)}02`,
    step,
  });
}

async function pageOverflow(page: Page) {
  return page.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('body *'))
    .filter((element) => element.getBoundingClientRect().right > window.innerWidth + 1)
    .map((element) => `${element.tagName.toLowerCase()}.${element.className}`)
    .slice(0, 10));
}

const writeRow = (page: Page, text: string) => page.getByTestId('write-row').filter({ hasText: text });
const FILTER = 'Contract, variable, address or slot';

test('network failures retry once automatically and then offer a manual retry', async ({ page }) => {
  const response = resolutionResponse([resolutionContract({})]);
  let attempts = 0;
  await page.route(`**/api/slotscan/tx/1/${RESOLUTION_TX}*`, async (route) => {
    attempts += 1;
    if (attempts <= 2) {
      await route.abort('connectionfailed');
      return;
    }
    await route.fulfill({ json: response });
  });

  await page.goto(`/1/tx/${RESOLUTION_TX}`);

  await expect(page.getByText('Transaction request failed')).toBeVisible();
  await expect(page.getByText('Unable to reach the SlotScan API')).toBeVisible();
  await expect.poll(() => attempts).toBe(2);

  await page.getByRole('button', { name: 'Retry' }).click();

  await expect(page.getByTestId('transaction-report')).toBeVisible();
  await expect.poll(() => attempts).toBe(3);
});

test('incomplete effective-code attribution explains the raw-slot fallback', async ({ page }) => {
  const response = resolutionResponse([
    resolutionContract({
      code_addresses: [],
      layout_available: false,
    }),
  ]);
  response.capabilities.code_attribution_complete = false;
  response.is_complete = false;
  await page.route(`**/api/slotscan/tx/1/${RESOLUTION_TX}*`, async (route) => {
    await route.fulfill({ json: response });
  });

  await page.goto(`/1/tx/${RESOLUTION_TX}`);
  await page.getByText(/Data quality/).click();

  await expect(
    page.getByText(
      'Effective code attribution is unavailable; raw slots are shown.',
      { exact: true },
    ),
  ).toBeVisible();
});

test('trace limits preserve net changes and explain the degraded evidence', async ({ page }) => {
  const response = resolutionResponse([
    resolutionContract({
      code_addresses: [],
      resolution_status: 'not_resolved',
    }),
  ]);
  response.degraded_reason = 'trace_limit';
  response.capabilities.write_history_complete = false;
  response.capabilities.execution_order_available = false;
  response.capabilities.code_attribution_complete = false;
  response.is_complete = false;
  await page.route(`**/api/slotscan/tx/1/${RESOLUTION_TX}*`, async (route) => {
    await route.fulfill({ json: response });
  });

  await page.goto(`/1/tx/${RESOLUTION_TX}`);
  await page.getByText(/Data quality/).click();

  await expect(
    page.getByText(
      'Execution history exceeded a safety limit; proven net storage changes are shown.',
      { exact: true },
    ),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'In order' })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'By contract' })).toHaveAttribute('aria-pressed', 'true');
  await expect(
    page.getByText('Name and layout lookup did not finish, showing raw slots.'),
  ).toBeVisible();
});

function structuredValueSlot() {
  const before = {
    value_encoded: `0x${'00'.repeat(32)}`,
    value_decoded: {
      duration: '157680000',
      amount: '9999999999999999960000000',
      claimed: '0',
    },
  };
  const after = {
    value_encoded: `0x${'01'.repeat(32)}`,
    value_decoded: {
      duration: '157680000',
      amount: '9999999999999999960000000',
      claimed: '2000000000000000000',
    },
  };

  return {
    slot: `0x${'6d'.repeat(32)}`,
    slot_decimal: '49344',
    is_static_slot: false,
    provenance: 'trace',
    confidence: 'exact',
    namespace: 'persistent',
    net_changed: true,
    classification: 'net_changed',
    first_write_step: 1044,
    last_write_step: 1044,
    event_count: 1,
    state_values_known: true,
    variable_name: 'userVests',
    variable_path: 'userVests[0x12340000000000000000000000000000000000e8]',
    resolved_paths: [],
    type_label: 'Vest',
    params: [{ type: 'address', value: '0x12340000000000000000000000000000000000e8', label: null }],
    mapping_base_slot: 6,
    is_mapping: true,
    is_dynamic_array: false,
    array_index: null,
    encoding: 'mapping',
    value_type: 'Vest',
    before,
    after,
    packed_fields: ([
      ['duration', 'uint64', 0, 8],
      ['amount', 'uint128', 8, 16],
      ['claimed', 'uint64', 24, 8],
    ] as const).map(([name, type_label, offset, size]) => ({
      name,
      type_label,
      offset,
      size,
      before: { value_decoded: before.value_decoded[name] },
      after: { value_decoded: after.value_decoded[name] },
    })),
    struct_field: null,
    struct_definition: {
      name: 'Vest',
      members: [
        { name: 'duration', type_label: 'uint64', slot_offset: 0, byte_offset: 0, size: 8 },
        { name: 'amount', type_label: 'uint128', slot_offset: 0, byte_offset: 8, size: 16 },
        { name: 'claimed', type_label: 'uint64', slot_offset: 0, byte_offset: 24, size: 8 },
      ],
    },
    changes: [{
      before,
      after,
      pc: 1,
      step: 1044,
      effect: 'applied',
      storage_address: '0x6666666666666666666666666666666666666666',
      code_address: '0x6666666666666666666666666666666666666666',
      changed_value: true,
      frame_outcome: 'applied',
      frame_id: 1,
      depth: 1,
      opcode: 'SSTORE',
      namespace: 'persistent',
    }],
  };
}

function configStructSlot({
  slot,
  member,
  typeLabel,
  beforeValue,
  afterValue,
  beforeEncoded,
  afterEncoded,
  step,
}: {
  slot: number;
  member: string;
  typeLabel: string;
  beforeValue: unknown;
  afterValue: unknown;
  beforeEncoded: string;
  afterEncoded: string;
  step: number;
}) {
  const before = { value_encoded: beforeEncoded, value_decoded: { [member]: beforeValue } };
  const after = { value_encoded: afterEncoded, value_decoded: { [member]: afterValue } };
  const changed = beforeEncoded !== afterEncoded;

  return {
    slot: `0x${slot.toString(16).padStart(64, '0')}`,
    slot_decimal: slot.toString(),
    is_static_slot: true,
    provenance: 'compiler_layout',
    confidence: 'exact',
    namespace: 'persistent',
    net_changed: changed,
    classification: changed ? 'net_changed' : 'noop_only',
    first_write_step: step,
    last_write_step: step,
    event_count: 1,
    state_values_known: true,
    variable_name: '_defaultConfigData',
    variable_path: '_defaultConfigData',
    resolved_paths: [],
    type_label: 'ConfigData',
    params: null,
    mapping_base_slot: null,
    is_mapping: false,
    is_dynamic_array: false,
    array_index: null,
    encoding: 'inplace',
    value_type: null,
    before,
    after,
    packed_fields: [{
      name: member,
      type_label: typeLabel,
      offset: 0,
      size: 32,
      before: { value_decoded: beforeValue },
      after: { value_decoded: afterValue },
    }],
    struct_field: null,
    struct_definition: {
      name: 'ConfigData',
      members: [{ name: member, type_label: typeLabel, slot_offset: slot - 6, byte_offset: 0, size: 32 }],
    },
    changes: [{
      before,
      after,
      pc: 1,
      step,
      effect: changed ? 'applied' : 'noop',
      storage_address: '0x6666666666666666666666666666666666666666',
      code_address: '0x6666666666666666666666666666666666666666',
      changed_value: changed,
      frame_outcome: 'applied',
      frame_id: 1,
      depth: 1,
      opcode: 'SSTORE',
      namespace: 'persistent',
    }],
  };
}

function configScalarSlot({
  slot,
  variable,
  typeLabel,
  beforeValue,
  afterValue,
  beforeEncoded,
  afterEncoded,
  step,
}: {
  slot: number;
  variable: string;
  typeLabel: string;
  beforeValue: unknown;
  afterValue: unknown;
  beforeEncoded: string;
  afterEncoded: string;
  step: number;
}) {
  const base = configStructSlot({
    slot,
    member: variable,
    typeLabel,
    beforeValue,
    afterValue,
    beforeEncoded,
    afterEncoded,
    step,
  });
  const before = { value_encoded: beforeEncoded, value_decoded: beforeValue };
  const after = { value_encoded: afterEncoded, value_decoded: afterValue };

  return {
    ...base,
    variable_name: variable,
    variable_path: variable,
    type_label: typeLabel,
    before,
    after,
    packed_fields: null,
    struct_definition: null,
    changes: base.changes.map((change) => ({ ...change, before, after })),
  };
}

function packedStructSlot() {
  const base = configStructSlot({
    slot: 10,
    member: 'anchor',
    typeLabel: 'uint128',
    beforeValue: '1',
    afterValue: '2',
    beforeEncoded: `0x${'00'.repeat(31)}01`,
    afterEncoded: `0x${'00'.repeat(31)}02`,
    step: 1500,
  });
  const before = {
    ...base.before,
    value_decoded: {
      rounded: '1234500000000000',
      anchor: '1',
    },
  };
  const after = {
    ...base.after,
    value_decoded: {
      rounded: '1234599999999999',
      anchor: '2',
    },
  };

  return {
    ...base,
    variable_name: 'packedData',
    variable_path: 'packedData',
    before,
    after,
    packed_fields: [
      {
        name: 'rounded',
        type_label: 'uint128',
        offset: 0,
        size: 16,
        before: { value_decoded: before.value_decoded.rounded },
        after: { value_decoded: after.value_decoded.rounded },
      },
      {
        name: 'anchor',
        type_label: 'uint128',
        offset: 16,
        size: 16,
        before: { value_decoded: before.value_decoded.anchor },
        after: { value_decoded: after.value_decoded.anchor },
      },
    ],
    struct_definition: {
      name: 'PackedData',
      members: [
        { name: 'rounded', type_label: 'uint128', slot_offset: 0, byte_offset: 0, size: 16 },
        { name: 'anchor', type_label: 'uint128', slot_offset: 0, byte_offset: 16, size: 16 },
      ],
    },
    changes: base.changes.map((change) => ({ ...change, before, after })),
  };
}

function packedMappingStructSlot({ index, changeBoth = false }: { index: number; changeBoth?: boolean }) {
  const step = 1600 + index;
  const base = configStructSlot({
    slot: index,
    member: 'processed',
    typeLabel: 'bool',
    beforeValue: false,
    afterValue: true,
    beforeEncoded: `0x${'00'.repeat(32)}`,
    afterEncoded: `0x${'00'.repeat(31)}01`,
    step,
  });
  const before = {
    ...base.before,
    value_decoded: { processed: false, quorum: 3 },
  };
  const after = {
    ...base.after,
    value_decoded: { processed: true, quorum: changeBoth ? 4 : 3 },
  };
  const slotByte = (0x9d + index).toString(16);

  return {
    ...base,
    slot: `0x${slotByte.repeat(32)}`,
    slot_decimal: null,
    is_static_slot: false,
    provenance: 'trace',
    variable_name: 'proposalData',
    variable_path: `proposalData[${index}]`,
    type_label: 'packed',
    params: [{ type: 'uint256', value: String(index), label: null }],
    mapping_base_slot: 4,
    is_mapping: true,
    encoding: 'mapping',
    value_type: 'packed',
    before,
    after,
    packed_fields: [
      {
        ...base.packed_fields[0],
        size: 1,
        before: { value_decoded: false },
        after: { value_decoded: true },
      },
      {
        name: 'quorum',
        type_label: 'uint16',
        offset: 1,
        size: 2,
        before: { value_decoded: 3 },
        after: { value_decoded: changeBoth ? 4 : 3 },
      },
    ],
    struct_field: null,
    struct_definition: {
      name: 'ProposalData',
      members: [
        { ...base.struct_definition.members[0], size: 1 },
        { name: 'quorum', type_label: 'uint16', slot_offset: 0, byte_offset: 1, size: 2 },
      ],
    },
    changes: base.changes.map((change) => ({ ...change, before, after })),
  };
}

function packedDynamicArrayStructSlot({
  index,
  changeBoth = false,
}: {
  index: number;
  changeBoth?: boolean;
}) {
  return {
    ...packedMappingStructSlot({ index, changeBoth }),
    type_label: 'struct ProposalData[]',
    params: null,
    mapping_base_slot: null,
    is_mapping: false,
    is_dynamic_array: true,
    array_index: index,
    encoding: 'dynamic_array',
  };
}

function nestedPackedNoopSlot() {
  const base = packedMappingStructSlot({ index: 23, changeBoth: true });
  const stash = '0x2F2A43a5Bf50fb973F7a32444Cbd4fa64D0dc517';
  const before = {
    ...base.before,
    value_decoded: { stash, shutdown: false },
  };
  const after = {
    ...base.after,
    value_decoded: { stash, shutdown: false },
  };

  return {
    ...base,
    variable_name: 'poolInfo',
    variable_path: 'poolInfo[570][+4]',
    type_label: 'struct PoolInfo[]',
    value_type: 'packed',
    before,
    after,
    packed_fields: [
      {
        name: 'stash',
        type_label: 'address',
        offset: 0,
        size: 20,
        before: { value_decoded: stash },
        after: { value_decoded: stash },
      },
      {
        name: 'shutdown',
        type_label: 'bool',
        offset: 20,
        size: 1,
        before: { value_decoded: false },
        after: { value_decoded: false },
      },
    ],
    struct_definition: {
      name: 'PoolInfo',
      members: [
        { name: 'stash', type_label: 'address', slot_offset: 4, byte_offset: 0, size: 20 },
        { name: 'shutdown', type_label: 'bool', slot_offset: 4, byte_offset: 20, size: 1 },
      ],
    },
    changes: base.changes.map((change) => ({
      ...change,
      before,
      after,
      effect: 'noop',
      changed_value: false,
    })),
  };
}

test('home search accepts a transaction hash and opens its writes in order', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('textbox', { name: 'Contract address or transaction hash' }).fill(SIMPLE_TX);
  await page.getByRole('button', { name: 'Inspect' }).click();

  await expect(page).toHaveURL(`/1/tx/${SIMPLE_TX}`);
  await expect(page.getByRole('heading', { name: '0x71189973…bdd9c1d3' })).toBeVisible();
  await expect(page.getByTestId('transaction-summary')).toHaveText('2 writes to 2 slots in 1 contract');
  for (const label of ['Block', 'From', 'To']) {
    await expect(page.getByText(label, { exact: true }).first()).toBeVisible();
  }
  await expect(page.getByRole('button', { name: 'In order' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('button', { name: 'Decoded' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('link', { name: 'Etherscan' })).toHaveAttribute(
    'href',
    `https://etherscan.io/tx/${SIMPLE_TX}`,
  );
  await expect(page.getByTestId('write-row')).toHaveCount(2);
  const contract = page.getByTestId('write-group').getByTestId('contract-name')
    .filter({ hasText: 'TetherToken', visible: true });
  await expect(contract).toHaveAttribute('href', `/1/${TETHER_ADDRESS}`);
  await contract.hover();
  await expect(page.getByRole('dialog').getByRole('link', { name: TETHER_ADDRESS })).toHaveAttribute(
    'href',
    `https://etherscan.io/address/${TETHER_ADDRESS}`,
  );
});

test('home reveals transaction and contract examples on demand', async ({ page }) => {
  await page.route('**/api/slotscan/**', (route) => route.abort());
  await page.setViewportSize({ width: 320, height: 640 });
  await page.goto('/');

  const examples = page.getByTestId('examples');
  const toggle = examples.getByRole('button', { name: 'New here? Explore real transactions and contracts' });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(examples.getByRole('link')).toHaveCount(0);

  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(examples.getByRole('link')).toHaveCount(4);
  await expect(examples.getByRole('link', { name: /^Transaction/ })).toHaveCount(2);
  await expect(examples.getByRole('link', { name: /^Contract USDT/ })).toHaveAttribute('href', `/1/${TETHER_ADDRESS}`);
  expect(await page.evaluate(() => {
    const root = document.documentElement;
    return root.scrollWidth <= root.clientWidth;
  })).toBe(true);

  await toggle.press('Space');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(examples.getByRole('link')).toHaveCount(0);
  await toggle.press('Enter');
  await examples.getByRole('link', { name: /vesting escrows/ }).click();
  await expect(page).toHaveURL(`/1/tx/${NESTED_STRUCT_MAPPING_TX}`);
});

test('view switch shimmers the retained rows during deferred rendering', async ({ page }) => {
  await openReport(page, [namedContract('DeferredViewContract', '66', [structuredValueSlot()])]);
  const results = page.getByTestId('transaction-results');
  await expect(results).toHaveAttribute('aria-busy', 'false');
  await expect(results.getByTestId('write-row')).toBeVisible();

  await results.evaluate((element) => {
    const documentElement = document.documentElement;
    const capturePendingState = () => {
      if (element.getAttribute('aria-busy') !== 'true') return;
      documentElement.dataset.pendingViewStatus = (
        element.parentElement?.querySelector('[data-testid="view-loading-status"]')
          ?.textContent?.trim() ?? ''
      );
      documentElement.dataset.pendingViewRetained = String(
        Boolean(element.querySelector('[data-testid="write-row"]')),
      );
      documentElement.dataset.pendingViewGlimmer = String(
        Boolean(element.parentElement?.querySelector('[data-testid="view-loading-glimmer"]')),
      );
      if (!documentElement.dataset.pendingViewFrameScheduled) {
        documentElement.dataset.pendingViewFrameScheduled = 'true';
        requestAnimationFrame(() => {
          documentElement.dataset.pendingViewHeldForFrame = String(
            element.getAttribute('aria-busy') === 'true',
          );
        });
      }
    };
    new MutationObserver(capturePendingState).observe(element, {
      attributes: true,
      childList: true,
      subtree: true,
    });
  });

  await page.getByRole('button', { name: 'By contract' }).click();

  await expect(page.getByRole('columnheader', { name: 'Writes' })).toBeVisible();
  await expect(results).toHaveAttribute('aria-busy', 'false');
  await expect(page).toHaveURL(/view=contract/);
  await expect(page.getByTestId('view-loading-status')).toHaveCount(0);
  await expect(page.getByTestId('view-loading-glimmer')).toHaveCount(0);
  const pending = (key: string) => page.evaluate((name) => document.documentElement.dataset[name], key);
  await expect.poll(() => pending('pendingViewStatus')).toBe('Loading by contract view');
  await expect.poll(() => pending('pendingViewRetained')).toBe('true');
  await expect.poll(() => pending('pendingViewGlimmer')).toBe('true');
  await expect.poll(() => pending('pendingViewHeldForFrame')).toBe('true');
});

test('writes follow execution order, and one contract in a row forms a run', async ({ page }) => {
  const repeated = scalar('total', 1, 10, '1', '2');
  repeated.changes = [
    repeated.changes[0],
    { ...repeated.changes[0], step: 40 },
  ];
  await openReport(page, [
    namedContract('Vault', '66', [repeated, scalar('fee', 2, 20, '5', '6')]),
    namedContract('Token', '77', [scalar('supply', 1, 30, '7', '8')]),
  ]);

  await expect(page.getByTestId('transaction-summary')).toHaveText('4 writes to 3 slots in 2 contracts');
  const rows = page.getByTestId('write-row');
  await expect(rows).toHaveCount(4);
  await expect(rows.getByTestId('write-variable')).toHaveText(['total', 'fee', 'supply', 'total']);
  await expect(rows.getByRole('button')).toHaveText(['1', '2', '3', '4']);
  await expect(rows.getByTestId('write-count')).toHaveText(['1/2', '', '', '2/2']);
  await expect(page.getByTestId('write-group')).toHaveCount(3);

  await page.getByRole('button', { name: 'By contract' }).click();
  await expect(page.getByTestId('write-group')).toHaveCount(2);
  await expect(rows.getByTestId('write-variable')).toHaveText(['total', 'fee', 'supply']);
  await expect(rows.getByRole('button')).toHaveText(['1', '2', '3']);
  await expect(rows.getByTestId('write-count')).toHaveText(['×2', '', '']);
});

test('addresses of contracts in the transaction read as their names', async ({ page }) => {
  const mapping = (slot: number, step: number, address: string) => ({
    ...scalar('balance_of', slot, step, '0', '5'),
    variable_path: `balance_of[${address}]`,
    is_mapping: true,
  });
  const owner = configScalarSlot({
    slot: 9,
    variable: 'owner',
    typeLabel: 'address',
    beforeValue: `0x${'00'.repeat(20)}`,
    afterValue: `0x${'66'.repeat(20)}`,
    beforeEncoded: `0x${'00'.repeat(32)}`,
    afterEncoded: `0x${'00'.repeat(12)}${'66'.repeat(20)}`,
    step: 4,
  });
  await openReport(page, [
    namedContract('Vault', '66', [
      mapping(1, 1, `0x${'77'.repeat(20)}`),
      mapping(2, 2, `0x${'88'.repeat(20)}`),
      mapping(3, 3, `0x${'99'.repeat(20)}`),
    ]),
    namedContract('Escrow', '77', [owner]),
    namedContract('Escrow', '88', [{ ...scalar('ready', 1, 5, false, true) }]),
  ]);

  const rows = page.getByTestId('write-row');
  await expect(rows.nth(0).getByTestId('write-variable')).toHaveText('balance_of[Escrow·7777]');
  await expect(rows.nth(1).getByTestId('write-variable')).toHaveText('balance_of[Escrow·8888]');
  await expect(rows.nth(2).getByTestId('write-variable')).toHaveText('balance_of[0x9999…9999]');
  await expect(rows.nth(3).getByTestId('value-before')).toHaveText('0x0');
  await expect(rows.nth(3).getByTestId('value-after')).toHaveText('Vault');
  // A run of one line has no room for its address, so shared names stay apart.
  await expect(rows.nth(4).getByTestId('contract-name')).toHaveText('Escrow·8888');
});

test('a contract link opens that contract in the grouped view', async ({ page }) => {
  const contracts = ['66', '77', '88'].map((byte, index) => namedContract(
    `Contract${byte}`,
    byte,
    Array.from({ length: 30 }, (_, slot) => scalar(`value${slot}`, slot, index * 100 + slot, '1', '2')),
  ));
  await openReport(page, contracts, `?focus=0x${'88'.repeat(20)}`);

  await expect(page.getByRole('button', { name: 'By contract' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator(`#owner-${'88'.repeat(20)}`)).toBeInViewport();
});

test('a long report shows its first rows, then every row, in one view', async ({ page }) => {
  // Two writes to each slot tell the views apart by their row counts.
  const slots = Array.from({ length: 100 }, (_, slot) => {
    const value = scalar(`value${slot}`, slot, slot, '1', '2');
    return { ...value, changes: [value.changes[0], { ...value.changes[0], step: 100 + slot }] };
  });
  await page.addInitScript(() => {
    const seen: number[] = [];
    Object.assign(window, { seenRowCounts: seen });
    new MutationObserver(() => {
      const count = document.querySelectorAll('[data-testid="write-row"]').length;
      if (count && count !== seen.at(-1)) seen.push(count);
    }).observe(document, { childList: true, subtree: true });
  });
  await openReport(page, [namedContract('Vault', '66', slots)]);

  await expect(page.getByTestId('write-row')).toHaveCount(200);
  await expect(page.getByTestId('write-row').getByRole('button')).toHaveText(
    Array.from({ length: 200 }, (_, index) => String(index + 1)),
  );
  // Never the 100 rows of the grouped view.
  expect(await page.evaluate(() => (window as any).seenRowCounts)).toEqual([60, 200]);
});

test('going back to a long report returns to the same place', async ({ page }) => {
  await openReport(page, [
    namedContract('Vault', '66', Array.from({ length: 150 }, (_, slot) => scalar(`value${slot}`, slot, slot, '1', '2'))),
    namedContract('Token', '77', [scalar('supply', 1, 900, '7', '8')]),
  ]);
  const token = page.getByRole('link', { name: 'Token' }).last();
  await token.scrollIntoViewIfNeeded();
  const position = await page.evaluate(() => window.scrollY);
  expect(position).toBeGreaterThan(1_000);

  await token.click();
  await expect(page).toHaveURL(new RegExp(`/1/0x${'77'.repeat(20)}$`));
  await expect(page.getByTestId('transaction-report')).toHaveCount(0);
  await page.goBack();

  await expect(token).toBeInViewport();
  expect(Math.abs(await page.evaluate(() => window.scrollY) - position)).toBeLessThan(5);
});

test('unnamed contracts distinguish layout, source, and raw-slot states', async ({ page }) => {
  const slot = { ...scalar('value', 3, 1, '1', '2'), variable_name: null, variable_path: null };
  const contract = (byte: string, overrides: Record<string, unknown>) => resolutionContract({
    storage_address: `0x${byte.repeat(20)}`,
    code_addresses: [`0x${byte.repeat(20)}`],
    slots: [slot],
    ...overrides,
  });
  await openReport(page, [
    contract('11', { layout_available: true }),
    contract('22', { resolution_status: 'no_verified_source' }),
    contract('33', { is_verified: true }),
    contract('44', { is_verified: true, name: 'NamedWithoutLayout' }),
  ]);

  const group = (name: string) => page.getByTestId('write-group').filter({
    has: page.getByTestId('contract-name').filter({ hasText: name }),
  });
  await expect(group('0x1111…1111').getByTestId('contract-note')).toHaveText('Contract name unavailable.');
  await expect(group('0x2222…2222').getByTestId('contract-note')).toHaveText('No verified source, showing raw slots.');
  await expect(group('0x3333…3333').getByTestId('contract-note')).toHaveText('Layout unavailable, showing raw slots.');
  await expect(group('NamedWithoutLayout').getByTestId('contract-note')).toHaveText('Layout unavailable, showing raw slots.');
  await expect(group('0x2222…2222').getByTestId('write-variable')).toHaveText('slot 3');
});

test('transaction histories disclose proven equivalent layout sources', async ({ page }) => {
  await openReport(page, [resolutionContract({
    layout_available: true,
    layout_provenance: 'bytecode_equivalent',
    layout_source_address: '0x5555555555555555555555555555555555555555',
    slots: [scalar('value', 1, 1, '1', '2')],
  })]);

  await expect(page.getByText(/Layout from verified bytecode-equivalent/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Copy layout source address' })).toBeVisible();
});

test('one changed packed member takes one line and keeps its history in the detail', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  const slot = structuredValueSlot();
  slot.changes = [
    slot.changes[0],
    { ...slot.changes[0], step: slot.changes[0].step + 1 },
  ];
  await openReport(page, [namedContract('VestManager', '66', [slot])], '?view=contract');

  const row = page.getByTestId('write-row');
  await expect(row).toHaveCount(1);
  await expect(page.getByTestId('write-row-field')).toHaveCount(0);
  await expect(row.getByTestId('write-variable')).toHaveText('userVests[0x1234…00e8].claimed');
  await expect(row.getByTestId('value-before')).toHaveText('0');
  await expect(row.getByTestId('value-after')).toHaveText('2000000000000000000', { useInnerText: true });
  await row.getByTestId('value-after').getByTestId('compact-value').hover();
  await page.getByRole('dialog').getByRole('button', { name: 'Copy new value' }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('2000000000000000000');

  await row.getByRole('button', { name: 'Show details for write 1' }).click();
  const detail = page.getByTestId('slot-detail');
  await expect(detail.getByTestId('full-storage-path')).toContainText(
    'userVests[0x12340000000000000000000000000000000000e8',
    { useInnerText: true },
  );
  await expect(detail).toContainText('uint64');
  const writes = detail.getByTestId('slot-write');
  await expect(writes).toHaveCount(2);
  await expect(writes.first()).toContainText('claimed');
  await expect(writes.first().getByTestId('value-difference')).toHaveText(/^\+\s*2000000000000000000$/, { useInnerText: true });
  await expect(writes.first().getByTitle('Trace step 1044')).toHaveText('1');
  await expect(detail.getByTestId('byte-word')).toHaveCount(2);
  await detail.getByRole('button', { name: 'Copy new word' }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(`0x${'01'.repeat(32)}`);

  await row.getByRole('button', { name: 'Hide details for write 1' }).click();
  await expect(detail).toHaveCount(0);
});

test('packed words name each occupant without inventing a parent', async ({ page }) => {
  const field = (name: string, typeLabel: string, offset: number, before: unknown, after: unknown) => ({
    name,
    type_label: typeLabel,
    offset,
    size: 4,
    before: { value_decoded: before },
    after: { value_decoded: after },
  });
  const packed = (overrides: Record<string, unknown>, fields: ReturnType<typeof field>[]) => {
    const base = packedStructSlot();
    const side = (key: 'before' | 'after') => ({
      ...base[key],
      value_decoded: Object.fromEntries(fields.map((item) => [item.name, item[key].value_decoded])),
    });
    return {
      ...base,
      struct_definition: null,
      ...overrides,
      before: side('before'),
      after: side('after'),
      packed_fields: fields,
      changes: base.changes.map((change) => ({
        ...change,
        before: side('before'),
        after: side('after'),
      })),
    };
  };
  const shared = packed({ slot: `0x${'0'.repeat(63)}1`, variable_name: 'paused', variable_path: null }, [
    field('paused', 'bool', 0, false, true),
    field('owner', 'address', 1, null, '0x1111111111111111111111111111111111111111'),
  ]);
  shared.changes = [
    shared.changes[0],
    { ...shared.changes[0], step: shared.changes[0].step + 1, frame_outcome: 'reverted' },
  ];
  const array = packed({
    slot: `0x${'0'.repeat(63)}2`,
    variable_name: 'rates',
    variable_path: 'rates',
    type_label: 'uint32[4]',
  }, [
    field('[0]', 'uint32', 0, 1, 2),
    field('[1]', 'uint32', 4, 3, 4),
  ]);
  await openReport(page, [namedContract('PackedWords', '66', [shared, array])], '?view=contract');

  const variables = page.getByTestId('write-variable');
  await expect(variables).toHaveText(['paused', 'owner', 'rates[0]', 'rates[1]']);
  await expect(page.getByTestId('write-row').first()).toContainText('1 reverted');
  await expect(page.getByTestId('write-row-field').first().getByTestId('value-before')).toHaveText('unknown');

  await page.getByRole('button', { name: 'Hex' }).click();
  await expect(variables).toHaveText([/^paused, owner/, /^rates/]);

  await page.getByRole('button', { name: 'Decoded' }).click();
  await page.getByRole('button', { name: 'In order' }).click();
  await expect(page.getByTestId('write-row')).toHaveCount(3);
  await expect(page.getByTestId('write-row').getByText('reverted', { exact: true })).toHaveCount(1);
});

test('values that shorten to the same text still show that they moved', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openReport(page, [namedContract('PackedValues', '66', [packedStructSlot()])]);

  const rounded = writeRow(page, 'packedData.rounded');
  await expect(rounded.getByTestId('value-before')).toHaveText('1.2345e15', { useInnerText: true });
  await expect(rounded.getByTestId('value-after')).toContainText('1.2345e15');
  await expect(rounded.getByTestId('hidden-difference')).toHaveText('+99999999999');
  await expect(rounded.getByTestId('value-arrow')).toBeVisible();
  await expect(page.getByTestId('write-row-field')).toContainText('packedData.anchor');

  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(rounded.getByTestId('value-before')).toHaveText('1234500000000000', { useInnerText: true });
  await expect(rounded.getByTestId('value-after')).toHaveText('1234599999999999', { useInnerText: true });
  await expect(rounded.getByTestId('hidden-difference')).toBeHidden();
});

test('a named value that held still does not pass for a change', async ({ page }) => {
  const slot = scalar('underlying', 1, 1, '7', '7');
  await openReport(page, [namedContract('EToken', '66', [slot])]);

  const row = page.getByTestId('write-row');
  await expect(row.getByTestId('value-before')).toHaveText('7');
  await expect(row.getByTestId('value-after')).toHaveText('other bytes changed');
  await expect(row.getByTestId('value-unchanged')).toHaveCount(0);
  await expect(row.getByTestId('value-arrow')).toHaveCount(0);
});

test('a packed word rewritten as it was takes one quiet line', async ({ page }) => {
  await openReport(page, [namedContract('TokenizedStrategy', '66', [nestedPackedNoopSlot()])]);

  const row = page.getByTestId('write-row');
  await expect(row.getByTestId('write-variable')).toContainText('poolInfo[570]');
  await expect(row.getByTestId('write-variable')).toContainText('packed');
  await expect(row.getByTestId('write-variable')).not.toContainText('[+4]');
  await expect(row.getByTestId('value-before')).toHaveText('');
  await expect(row.getByTestId('value-unchanged')).toHaveAccessibleName('No change');
  await expect(row.getByTestId('value-arrow')).toHaveCount(0);
  await expect(page.getByTestId('write-row-field')).toHaveCount(0);

  // A phone needs no second line for it, but still says so to a screen reader.
  const height = async () => (await row.boundingBox())?.height;
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await height()).toBeLessThan(32);
  await expect(row.getByRole('img', { name: 'No change' })).toHaveCount(1);
  await page.setViewportSize({ width: 1280, height: 800 });

  await page.getByRole('button', { name: 'Hex' }).click();
  await expect(row.getByTestId('value-before')).toContainText('0x');
  await expect(row.getByTestId('value-unchanged')).toHaveAccessibleName('No change');
});

test('numbers show every digit where they fit and the short form where they do not', async ({ page }) => {
  const before = '19568124398774981141467060';
  const after = '215249368386524792561737663';
  const max = ((BigInt(1) << BigInt(256)) - BigInt(1)).toString();
  await page.setViewportSize({ width: 1280, height: 800 });
  await openReport(page, [namedContract('EToken', '66', [
    scalar('balance', 1, 1, before, after),
    scalar('debt', 2, 2, `1${'0'.repeat(29)}`, `1${'0'.repeat(30)}`),
    scalar('allowance', 3, 3, '0', max),
  ])]);
  const values = (name: string) => writeRow(page, name).getByTestId('compact-value');
  const shown = { useInnerText: true };

  await expect(values('balance')).toHaveText([before, after], shown);
  await expect(values('debt')).toHaveText([`1${'0'.repeat(29)}`, '1e30'], shown);
  await expect(values('allowance')).toHaveText(['0', 'max uint256'], shown);
  // Both columns hold thirty digits without cutting any off.
  expect(await values('debt').first().evaluate((element) => {
    const text = element.querySelector('.truncate')!;
    return text.scrollWidth <= text.clientWidth;
  })).toBe(true);

  await page.setViewportSize({ width: 1100, height: 800 });
  await expect(values('balance')).toHaveText(['1.9568e25', '2.1524e26'], shown);

  // The opened history has a whole line, so a phone shows the value in full too.
  await page.setViewportSize({ width: 402, height: 844 });
  await expect(values('balance')).toHaveText(['1.9568e25', '2.1524e26'], shown);
  await page.getByRole('button', { name: 'Show details for write 1' }).click();
  const write = page.getByTestId('slot-write');
  const numbers = write.getByTestId('compact-value');
  await expect(numbers).toHaveText([after, '1.9568e26'], shown);
  expect((await write.boundingBox())?.height).toBeLessThan(24);
  await page.setViewportSize({ width: 360, height: 780 });
  await expect(numbers).toHaveText(['2.1524e26', '1.9568e26'], shown);
  expect((await write.boundingBox())?.height).toBeLessThan(24);
});

test('a huge change stays on one line of a phone and opens to its exact amount', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 });
  const grown = scalar('owed', 1, 1, '7', `2${'0'.repeat(34)}7`);
  await openReport(page, [namedContract('EToken', '66', [grown])]);
  await page.getByRole('button', { name: 'Show details for write 1' }).click();

  const write = page.getByTestId('slot-write');
  expect((await write.boundingBox())?.height).toBeLessThan(24);
  const difference = write.getByTestId('value-difference');
  await expect(difference).toHaveText(/^\+\s*2e35$/, { useInnerText: true });
  expect(await pageOverflow(page)).toEqual([]);

  await difference.getByTestId('compact-value').click();
  await expect(page.getByRole('dialog')).toHaveText(`2${'0'.repeat(35)}`);
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Copy difference' })).toBeVisible();
});

test('both views share the identity and part number of a long string', async ({ page }) => {
  const slot = {
    ...configScalarSlot({
      slot: 6,
      variable: '_name',
      typeLabel: 'string',
      beforeValue: '',
      afterValue: 'posit',
      beforeEncoded: `0x${'00'.repeat(32)}`,
      afterEncoded: `0x${Buffer.from('posit').toString('hex').padEnd(64, '0')}`,
      step: 3194,
    }),
    slot: '0xc2575a0e9e593c00f959f8c92f12db2869c3395a3b0502d05e2516446f71f85c',
    slot_decimal: null,
    is_static_slot: false,
    provenance: 'runtime_preimage',
    resolved_paths: ['_name'],
    encoding: 'bytes',
    data_part_index: 1,
    data_part_count: 2,
  };
  await openReport(page, [namedContract('DepositToken', '66', [slot])]);

  const variable = page.getByTestId('write-variable');
  await expect(variable).toContainText('_name');
  await expect(variable).toContainText('2/2');
  await expect(page.getByTestId('value-before')).toHaveText('""');
  await variable.getByTestId('storage-path').hover();
  const detail = page.getByRole('dialog', { name: 'Variable details: _name' });
  await expect(detail).toContainText('string · 2/2');
  await page.mouse.move(0, 0);

  await page.getByRole('button', { name: 'By contract' }).click();
  await expect(variable).toContainText('2/2');
});

test('rows fold into two lines on a phone without sideways scrolling', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openReport(page, [
    namedContract('Voter', '66', [
      packedMappingStructSlot({ index: 20 }),
      packedDynamicArrayStructSlot({ index: 21, changeBoth: true }),
      nestedPackedNoopSlot(),
      configStructSlot({
        slot: 7,
        member: 'rateCalculator',
        typeLabel: 'address',
        beforeValue: '0x1972B5D65A690De0BC36278AC93D47fd98Bc14f7',
        afterValue: '0xD3d5C6fc52f3bc29C3aB017d57D9A94A036Ca90f',
        beforeEncoded: `0x${'00'.repeat(32)}`,
        afterEncoded: `0x${'11'.repeat(32)}`,
        step: 1425,
      }),
    ]),
  ]);

  const processed = writeRow(page, 'proposalData[20].processed');
  await expect(processed.getByTestId('value-before')).toHaveText('false');
  await expect(processed.getByTestId('value-after')).toHaveText('true');
  const variableBox = (await processed.getByTestId('write-variable').boundingBox())!;
  const beforeBox = (await processed.getByTestId('value-before').boundingBox())!;
  const afterBox = (await processed.getByTestId('value-after').boundingBox())!;
  expect(beforeBox.y).toBeGreaterThan(variableBox.y);
  expect(Math.abs(beforeBox.y - afterBox.y)).toBeLessThan(2);
  expect(afterBox.x).toBeGreaterThan(beforeBox.x);

  await expect(writeRow(page, 'proposalData[21].processed')).toHaveCount(1);
  await expect(page.getByTestId('write-row-field')).toContainText('proposalData[21].quorum');
  const rate = writeRow(page, '_defaultConfigData.rateCalculator');
  await expect(rate.getByTestId('value-before')).toHaveText('0x1972…14f7');
  await expect(rate.getByTestId('value-after')).toHaveText('0xD3d5…a90f');

  const name = page.getByTestId('contract-name').filter({ hasText: 'Voter', visible: true });
  await expect(name).toHaveCount(1);
  for (const row of await page.getByTestId('write-row').all()) {
    await row.getByRole('button').click();
  }
  await expect(page.getByTestId('slot-detail')).toHaveCount(4);
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    const scroll = page.getByTestId('data-table-scroll');
    await expect.poll(() => scroll.evaluate(
      (element) => element.scrollWidth - element.clientWidth,
    )).toBeLessThanOrEqual(1);
    expect(await pageOverflow(page)).toEqual([]);
  }
});

test('the detail copies each key and names the code that wrote', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  const account = '0xe53800000000000000000000000000000000aaf0';
  const implementation = '0x8888888888888888888888888888888888888888';
  const slot = {
    ...scalar('balance_of', 25, 1700, '579900000000000000000', '600580000000000000000'),
    variable_path: `balance_of[${account}]`,
    is_static_slot: false,
    is_mapping: true,
    params: [{ type: 'address', value: account, label: null }],
  };
  await openReport(page, [{
    ...namedContract('Vault', '66', [slot]),
    is_proxy: true,
    implementation_addresses: [implementation] as never[],
  }]);

  const row = page.getByTestId('write-row');
  await expect(row.getByTestId('write-variable')).toHaveText('balance_of[0xe538…aaf0]');
  await expect(row.getByTestId('value-after')).toHaveText('6.0058e20', { useInnerText: true });
  // Anywhere on the row opens the detail, not only the number.
  await row.getByTestId('write-variable').click();
  const detail = page.getByTestId('slot-detail');
  await expect(detail.getByTestId('value-difference')).toHaveText(/^\+\s*2\.068e19$/, { useInnerText: true });
  const clipboard = () => page.evaluate(() => navigator.clipboard.readText());
  await detail.getByRole('button', { name: 'Copy mapping key 0xe538…aaf0' }).click();
  await expect.poll(clipboard).toBe(account);
  await detail.getByRole('button', { name: 'Copy slot' }).click();
  await expect.poll(clipboard).toBe(slot.slot);
  await detail.getByRole('button', { name: 'Copy implementation address 0x8888…8888' }).click();
  await expect.poll(clipboard).toBe(implementation);
});

test('a two-key path takes one line on a phone and shows full keys on wide screens', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  const owner = '0xfeb4acf3df3cdea7399794d0869ef76a6efaff52';
  const spender = '0x200c92dd85730872ab6a1e7d5e40a067066257cf';
  await openReport(page, [namedContract('Vault', '66', [{
    ...scalar('allowance', 25, 1700, '600', '699634074788'),
    slot: `0x${'ab'.repeat(32)}`,
    variable_path: `allowance[${owner}][${spender}]`,
    is_static_slot: false,
    is_mapping: true,
    params: [owner, spender].map((value) => ({ type: 'address', value, label: null })),
  }])]);
  await page.getByTestId('write-row').getByRole('button').click();

  const detail = page.getByTestId('slot-detail');
  const path = detail.getByTestId('full-storage-path');
  for (const width of [390, 360]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(path).toHaveText(/^allowance\[0xfeb4…ff52\s*\]\[0x200c…57cf\s*\]$/, { useInnerText: true });
    expect((await path.boundingBox())!.height).toBeLessThan(24);
    await expect(detail.getByText('0xabababab…abababab', { exact: true })).toBeVisible();
    expect(await pageOverflow(page)).toEqual([]);
  }
  await path.getByRole('button', { name: 'Copy mapping key 0x200c…57cf' }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(spender);

  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(path).toHaveText(new RegExp(`${owner}\\s*\\]\\[${spender}`), { useInnerText: true });
});

test('transaction controls share one compact row at wide widths', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  await openReport(page, ['11', '22', '33', '44'].map((byte) => (
    namedContract(`Contract${byte}`, byte, [scalar('value', 1, Number(byte), '1', '2')])
  )));

  const box = async (locator: ReturnType<Page['locator']>) => (await locator.boundingBox())!;
  const report = await box(page.getByTestId('transaction-report'));
  expect(report.width).toBeLessThanOrEqual(1350);
  await expect(page.getByText('Success', { exact: true })).toBeVisible();
  const view = await box(page.getByRole('group', { name: 'View' }));
  const values = await box(page.getByRole('group', { name: 'Values' }));
  const filter = await box(page.getByPlaceholder(FILTER));
  for (const control of [values, filter]) {
    expect(Math.abs(control.height - view.height)).toBeLessThanOrEqual(1);
    expect(Math.abs(control.y - view.y)).toBeLessThanOrEqual(1);
  }
  expect(filter.x).toBeGreaterThan(view.x + view.width);
  expect(values.x).toBeGreaterThan(filter.x + filter.width);

  await page.getByRole('button', { name: 'Copy sender address' }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(RESOLUTION_FROM);
  await expect(page.getByRole('button', { name: 'Copy recipient address' })).toBeVisible();
});

test('transaction controls wrap as whole rows at narrow widths', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const contracts = ['11', '22', '33', '44'].map((byte) => (
    namedContract(`Contract${byte}`, byte, [scalar('value', 1, Number(byte), '1', '2')])
  ));
  await page.route(`**/api/slotscan/tx/1/${RESOLUTION_TX}*`, async (route) => {
    await route.fulfill({ json: { ...resolutionResponse(contracts), status: 'reverted' } });
  });
  await page.goto(`/1/tx/${RESOLUTION_TX}`);

  await expect(page.getByText('Reverted', { exact: true })).toBeVisible();
  const view = (await page.getByRole('group', { name: 'View' }).boundingBox())!;
  const values = (await page.getByRole('group', { name: 'Values' }).boundingBox())!;
  const filter = (await page.getByPlaceholder(FILTER).boundingBox())!;
  expect(Math.abs(view.y - values.y)).toBeLessThanOrEqual(1);
  expect(values.x).toBeGreaterThanOrEqual(view.x + view.width);
  expect(filter.y).toBeGreaterThanOrEqual(view.y + view.height);
  expect(filter.width).toBeGreaterThanOrEqual(300);
  expect(await pageOverflow(page)).toEqual([]);
});

test('transient resolution retries once automatically and then offers a manual retry', async ({ page }) => {
  let requests = 0;
  await page.route(`**/api/slotscan/tx/1/${RESOLUTION_TX}*`, async (route) => {
    requests += 1;
    const slots = [scalar('value', 1, 1, '1', '2')];
    const contract = requests < 3
      ? resolutionContract({
          resolution_status: 'timed_out',
          errors: ['0x1111: TimeoutError: historical resolution failed'],
          slots,
        })
      : resolutionContract({
          name: 'RecoveredContract',
          is_verified: true,
          layout_available: true,
          resolution_status: 'resolved',
          resolution: { resolved: 1, total: 1 },
          slots,
        });
    await route.fulfill({ json: resolutionResponse([contract]) });
  });

  await page.goto(`/1/tx/${RESOLUTION_TX}`);

  await expect.poll(() => requests).toBe(2);
  await expect(page.getByTestId('contract-note')).toContainText('Name and layout lookup timed out');
  await expect(page.getByText(/Data quality/)).toHaveCount(0);
  const retry = page.getByRole('button', { name: 'Retry contract resolution' });
  await expect(retry).toBeVisible();
  await expect(retry).toHaveAttribute('title', 'Retry unresolved contract names and storage layouts.');
  await retry.click();
  await expect(page.getByTestId('contract-name').filter({ hasText: 'RecoveredContract', visible: true })).toBeVisible();
  await expect(retry).toHaveCount(0);
});

test('every write of a restored slot stays visible', async ({ page }) => {
  await page.goto(`/1/tx/${RESTORED_TX}`);

  await expect(page.getByRole('heading', { name: '0x7fe79d06…ae2b7cac' })).toBeVisible();
  await expect(page.getByTestId('transaction-summary')).toHaveText('5 writes to 4 slots in 1 contract');
  await expect(page.getByTestId('write-row')).toHaveCount(5);
  await expect(page.getByTestId('write-count').getByText('1/2')).toBeVisible();
  await expect(page.getByTestId('write-count').getByText('2/2')).toBeVisible();

  await page.getByRole('button', { name: 'By contract' }).click();
  await expect(page.getByTestId('write-row')).toHaveCount(4);
  await expect(page.getByTestId('write-count').getByText('×2')).toBeVisible();
});

test('reverted child writes stay in order and are marked', async ({ page }) => {
  test.slow();
  await page.goto(`/1/tx/${REVERTED_WRITES_TX}`);

  await expect(page.getByRole('heading', { name: '0x561dd631…9c742ae2' })).toBeVisible({
    timeout: 120_000,
  });
  await expect(page.getByTestId('transaction-summary')).toContainText(/\d+ reverted/);
  await expect(page.getByTestId('write-row')).toHaveCount(386);
  await expect(page.getByTestId('write-row').getByText('reverted', { exact: true }).first()).toBeVisible();

  await page.getByRole('button', { name: 'Hex' }).click();
  await expect(page).toHaveURL(/values=hex/);
  await expect(page.getByRole('button', { name: 'Hex' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('write-row').first().getByTestId('value-before')).toContainText('0x');
});

test('verified sources recover proxy, namespace, legacy, and Vyper variable names', async ({ page }) => {
  test.slow();
  await page.goto(`/1/tx/${SOURCE_LAYOUT_TX}?view=contract`);

  await expect(page.getByTestId('transaction-summary')).toHaveText('74 writes to 51 slots in 13 contracts', {
    timeout: 120_000,
  });
  await expect(page.getByTestId('write-group')).toHaveCount(13);
  for (const name of ['GnosisSafe', 'YearnV3Vault', 'Vat', 'WithdrawalQueueERC721']) {
    await expect(page.getByTestId('contract-name').filter({ hasText: name, visible: true }).first()).toBeVisible();
  }

  const filter = page.getByPlaceholder(FILTER);
  const variables = page.getByTestId('write-variable');
  await filter.fill('nonreentrant.lock');
  await expect(variables.first()).toHaveText('nonreentrant.lock');
  // The lock ends where it started.
  await expect(page.getByTestId('value-unchanged').first()).toBeVisible();

  await filter.fill('current_debt');
  await expect(variables.filter({ hasText: /\.current_debt$/ })).toHaveCount(2);

  await filter.fill('lastRequestId');
  await expect(variables.filter({ hasText: 'lastRequestId' }).first()).toBeVisible();
});

test('nested mappings inside mapping structs show the full resolved path', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto(`/1/tx/${NESTED_STRUCT_MAPPING_TX}`);
  await page.getByPlaceholder(FILTER).fill('lastExecutionTimestamp');

  const row = page.getByTestId('write-row');
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId('contract-name')).toHaveText('borgCore');
  await expect(row.getByTestId('write-variable')).toHaveText(
    'policy[0x40a2…130d].methods[0x8d80ff0a].lastExecutionTimestamp',
  );

  await row.getByRole('button').click();
  const path = page.getByTestId('slot-detail').getByTestId('full-storage-path');
  await path.getByRole('button', { name: 'Copy mapping key 0x40a2…130d' }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(
    '0x40a2accbd92bca938b02010e17a5b8929b49130d',
  );
  await path.getByRole('button', { name: 'Copy mapping key 0x8d80ff0a' }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('0x8d80ff0a');
});

test('multi-key mappings read on one line and open from a contract link', async ({ page }) => {
  test.slow();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/1/tx/${SOURCE_LAYOUT_TX}?focus=${LIDO_ADDRESS}`);

  const lido = page.locator(`#owner-${LIDO_ADDRESS.slice(2)}`);
  await expect(lido).toBeInViewport({ timeout: 120_000 });
  await expect(lido.getByTestId('write-row')).toHaveCount(3);
  await expect(lido.getByTestId('write-variable').filter({ hasText: 'allowances' })).toContainText('][');
  expect(await pageOverflow(page)).toEqual([]);

  const toggle = lido.getByTestId('write-row').first().getByRole('button');
  await toggle.focus();
  await page.keyboard.press('Enter');
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(lido.getByTestId('slot-detail')).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
});

test('hover detail matches the active theme and closes when the pointer leaves', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' });
  await openReport(page, [namedContract('Vault', '66', [structuredValueSlot()])]);

  const variable = page.getByTestId('write-variable').getByTestId('storage-path');
  const detail = page.getByRole('dialog');
  const colors = () => detail.evaluate((element) => ({
    detail: getComputedStyle(element).backgroundColor,
    page: getComputedStyle(document.body).backgroundColor,
    shadow: getComputedStyle(element).boxShadow,
  }));
  await variable.hover();
  await expect(detail).toHaveCount(1);
  const light = await colors();
  expect(light.detail).toBe(light.page);
  expect(light.shadow).not.toBe('none');
  await page.mouse.move(0, 0);
  await expect(detail).toHaveCount(0);

  await page.getByRole('button', { name: 'Switch to dark mode' }).click();
  await variable.hover();
  await expect(detail).toBeVisible();
  const dark = await colors();
  expect(dark.detail).toBe(dark.page);
  expect(dark.detail).not.toBe(light.detail);
});
