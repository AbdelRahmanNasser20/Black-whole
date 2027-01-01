import type { Table } from "@tanstack/react-table";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/button";

/**
 * Compact pager bound to a server-paginated table. `rowCount` is the total
 * across all pages (from the API); the table is in `manualPagination` mode.
 */
export function DataTablePagination<TData>({
  table,
  rowCount,
}: {
  table: Table<TData>;
  rowCount: number;
}) {
  const { pageIndex, pageSize } = table.getState().pagination;
  const start = rowCount === 0 ? 0 : pageIndex * pageSize + 1;
  const end = Math.min((pageIndex + 1) * pageSize, rowCount);

  return (
    <div className="flex items-center justify-between gap-4 border-t px-4 py-2 text-sm text-muted-foreground">
      <span>
        {rowCount === 0 ? (
          "No results"
        ) : (
          <>
            <span className="font-medium text-foreground">
              {start}–{end}
            </span>{" "}
            of {rowCount.toLocaleString()}
          </>
        )}
      </span>
      <div className="flex items-center gap-1">
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1 px-2"
          onClick={() => table.previousPage()}
          disabled={!table.getCanPreviousPage()}
        >
          <ChevronLeft className="h-4 w-4" />
          Prev
        </Button>
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1 px-2"
          onClick={() => table.nextPage()}
          disabled={!table.getCanNextPage()}
        >
          Next
          <ChevronRight className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}
