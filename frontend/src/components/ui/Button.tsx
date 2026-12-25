import { cn } from '@/lib/utils';
import { ButtonHTMLAttributes, forwardRef } from 'react';

interface ButtonStyle {
  variant?: 'primary' | 'secondary';
  size?: 'sm' | 'md';
}

/** Button appearance, also used by links that act as page actions. */
export function buttonClass({ variant = 'secondary', size = 'md' }: ButtonStyle = {}): string {
  return cn(
    'inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md border text-sm font-medium no-underline transition-colors hover:no-underline',
    'disabled:pointer-events-none disabled:opacity-50',
    variant === 'primary'
      ? 'border-black bg-black text-white hover:bg-gray-800'
      : 'border-gray-300 bg-white text-gray-900 hover:bg-gray-100',
    size === 'sm' ? 'h-8 px-3' : 'h-9 px-4',
  );
}

export const Button = forwardRef<HTMLButtonElement, ButtonHTMLAttributes<HTMLButtonElement> & ButtonStyle>(
  ({ className, variant = 'primary', size, ...props }, ref) => (
    <button ref={ref} className={cn(buttonClass({ variant, size }), className)} {...props} />
  ),
);

Button.displayName = 'Button';
