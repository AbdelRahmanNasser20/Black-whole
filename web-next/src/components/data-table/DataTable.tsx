import * as React from "react";
import {
  type ColumnDef,
  type OnChangeFn,
  type PaginationState,
  type RowSelectionState,
  type SortingState,
  type Table as TableInstance,
  type VisibilityState,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
} from "@tanstack/react-table";

import { cn } from "@/lib/utils";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Skeleton } from "@/components/ui/skeleton";
import { DataTablePagination } from "./DataTablePagination";

export interface DataTableProps<TData> {
  columns: ColumnDef<TData, unknown>[];
  data: TData[];
  getRowId: (row: TData) => string;

  /**
   * `true` (default) = server-driven: caller controls sorting/pagination and
   * passes `rowCount`. `false` = client-driven: the table sorts/filters/paginates
   * its own copy of `data`.
   */
  manual?: boolean;
  /** Total rows across all pages (server count). Manual mode only. */
  rowCount?: number;

  // Controlled state (manual mode). Omit for client mode (internal state).
  sorting?: SortingState;
  onSortingChange?: OnChangeFn<SortingState>;
  pagination?: PaginationState;
  onPaginationChange?: OnChangeFn<PaginationState>;

  // Row selection (select mode). Omit to disable selection entirely.
  rowSelection?: RowSelectionState;
  onRowSelectionChange?: OnChangeFn<RowSelectionState>;

  /** Client-mode global filter string (matches across all columns). */
  globalFilter?: string;
  /**
   * Seeds which columns start hidden (id -> false). Used for responsive column
   * priority: narrow layouts hide low-priority columns by default so the table
   * shows its key columns without truncating into the horizontal scroll. Users
   * can still re-enable any column via the Columns picker (it stays reachable).
   * Applied once as the initial state, so later resizes don't fight user toggles.
   */
  initialColumnVisibility?: VisibilityState;
  /** Client-mode initial page size. */
  pageSize?: number;
  /** Hide the pagination footer entirely. */
  paginated?: boolean;

  // UX.
  onRowClick?: (row: TData) => void;
  selectedRowId?: string | null;
  isLoading?: boolean;
  emptyMessage?: string;
  toolbar?: (table: TableInstance<TData>) => React.ReactNode;
}

export function DataTable<TData>({
  columns,
  data,
  getRowId,
  manual = true,
  rowCount,
  sorting,
  onSortingChange,
  pagination,
  onPaginationChange,
  rowSelection,
  onRowSelectionChange,
  globalFilter,
  initialColumnVisibility,
  pageSize = 25,
  paginated = true,
  onRowClick,
  selectedRowId,
  isLoading,
  emptyMessage = "No results.",
  toolbar,
}: DataTableProps<TData>) {
  const [columnVisibility, setColumnVisibility] =
    React.useState<VisibilityState>(initialColumnVisibility ?? {});
  const [intSorting, setIntSorting] = React.useState<SortingState>([]);
  const [intPagination, setIntPagination] = React.useState<PaginationState>({
    pageIndex: 0,
    pageSize,
  });

  const sortingState = sorting ?? intSorting;
  const paginationState = pagination ?? intPagination;

  const table = useReactTable({
    data,
    columns,
    getRowId,
    state: {
      sorting: sortingState,
      pagination: paginationState,
      columnVisibility,
      globalFilter: globalFilter ?? "",
      rowSelection: rowSelection ?? {},
    },
    enableRowSelection: !!onRowSelectionChange,
    onRowSelectionChange,
    onSortingChange: onSortingChange ?? setIntSorting,
    onPaginationChange: onPaginationChange ?? setIntPagination,
    onColumnVisibilityChange: setColumnVisibility,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    manualSorting: manual,
    manualPagination: manual,
    manualFiltering: manual,
    enableSortingRemoval: false,
    rowCount: manual ? rowCount : undefined,
  });

  const total = manual
    ? rowCount ?? 0
    : table.getFilteredRowModel().rows.length;
  const colCount = table.getAllLeafColumns().length;

  return (
    <div className="flex h-full min-h-0 flex-col">
      {toolbar && <div className="shrink-0">{toolbar(table)}</div>}

      <div className="min-h-0 flex-1 overflow-auto">
        {/* min-width keeps columns readable on phones; the parent scrolls
            horizontally on touch instead of squishing cells. */}
        <Table className="min-w-[760px]">
          <TableHeader className="sticky top-0 z-10 bg-background">
            {table.getHeaderGroups().map((hg) => (
              <TableRow key={hg.id} className="hover:bg-transparent">
                {hg.headers.map((header) => (
                  <TableHead
                    key={header.id}
                    className={cn(
                      "whitespace-nowrap",
                      header.column.columnDef.meta?.headerClassName
                    )}
                  >
                    {header.isPlaceholder
                      ? null
                      : flexRender(
                          header.column.columnDef.header,
                          header.getContext()
                        )}
                  </TableHead>
                ))}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {isLoading ? (
              Array.from({ length: 8 }).map((_, i) => (
                <TableRow key={`sk-${i}`} className="hover:bg-transparent">
                  {Array.from({ length: colCount }).map((__, j) => (
                    <TableCell key={j}>
                      <Skeleton className="h-4 w-full" />
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : table.getRowModel().rows.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell
                  colSpan={colCount}
                  className="h-32 text-center text-muted-foreground"
                >
                  {emptyMessage}
                </TableCell>
              </TableRow>
            ) : (
              table.getRowModel().rows.map((row) => (
                <TableRow
                  key={row.id}
                  data-state={selectedRowId === row.id ? "selected" : undefined}
                  onClick={onRowClick ? () => onRowClick(row.original) : undefined}
                  className={cn(onRowClick && "cursor-pointer")}
                >
                  {row.getVisibleCells().map((cell) => (
                    <TableCell
                      key={cell.id}
                      className={cn(cell.column.columnDef.meta?.cellClassName)}
                    >
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>

      {paginated && (
        <div className="shrink-0">
          <DataTablePagination table={table} rowCount={total} />
        </div>
      )}
    </div>
  );
}
