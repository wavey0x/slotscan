export function DataQuality({ warnings }: { warnings: string[] }) {
  if (warnings.length === 0) return null;

  return (
    <details className="mb-4 rounded-lg border border-amber-600/30 px-4 py-2 text-sm text-gray-500">
      <summary className="cursor-pointer text-amber-700 dark:text-amber-400">
        Data quality · {warnings.length} {warnings.length === 1 ? 'notice' : 'notices'}
      </summary>
      <ul className="mt-1.5 space-y-0.5">
        {warnings.map((warning) => <li key={warning}>{warning}</li>)}
      </ul>
    </details>
  );
}
