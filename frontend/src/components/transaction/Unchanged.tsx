/** Marks a write that stored what was already there, where a change has its arrow. */
export function Unchanged() {
  return (
    <span role="img" aria-label="No change" title="No change" className="text-gray-400" data-testid="value-unchanged">
      =
    </span>
  );
}
