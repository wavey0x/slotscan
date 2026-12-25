'use client';

import { ReactNode } from 'react';
import { cn, shouldShowCopyAction } from '@/lib/utils';
import { CopyButton } from './CopyButton';
import { DetailPopover } from './DetailPopover';

interface HoverCellProps {
  /** Compact one-line display */
  display: ReactNode;
  /** The display as text, when `display` is an element */
  displayText?: string;
  /** Full value for copy and disclosure */
  value: string;
  /** Opens the value elsewhere when the compact text is followed */
  href?: string;
  /** Detail content override */
  detail?: ReactNode;
  className?: string;
  copyLabel?: string;
  /** Accessible label for the detail disclosure */
  dialogLabel?: string;
  hoverOnly?: boolean;
}

/** Compact text whose full value and copy action live in its disclosure. */
export function HoverCell({
  display,
  displayText = typeof display === 'string' ? display : '',
  value,
  href,
  detail,
  className = 'text-gray-900',
  copyLabel = 'Copy value',
  dialogLabel,
  hoverOnly = false,
}: HoverCellProps) {
  const showCopy = shouldShowCopyAction(value, displayText);
  const textClass = cn('block max-w-full truncate font-mono', className);
  const text = href ? (
    <a href={href} target="_blank" rel="noopener noreferrer" className={cn(textClass, 'hover:underline')}>
      {display}
    </a>
  ) : <span className={textClass}>{display}</span>;

  if (!showCopy && !detail) return text;

  return (
    <DetailPopover
      content={(
        <div className="flex max-w-xs items-start gap-1">
          <div className="min-w-0">
            {detail ?? (
              <span className="block whitespace-normal break-all font-mono">{value}</span>
            )}
          </div>
          {showCopy && <CopyButton value={value} label={copyLabel} className="-my-0.5 shrink-0" />}
        </div>
      )}
      dialogLabel={dialogLabel}
      delay={300}
      className="block w-fit min-w-0 max-w-full"
      hoverOnly={hoverOnly}
    >
      {text}
    </DetailPopover>
  );
}
