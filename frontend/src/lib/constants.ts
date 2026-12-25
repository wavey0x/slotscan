const CHAIN_EXPLORERS: Record<string, string> = {
  '1': 'https://etherscan.io',
};

function getExplorerUrl(chainId: string | number): string {
  return CHAIN_EXPLORERS[String(chainId)] || 'https://etherscan.io';
}

export function getAddressExplorerUrl(chainId: string | number, address: string): string {
  return `${getExplorerUrl(chainId)}/address/${address}`;
}

export function getTxExplorerUrl(chainId: string | number, txHash: string): string {
  return `${getExplorerUrl(chainId)}/tx/${txHash}`;
}

export function getBlockExplorerUrl(chainId: string | number, blockNumber: string | number): string {
  return `${getExplorerUrl(chainId)}/block/${blockNumber}`;
}
