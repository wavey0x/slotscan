import { ReactNode } from 'react';

export function PageFrame({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto w-full max-w-[84rem] px-4 pb-16 pt-6 sm:px-6">
      {children}
    </div>
  );
}

/** Keep both entry forms in place while leaving reports the full page width. */
export function FormSection({ title, description, children }: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <div className="mx-auto max-w-[40rem] pt-6 sm:pt-[clamp(1.5rem,8svh,5rem)]">
      <h1 className="text-xl font-semibold tracking-tight text-gray-900 min-[360px]:text-2xl sm:text-[28px] sm:leading-9">
        {title}
      </h1>
      <p className="mb-6 mt-1.5 min-h-[3em] text-balance text-gray-500 min-[480px]:min-h-0 sm:text-base">
        {description}
      </p>
      {children}
    </div>
  );
}
