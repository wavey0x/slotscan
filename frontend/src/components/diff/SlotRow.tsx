'use client';

/**
 * SlotRow - Renders a single storage slot change row
 *
 * Grouped slot summary. Display derivation, packed rows, and evidence detail are
 * deliberately kept in separate modules so this component owns only composition
 * and write-history expansion.
 */

import { useState } from 'react';
import { SlotChangeResponse } from '@/lib/types';
import { formatStorageLocation } from '@/lib/storage-location';
import { cn } from '@/lib/utils';
import { DetailPopover } from '@/components/ui/DetailPopover';
import { StorageLocationCell } from '@/components/ui/StorageLocationCell';
import { StorageEvidenceDetail } from './StorageEvidenceDetail';
import { StorageVariableCell } from './StorageVariableCell';
import { InterimPackedChangeRows, PackedFieldRow } from './PackedFieldRows';
import { deriveStorageIdentity } from './storageIdentity';
import { deriveSlotDisplay } from './slotDisplay';
import { StorageValueDiff } from './StorageValueDiff';

interface SlotRowProps {
  slot: SlotChangeResponse;
  showHex: boolean;
  chainId: string;
  showStep?: boolean;
  isFirst?: boolean;
}

export function SlotRow({
  slot,
  showHex,
  chainId,
  showStep = true,
  isFirst = false,
}: SlotRowProps) {
  const [expanded, setExpanded] = useState(false);
  // Add top border to separate slots (but not the first one)
  const slotBorderClass = !isFirst ? 'border-t border-gray-200' : '';
  const {
    hasInterimChanges,
    hasPacked,
    firstStep,
    displayedPackedFields,
    showPackedAsTree,
    singlePackedField,
    revertedWriteCount,
  } = deriveSlotDisplay(slot);
  const identity = deriveStorageIdentity(slot, singlePackedField, {
    packed: hasPacked && !singlePackedField,
  });
  // Separate top-level variables that share a word have no parent to show.
  const hasContainer = Boolean(slot.variable_path);
  const parentIdentity = deriveStorageIdentity(slot, null, { packed: hasPacked });
  const location = formatStorageLocation({ slot: slot.slot });
  const canExpand = hasInterimChanges;
  const revertedNotice = revertedWriteCount > 0 ? (
    <span className="inline-block mt-0.5 text-[9px] uppercase tracking-wide text-amber-600">
      {revertedWriteCount === 1 ? 'reverted write' : `${revertedWriteCount} reverted writes`}
    </span>
  ) : null;

  const variableDetail = (
    <StorageEvidenceDetail
      slot={slot}
      chainId={chainId}
      displayPath={identity.path || parentIdentity.path}
    />
  );

  // Expand button element
  const expandButton = (
    <button
      onClick={() => setExpanded(!expanded)}
      aria-label={expanded ? 'Collapse write history' : 'Expand write history'}
      aria-expanded={expanded}
      className="touch-hitbox w-4 h-4 flex items-center justify-center text-gray-400 hover:text-gray-700 text-xs font-mono leading-none"
    >
      {expanded ? '−' : '+'}
    </button>
  );

  return (
    <>
      {/* PACKED FIELDS: Header row naming the struct or array that holds them */}
      {showPackedAsTree && !showHex && hasContainer && (
        <tr className={cn('hover:bg-gray-50/50', expanded && 'bg-gray-50/30', slotBorderClass)}>
          <td className={cn('px-1 py-0.5 w-5 align-top', isFirst && 'pt-1')}>
            {canExpand ? expandButton : <span className="w-4 h-4 inline-block" />}
          </td>
          <td className={cn('px-1 py-0.5 align-top', isFirst && 'pt-1')} colSpan={2}>
            <DetailPopover content={variableDetail} delay={200} maxWidth="max-w-sm">
              <StorageVariableCell identity={parentIdentity} chainId={chainId} />
            </DetailPopover>
            {revertedNotice && <div>{revertedNotice}</div>}
          </td>
          <td className={cn('hidden px-1 py-0.5 w-8 align-top sm:table-cell', isFirst && 'pt-1')}>
            <StorageLocationCell
              location={location}
              colorClass="text-xs text-gray-500 font-mono"
            />
          </td>
          {showStep && (
            <td className={cn('hidden px-1 py-0.5 text-right w-8 align-top sm:table-cell', isFirst && 'pt-1')}>
              {firstStep !== null && firstStep !== undefined && (
                <DetailPopover content={<div className="font-mono text-[10px] text-gray-700">Step: {firstStep}</div>}>
                  <span className="text-[10px] text-gray-400 font-mono cursor-default">
                    {firstStep}
                  </span>
                </DetailPopover>
              )}
            </td>
          )}
        </tr>
      )}

      {/* PACKED FIELDS: Individual field rows (only when showing as tree) */}
      {showPackedAsTree && !showHex && displayedPackedFields.map((field, idx) => (
        <PackedFieldRow
          key={idx}
          field={field}
          isFirst={idx === 0}
          isLast={idx === displayedPackedFields.length - 1}
          hasHeader={hasContainer}
          totalFields={displayedPackedFields.length}
          chainId={chainId}
          showStep={showStep}
          // Show slot/step on first field row only without a header
          slotInfo={!hasContainer && idx === 0 ? location : undefined}
          step={!hasContainer && idx === 0 ? firstStep : undefined}
          initialEncoded={slot.before.value_encoded}
          finalEncoded={slot.after.value_encoded}
          // Add border on first field row without a header
          borderClass={!hasContainer && idx === 0 ? slotBorderClass : undefined}
          expandButton={!hasContainer && idx === 0 && canExpand ? expandButton : undefined}
          notice={!hasContainer && idx === 0 ? revertedNotice : undefined}
        />
      ))}

      {/* NON-PACKED, SINGLE PACKED FIELD, or HEX MODE: Single row */}
      {(!showPackedAsTree || showHex) && (
        <tr className={cn('hover:bg-gray-50/50', expanded && 'bg-gray-50/30', slotBorderClass)}>
          <td className={cn('px-1 py-0.5 w-5 align-top', isFirst && 'pt-1')}>
            {canExpand ? expandButton : <span className="w-4 h-4 inline-block" />}
          </td>

          <td
            className={cn('px-1 py-0.5 align-top w-48 whitespace-normal', isFirst && 'pt-1')}
            data-testid="slot-variable"
          >
            <DetailPopover content={variableDetail} delay={200} maxWidth="max-w-sm">
              <StorageVariableCell
                identity={identity}
                chainId={chainId}
                metadataTestId="storage-variable-meta"
              />
            </DetailPopover>
            {revertedNotice && <div>{revertedNotice}</div>}
          </td>

          <td
            className={cn('px-1 py-0.5 align-top', isFirst && 'pt-1')}
            data-testid="slot-value"
          >
            <StorageValueDiff
              before={{
                value_decoded: (singlePackedField ?? slot).before.value_decoded,
                value_encoded: slot.before.value_encoded,
              }}
              after={{
                value_decoded: (singlePackedField ?? slot).after.value_decoded,
                value_encoded: slot.after.value_encoded,
              }}
              showHex={showHex}
              chainId={chainId}
              beforeClassName="text-gray-300"
              afterClassName="text-gray-900"
              unchangedClassName="text-gray-400"
            />
          </td>

          <td className={cn('hidden px-1 py-0.5 w-8 align-top sm:table-cell', isFirst && 'pt-1')}>
            <StorageLocationCell
              location={location}
              colorClass="text-xs text-gray-500 font-mono"
            />
          </td>

          {showStep && (
            <td className={cn('hidden px-1 py-0.5 text-right w-8 align-top sm:table-cell', isFirst && 'pt-1')}>
              {firstStep !== null && firstStep !== undefined && (
                <DetailPopover content={<div className="font-mono text-[10px] text-gray-700">Step: {firstStep}</div>}>
                  <span className="text-[10px] text-gray-400 font-mono cursor-default">
                    {firstStep}
                  </span>
                </DetailPopover>
              )}
            </td>
          )}
        </tr>
      )}

      {/* Expanded interim changes rows */}
      {expanded && hasInterimChanges && slot.changes.map((change, idx) => {
        const isFirstChange = idx === 0;

        // For packed struct slots, use tree-structured display
        if (hasPacked && slot.packed_fields && slot.packed_fields.length > 0) {
          return (
            <InterimPackedChangeRows
              key={idx}
              change={change}
              changeIndex={idx}
              totalChanges={slot.changes.length}
              packedFields={slot.packed_fields}
              chainId={chainId}
              showStep={showStep}
              isFirstChange={isFirstChange}
            />
          );
        }

        // Non-packed: existing flat display
        return (
          <tr key={idx} className={cn('bg-gray-100/80', !isFirstChange && 'border-t border-gray-300')}>
            <td className="pl-3 py-0.5 align-top" />
            <td className="pl-3 py-0.5 align-top" data-testid="interim-variable">
              <div className="flex w-8 flex-col items-start gap-0.5">
                <span className="text-[10px] text-gray-400">{idx + 1}/{slot.changes.length}</span>
                {change.frame_outcome === 'reverted' && (
                  <span className="text-[9px] uppercase tracking-wide text-amber-600">
                    reverted
                  </span>
                )}
              </div>
            </td>
            <td className="pl-3 py-0.5 align-top" data-testid="interim-value">
              <StorageValueDiff
                before={change.before}
                after={change.after}
                showHex={showHex}
                chainId={chainId}
                beforeClassName="text-gray-300"
                afterClassName="text-gray-900"
                unchangedClassName="text-gray-400"
              />
            </td>
            <td className="hidden px-1 py-0.5 align-top sm:table-cell" />
            {showStep && (
              <td className="hidden px-1 py-0.5 text-right align-top sm:table-cell">
                {change.step !== null && change.step !== undefined && (
                  <span className="text-[10px] text-gray-400 font-mono">
                    {change.step}
                  </span>
                )}
              </td>
            )}
          </tr>
        );
      })}
    </>
  );
}
