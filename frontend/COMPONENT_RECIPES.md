# Frontend component recipes

The product and interaction architecture lives in [`../UX.md`](../UX.md). This file is the short implementation reference.

- Use `PageFrame` with `form` for lookup states and `data` for layouts and transaction evidence.
- Use `EntityHeader` with `StatusPill`, `MetadataItem`, and `ExplorerButton` for a page's identity, and `Toolbar` with `FilterInput` and `ViewSwitch` for its controls. Links that act as page actions take `buttonClass`.
- Use `Notice` for a result that is empty, unavailable, or failed.
- Use `DataTable` for semantic data tables. Put column widths on header cells.
- Derive transaction rows with `lib/transaction-view.ts`: `orderedWrites`, then `groupInOrder` or `groupByContract`. `WriteTable` renders both, and `SlotDetail` holds everything a row leaves out.
- Derive transaction storage identity with `deriveStorageIdentity`; never assemble variable/type/qualifier order per surface. Render a path in a row with `StoragePath` and in full with `FullStoragePath`, where eligible keys copy individually.
- Name addresses through `useAddressLabel`. `AddressNamesProvider` supplies the contracts of a transaction; without it addresses only shorten.
- Format every physical slot, range, root, and byte extent with `formatStorageLocation`, then render ordinary location cells with `StorageLocationCell`. Keep the full canonical slot reachable through its disclosure, and never couple location notation to the Decoded/Hex value mode.
- Derive and render individual storage values with `CompactValue`; it owns decoded/hex selection, digit grouping, compact display, address names, full disclosure, and exact copy behavior.
- Draw a storage word with `ByteWord`, only inside a detail panel.
- Read and set the Decoded/Hex choice with `useValueMode`, which keeps it in the URL.
- Use `CopyButton` for reusable values, not variable, field, struct, or type names. Give it a specific label and the complete underlying value.
- Use `DetailPopover` for supplemental full values and evidence. Required information must remain available by focus or click. Its `hoverOnly` mode is for content inside a row whose own detail panel offers the same evidence to keyboard and touch.
- Keep ordinary research data grayscale. Reserve amber for incomplete or reverted evidence and red for failure.
- Preserve primary table evidence on narrow screens. Secondary columns may collapse only when the same evidence remains available through row disclosure; otherwise use table-local horizontal scrolling.
