import type {
  ContractHistoryResponse,
  ContractResolutionStatus,
} from './types';

export function contractResolutionStatus(
  contract: ContractHistoryResponse,
): ContractResolutionStatus {
  if (contract.resolution_status) return contract.resolution_status;
  if (contract.errors.some((error) => error.toLowerCase().includes('timeout'))) {
    return 'timed_out';
  }
  if (contract.errors.length > 0 && !contract.name && !contract.layout_available) {
    return 'failed';
  }
  if (!contract.is_verified && !contract.name && !contract.layout_available) {
    return 'no_verified_source';
  }
  return 'resolved';
}

export function contractDisplayLabel(contract: ContractHistoryResponse): string {
  if (contract.name) return contract.name;
  const status = contractResolutionStatus(contract);
  if (status === 'not_resolved') return 'Resolution not completed';
  if (status === 'timed_out') return 'Resolution timed out';
  if (status === 'failed') return 'Resolution failed';
  if (contract.layout_available) return 'Unnamed contract';
  if (status === 'no_verified_source') return 'No verified source';
  return 'Verified source, no layout';
}

export function contractResolutionNotice(
  contract: ContractHistoryResponse,
): string | null {
  const status = contractResolutionStatus(contract);
  if (status === 'not_resolved') {
    return 'Name and layout lookup did not finish, showing raw slots.';
  }
  if (status === 'timed_out') {
    return 'Name and layout lookup timed out. Retrying may recover them.';
  }
  if (status === 'failed') {
    return 'Name and layout lookup failed. Retrying may recover them.';
  }
  if (status === 'no_verified_source') {
    return 'No verified source, showing raw slots.';
  }
  if (!contract.layout_available) {
    return 'Layout unavailable, showing raw slots.';
  }
  if (!contract.name && contract.layout_available) {
    return 'Contract name unavailable.';
  }
  return null;
}

export function hasRetryableContractResolution(
  contracts: ContractHistoryResponse[],
): boolean {
  return contracts.some((contract) => {
    const status = contractResolutionStatus(contract);
    return status === 'timed_out' || status === 'failed' || status === 'not_resolved';
  });
}
