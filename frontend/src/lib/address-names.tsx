'use client';

import { createContext, ReactNode, useContext, useMemo } from 'react';
import type { ContractHistoryResponse } from './types';
import { truncateAddress } from './utils';

type AddressLabel = (address: string) => string;

const ZERO_ADDRESS = `0x${'0'.repeat(40)}`;

function shortAddress(address: string): string {
  return address === ZERO_ADDRESS ? '0x0' : truncateAddress(address);
}

/**
 * Label addresses with the names of contracts the transaction wrote to. Two
 * contracts with one name stay apart through the end of their addresses.
 */
export function addressLabeler(contracts: ContractHistoryResponse[]): AddressLabel {
  const named = contracts.filter((contract) => contract.name);
  const labels = new Map(named.map((contract) => {
    const shared = named.filter((other) => other.name === contract.name).length > 1;
    const label = shared
      ? `${contract.name}·${contract.storage_address.slice(-4)}`
      : contract.name!;
    return [contract.storage_address.toLowerCase(), label];
  }));
  return (address) => labels.get(address.toLowerCase()) ?? shortAddress(address);
}

const AddressLabelContext = createContext<AddressLabel>(shortAddress);

export function AddressNamesProvider({
  contracts,
  children,
}: {
  contracts: ContractHistoryResponse[];
  children: ReactNode;
}) {
  const label = useMemo(() => addressLabeler(contracts), [contracts]);
  return <AddressLabelContext.Provider value={label}>{children}</AddressLabelContext.Provider>;
}

export function useAddressLabel(): AddressLabel {
  return useContext(AddressLabelContext);
}
