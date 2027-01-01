import type { Column } from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";

import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

interface Props<TData, TValue> {
  column: Column<TData, TValue>;
  title: string;
  className?: string;
}

/**
 * Sortable header. The list is sorted server-side with fixed sort keys, so a
 * column opts in by declaring `meta.sortKey`; clicking selects that key (single
 * direction — `meta.sortDir`, default desc). The page maps the resulting
 * sorting state to the API `sort` param.
 */
export function DataTableColumnHeader<TData, TValue>({
  column,
  title,
  className,
}: Props<TData, TValue>) {
  const sortKey = column.columnDef.meta?.sortKey;
  if (!column.getCanSort() || !sortKey) {
    return <div className={cn(className)}>{title}</div>;
  }

  const preferDesc = (column.columnDef.meta?.sortDir ?? "desc") === "desc";
  const sorted = column.getIsSorted(); // "asc" | "desc" | false

  const onClick = () => {
    if (!sorted) column.toggleSorting(preferDesc); // first click → preferred dir
    else column.toggleSorting(sorted === "asc"); // otherwise flip
  };

  return (
    <Button
      variant="ghost"
      size="sm"
      onClick={onClick}
      className={cn(
        "-ml-2 h-8 gap-1 px-2",
        sorted ? "text-foreground" : "text-muted-foreground",
        className
      )}
      data-active={!!sorted}
    >
      <span>{title}</span>
      {sorted === "asc" ? (
        <ArrowUp className="h-3.5 w-3.5" />
      ) : sorted === "desc" ? (
        <ArrowDown className="h-3.5 w-3.5" />
      ) : (
        <ChevronsUpDown className="h-3.5 w-3.5 opacity-50" />
      )}
    </Button>
  );
}
