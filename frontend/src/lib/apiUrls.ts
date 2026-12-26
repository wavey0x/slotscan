import { preload } from 'react-dom';

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000/api/slotscan';

export function storageViewUrl(chainId: string, address: string, selector = 'latest') {
  const params = new URLSearchParams({ block: selector });
  return `${API_BASE}/contracts/${chainId}/${address}/storage-view?${params}`;
}

export function transactionHistoryUrl(
  chainId: string,
  txHash: string,
  includeGlobalOrder = true,
) {
  const params = new URLSearchParams({ include_global_order: String(includeGlobalOrder) });
  return `${API_BASE}/tx/${chainId}/${txHash}?${params}`;
}

/**
 * Let the browser request a page's data as soon as its HTML arrives, before the
 * scripts that use it. The later `fetch` picks up the same response, provided
 * the URL is identical, so both sides must build it with the functions above.
 */
export function preloadData(url: string) {
  preload(url, { as: 'fetch', crossOrigin: 'anonymous' });
}
