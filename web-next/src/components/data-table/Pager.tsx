import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/button";

/**
 * Minimal Prev/Next pager for offset-paged lists that don't expose an exact
 * total (the poller event log + activity feed). Shows the current page and a
 * range hint; `canNext` is driven by the caller (a full page returned, or the
 * API's `has_more`). For tables with a known total, use DataTablePagination.
 */
export function Pager({
  page,
  canPrev,
  canNext,
  onPrev,
  onNext,
  label,
  busy,
}: {
  page: number;
  canPrev: boolean;
  canNext: boolean;
  onPrev: () => void;
  onNext: () => void;
  /** Left-side text; defaults to "Page N". */
  label?: string;
  /** Disables both buttons while a fetch is in flight. */
  busy?: boolean;
}) {
  return (
    <div className="flex items-center justify-between gap-4 border-t px-1 pt-2 text-sm text-muted-foreground">
      <span>{label ?? `Page ${page + 1}`}</span>
      <div className="flex items-center gap-1">
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1 px-2"
          onClick={onPrev}
          disabled={!canPrev || busy}
        >
          <ChevronLeft className="h-4 w-4" />
          Prev
        </Button>
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1 px-2"
          onClick={onNext}
          disabled={!canNext || busy}
        >
          Next
          <ChevronRight className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}
