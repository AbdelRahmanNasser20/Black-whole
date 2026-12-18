import type { Table } from "@tanstack/react-table";
import { SlidersHorizontal } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

/** Column show/hide menu. Reads the human title from the column's `meta` or id. */
export function DataTableViewOptions<TData>({
  table,
}: {
  table: Table<TData>;
}) {
  // Any hideable column with a human label is toggleable — including
  // display-only columns (id-only, no accessorFn) like "lists"/"location".
  const columns = table
    .getAllColumns()
    .filter(
      (c) =>
        c.getCanHide() &&
        (c.columnDef.meta?.label != null ||
          typeof c.columnDef.header === "string")
    );

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm" className="ml-auto h-8 gap-2">
          <SlidersHorizontal className="h-3.5 w-3.5" />
          Columns
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-44">
        <DropdownMenuLabel>Toggle columns</DropdownMenuLabel>
        <DropdownMenuSeparator />
        {columns.map((column) => {
          const label =
            column.columnDef.meta?.label ??
            (typeof column.columnDef.header === "string"
              ? column.columnDef.header
              : column.id);
          return (
            <DropdownMenuCheckboxItem
              key={column.id}
              className="capitalize"
              checked={column.getIsVisible()}
              onCheckedChange={(value) => column.toggleVisibility(!!value)}
            >
              {label}
            </DropdownMenuCheckboxItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
