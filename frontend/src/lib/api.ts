import type {
  LayoutComparisonRequest,
  LayoutComparisonResponse,
  StorageQueryRequest,
  StorageQueryResponse,
  StorageViewResponse,
  TransactionStorageHistoryResponse,
} from './types';

const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000/api/slotscan';

const API_TIMEOUT_MS = 120_000;

/** An API failure with the code the server sent, and its HTTP status if any. */
export class APIError extends Error {
  constructor(message: string, readonly code: string, readonly status?: number) {
    super(message);
    this.name = 'APIError';
  }
}

/** Asking again can help only when the request never got a real answer. */
export function isTransientError(error: unknown): boolean {
  return error instanceof APIError
    && (error.code === 'NETWORK_ERROR' || (error.status ?? 0) >= 500);
}

async function fetchAPI<T>(url: string, init?: RequestInit): Promise<T> {
  // The signal also covers reading the body, which can be several megabytes.
  const signal = AbortSignal.timeout(API_TIMEOUT_MS);
  try {
    const res = await fetch(url, { ...init, signal });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      // FastAPI wraps error details in { detail: {...} }
      const error = body.detail || body;
      throw new APIError(
        error.error || error.message || 'Request failed',
        error.code || 'UNKNOWN',
        res.status,
      );
    }
    return await res.json();
  } catch (err: unknown) {
    if (err instanceof APIError) throw err;
    if (signal.aborted) throw new APIError('Request timed out', 'TIMEOUT');
    if (err instanceof TypeError) {
      throw new APIError('Unable to reach the SlotScan API', 'NETWORK_ERROR');
    }
    if (err instanceof SyntaxError) {
      throw new APIError('The SlotScan API sent an unreadable response', 'INVALID_RESPONSE');
    }
    throw err;
  }
}

export async function fetchStorageView(
  chainId: string,
  address: string,
  selector: string = 'latest'
): Promise<StorageViewResponse> {
  const params = new URLSearchParams();
  params.set('block', selector);
  return fetchAPI(`${API_BASE}/contracts/${chainId}/${address}/storage-view?${params}`);
}

export async function queryStorage(
  request: StorageQueryRequest
): Promise<StorageQueryResponse> {
  return fetchAPI(`${API_BASE}/storage/query`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
  });
}

export async function fetchLayoutComparison(
  chainId: string,
  request: LayoutComparisonRequest,
): Promise<LayoutComparisonResponse> {
  const params = new URLSearchParams();
  params.set('from_address', request.fromAddress);
  params.set('to_address', request.toAddress);
  if (request.fromBlock) params.set('from_block', request.fromBlock);
  if (request.fromBlockHash) {
    params.set('from_block_hash', request.fromBlockHash);
  }
  if (request.toBlock) params.set('to_block', request.toBlock);
  if (request.toBlockHash) params.set('to_block_hash', request.toBlockHash);
  return fetchAPI(`${API_BASE}/layout-comparisons/${chainId}?${params}`);
}

export async function fetchTransactionStorageHistory(
  chainId: string,
  txHash: string,
  includeGlobalOrder = true
): Promise<TransactionStorageHistoryResponse> {
  const params = new URLSearchParams();
  params.set('include_global_order', String(includeGlobalOrder));
  return fetchAPI(`${API_BASE}/tx/${chainId}/${txHash}?${params}`);
}
