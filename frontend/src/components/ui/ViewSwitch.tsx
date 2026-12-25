import { cn } from '@/lib/utils';

export function ViewSwitch<T extends string>({
  label,
  value,
  options,
  onChange,
  className,
}: {
  label: string;
  value: T;
  options: readonly { value: T; label: string; disabled?: boolean }[];
  onChange: (value: T) => void;
  className?: string;
}) {
  return (
    <div
      className={cn('inline-flex h-[30px] shrink-0 rounded-md bg-gray-100 p-0.5', className)}
      role="group"
      aria-label={label}
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          disabled={option.disabled}
          onClick={() => onChange(option.value)}
          className={cn(
            'flex-1 whitespace-nowrap rounded px-2.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40',
            value === option.value
              ? 'bg-white text-gray-900 shadow-[0_0_0_1px_rgb(var(--color-gray-300))] dark:bg-gray-300'
              : 'text-gray-500 hover:text-gray-900',
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
