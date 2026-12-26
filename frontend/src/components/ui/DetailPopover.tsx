'use client';

import {
  ReactNode,
  RefObject,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { createPortal } from 'react-dom';
import { cn } from '@/lib/utils';

interface DetailPopoverProps {
  content: ReactNode;
  children: ReactNode;
  className?: string;
  contentClassName?: string;
  dialogLabel?: string;
  delay?: number;
  maxWidth?: string;
  /**
   * Hover alone, with clicks left to the surrounding row. Only for content the
   * row also offers in its own keyboard and touch disclosure.
   */
  hoverOnly?: boolean;
}

interface PopoverPanelProps {
  id: string;
  label?: string;
  className: string;
  triggerRef: RefObject<HTMLDivElement>;
  /** Where the pointer came in, or null to sit at the trigger. */
  pointer: { x: number; y: number } | null;
  onDismiss: () => void;
  onStay: () => void;
  onLeave: () => void;
  onBlur: (event: React.FocusEvent) => void;
  onKeyDown: (event: React.KeyboardEvent) => void;
  panelRef: RefObject<HTMLDivElement>;
  children: ReactNode;
}

/** The open panel. A page has thousands of triggers, so its upkeep lives here. */
function PopoverPanel({
  id,
  label,
  className,
  triggerRef,
  pointer,
  onDismiss,
  onStay,
  onLeave,
  onBlur,
  onKeyDown,
  panelRef,
  children,
}: PopoverPanelProps) {
  const [coords, setCoords] = useState({ top: 8, left: 8 });

  useLayoutEffect(() => {
    const position = () => {
      const trigger = triggerRef.current?.getBoundingClientRect();
      const panel = panelRef.current?.getBoundingClientRect();
      if (!trigger || !panel) return;

      const anchorX = pointer?.x ?? trigger.left;
      const anchorY = pointer?.y ?? trigger.top;
      const { width, height } = panel;
      const gap = 8;
      const margin = 8;
      const above = anchorY - height - gap >= margin;
      const top = above ? anchorY - height - gap : Math.min(anchorY + gap, window.innerHeight - height - margin);
      const left = Math.min(Math.max(anchorX, margin), window.innerWidth - width - margin);
      const next = { top: Math.max(margin, top), left: Math.max(margin, left) };
      setCoords((current) => (
        current.top === next.top && current.left === next.left ? current : next
      ));
    };
    const dismissOutside = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!triggerRef.current?.contains(target) && !panelRef.current?.contains(target)) {
        onDismiss();
      }
    };
    position();
    window.addEventListener('scroll', position, true);
    window.addEventListener('resize', position);
    document.addEventListener('pointerdown', dismissOutside);
    return () => {
      window.removeEventListener('scroll', position, true);
      window.removeEventListener('resize', position);
      document.removeEventListener('pointerdown', dismissOutside);
    };
  }, [onDismiss, panelRef, pointer, triggerRef]);

  return createPortal(
    <div
      ref={panelRef}
      id={id}
      role="dialog"
      aria-label={label}
      data-testid="detail-popover"
      className={cn(
        'fixed z-[99999] rounded-lg border border-gray-300 bg-white px-[10px] py-[8px] text-xs text-gray-700',
        'shadow-[0_6px_18px_rgb(0_0_0/0.08),0_1px_2px_rgb(0_0_0/0.06)]',
        className,
      )}
      style={{ top: coords.top, left: coords.left }}
      onMouseEnter={onStay}
      onMouseLeave={onLeave}
      onFocus={onStay}
      onBlur={onBlur}
      onKeyDown={onKeyDown}
      onClick={(event) => event.stopPropagation()}
    >
      {children}
    </div>,
    document.body,
  );
}

/**
 * One disclosure primitive for compact forensic detail. It is available by
 * hover, focus, and click/touch unless `hoverOnly` is set, and always renders
 * inside the viewport.
 */
export function DetailPopover({
  content,
  children,
  className,
  contentClassName,
  dialogLabel,
  delay = 100,
  maxWidth = 'max-w-sm',
  hoverOnly = false,
}: DetailPopoverProps) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const pointerRef = useRef<PopoverPanelProps['pointer']>(null);
  const suppressFocusOpenRef = useRef(false);
  const panelId = useId();

  const clearTimer = () => clearTimeout(timer.current);

  const scheduleOpen = (delayMs = delay) => {
    clearTimer();
    timer.current = setTimeout(() => setOpen(true), delayMs);
  };

  const scheduleClose = () => {
    clearTimer();
    timer.current = setTimeout(() => setOpen(false), 100);
  };

  const closeForFocus = (event: React.FocusEvent) => {
    const next = event.relatedTarget as Node | null;
    if (next && (triggerRef.current?.contains(next) || panelRef.current?.contains(next))) return;
    scheduleClose();
  };

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (event.key !== 'Escape') return;
    clearTimer();
    setOpen(false);
    const trigger = triggerRef.current;
    if (trigger && document.activeElement !== trigger) {
      suppressFocusOpenRef.current = true;
      trigger.focus();
    }
  };

  return (
    <>
      <div
        ref={triggerRef}
        tabIndex={hoverOnly ? undefined : 0}
        aria-haspopup={hoverOnly ? undefined : 'dialog'}
        aria-expanded={hoverOnly ? undefined : open}
        aria-controls={open && !hoverOnly ? panelId : undefined}
        className={cn('inline-block focus-visible:outline focus-visible:outline-1 focus-visible:outline-gray-500', className)}
        onMouseEnter={(event) => {
          pointerRef.current = { x: event.clientX, y: event.clientY };
          scheduleOpen();
        }}
        onMouseLeave={scheduleClose}
        onFocus={(event) => {
          if (event.target !== event.currentTarget) return;
          if (suppressFocusOpenRef.current) {
            suppressFocusOpenRef.current = false;
            return;
          }
          pointerRef.current = null;
          scheduleOpen(0);
        }}
        onBlur={closeForFocus}
        onPointerDown={clearTimer}
        onClick={(event) => {
          if (hoverOnly) {
            clearTimer();
            setOpen(false);
            return;
          }
          const target = event.target as HTMLElement;
          if (target.closest('a, button, input, select, textarea')) return;
          pointerRef.current = null;
          clearTimer();
          // Pressing already focused the trigger, so a toggle here would close it.
          setOpen(true);
        }}
        onKeyDown={handleKeyDown}
      >
        {children}
      </div>
      {open && content && (
        <PopoverPanel
          id={panelId}
          label={dialogLabel}
          className={cn(maxWidth, contentClassName)}
          triggerRef={triggerRef}
          panelRef={panelRef}
          pointer={pointerRef.current}
          onDismiss={() => setOpen(false)}
          onStay={clearTimer}
          onLeave={scheduleClose}
          onBlur={closeForFocus}
          onKeyDown={handleKeyDown}
        >
          {content}
        </PopoverPanel>
      )}
    </>
  );
}

export function DetailSection({
  title,
  children,
  className,
}: {
  title?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('space-y-0.5', className)}>
      {title && <div className="text-2xs text-gray-400">{title}</div>}
      {children}
    </div>
  );
}
