import type { RowData } from "@tanstack/react-table";

// Extra per-column metadata our DataTable understands. Because the list is
// sorted server-side (fixed sort keys in db/repositories/contacts.py::_SORTS),
// a sortable column declares which backend `sort` key it maps to and the
// inherent direction that key sorts in (so the header arrow tells the truth).
declare module "@tanstack/react-table" {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  interface ColumnMeta<TData extends RowData, TValue> {
    sortKey?: string;
    sortDir?: "asc" | "desc";
    /** Human label for the column-visibility menu (when header isn't a string). */
    label?: string;
    headerClassName?: string;
    cellClassName?: string;
  }
}
