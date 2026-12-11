import * as React from "react";
import { PanelRightClose, PanelRightOpen } from "lucide-react";
import type {
  OnChangeFn,
  PaginationState,
  RowSelectionState,
  SortingState,
  VisibilityState,
} from "@tanstack/react-table";

import { useContacts } from "@/api/hooks";
import type { LeadSummary } from "@/api/types";
import { PAGE_SIZE, pageFromParams } from "@/lib/contactsQuery";
import { useLeadFilters } from "@/lib/useLeadFilters";
import { useChatCollapse } from "@/lib/useChatCollapse";
import { useIsMobile } from "@/lib/useMediaQuery";
import { MobileDetailSheet } from "@/components/layout/MobileDetailSheet";
import { DataTable } from "@/components/data-table/DataTable";
import { leadColumns } from "@/components/leads/leadColumns";
import { LeadsToolbar } from "@/components/leads/LeadsToolbar";
import { LeadsBulkBar } from "@/components/leads/LeadsBulkBar";
import { ContactDetailPanel } from "@/components/leads/ContactDetailPanel";
import { Button } from "@/components/ui/button";

// Map between the backend's sort keys and the table column ids.
const COL_TO_SORT: Record<string, string> = {
  score: "score",
  pipeline_stage: "stage",
  buyer_name: "buyer",
  last_msg_at: "last_activity",
  quantity: "quantity",
};
const SORT_TO_COL: Record<string, string> = {
  score: "score",
  stage: "pipeline_stage",
  buyer: "buyer_name",
  last_activity: "last_msg_at",
  quantity: "quantity",
};

export function LeadsPage() {
  const { params, setParams, filters, patch, onReset } = useLeadFilters();
  const selectedId = params.get("sel");
  const page = pageFromParams(params);

  const { data, isFetching } = useContacts(filters);
  const items = data?.items ?? [];
  const total = data?.total ?? 0;

  // --- Select mode -----------------------------------------------------------
  // Selection is keyed by lead id; the cache keeps full rows around so a
  // selection that spans pages can still resolve thread_urls for bulk actions.
  const [rowSelection, setRowSelection] = React.useState<RowSelectionState>({});
  const leadCache = React.useRef(new Map<string, LeadSummary>());
  items.forEach((l) => leadCache.current.set(l.id, l));
  const selectedLeads = React.useMemo(
    () =>
      Object.entries(rowSelection)
        .filter(([, on]) => on)
        .map(([id]) => leadCache.current.get(id))
        .filter((l): l is LeadSummary => !!l),
    [rowSelection]
  );
  const clearSelection = React.useCallback(() => setRowSelection({}), []);

  // Collapsible chat/detail panel — persisted so the table can stay full-width.
  const [chatCollapsed, toggleChat] = useChatCollapse();

  // --- URL writers ----------------------------------------------------------
  const selectLead = React.useCallback(
    (lead: LeadSummary) => {
      // Same customer again → collapse/expand the sidebar but KEEP them
      // selected, so reopening the panel returns to whoever was last.
      if (selectedId === lead.id) {
        toggleChat();
        return;
      }
      // Different customer → select them and make sure the panel is open.
      if (chatCollapsed) toggleChat();
      setParams(
        (prev) => {
          const n = new URLSearchParams(prev);
          n.set("sel", lead.id);
          return n;
        },
        { replace: true }
      );
    },
    [selectedId, chatCollapsed, toggleChat, setParams]
  );

  const clearSel = React.useCallback(() => {
    setParams(
      (prev) => {
        const n = new URLSearchParams(prev);
        n.delete("sel");
        return n;
      },
      { replace: true }
    );
  }, [setParams]);

  const isMobile = useIsMobile();

  // --- TanStack state bridges ------------------------------------------------
  const sorting: SortingState = React.useMemo(() => {
    const col = SORT_TO_COL[filters.sort ?? ""];
    return col ? [{ id: col, desc: (filters.order ?? "desc") !== "asc" }] : [];
  }, [filters.sort, filters.order]);

  const onSortingChange: OnChangeFn<SortingState> = (updater) => {
    const next = typeof updater === "function" ? updater(sorting) : updater;
    const first = next[0];
    if (!first) {
      patch({ sort: "score_qty", order: "desc" });
      return;
    }
    patch({
      sort: COL_TO_SORT[first.id] ?? "score_qty",
      order: first.desc ? "desc" : "asc",
    });
  };

  // Responsive column priority: on narrower windows the chat pane eats into the
  // table, so start the two lowest-priority columns (Summary, Lists) hidden.
  // Both stay reachable from the Columns picker. Seeded once from the initial
  // width so a later resize never overrides an explicit toggle.
  const initialColumnVisibility = React.useMemo<VisibilityState>(() => {
    const vis: VisibilityState = {};
    if (typeof window !== "undefined" && window.innerWidth < 1500) {
      vis.summary = false;
      vis.lists = false;
    }
    return vis;
  }, []);

  const pagination: PaginationState = { pageIndex: page, pageSize: PAGE_SIZE };

  const onPaginationChange: OnChangeFn<PaginationState> = (updater) => {
    const next = typeof updater === "function" ? updater(pagination) : updater;
    setParams(
      (prev) => {
        const n = new URLSearchParams(prev);
        n.set("page", String(next.pageIndex));
        return n;
      },
      { replace: true }
    );
  };

  return (
    <div className="flex h-full">
      <section className="flex min-w-0 flex-1 flex-col bg-background">
        <DataTable<LeadSummary>
          columns={leadColumns}
          data={items}
          rowCount={total}
          getRowId={(l) => l.id}
          sorting={sorting}
          onSortingChange={onSortingChange}
          pagination={pagination}
          onPaginationChange={onPaginationChange}
          rowSelection={rowSelection}
          onRowSelectionChange={setRowSelection}
          initialColumnVisibility={initialColumnVisibility}
          onRowClick={selectLead}
          selectedRowId={selectedId}
          isLoading={isFetching && items.length === 0}
          emptyMessage="No leads match these filters."
          toolbar={(table) => (
            <>
              <LeadsToolbar
                filters={filters}
                onChange={patch}
                onReset={onReset}
                table={table}
                total={total}
                isFetching={isFetching}
              />
              <LeadsBulkBar selected={selectedLeads} onClear={clearSelection} />
            </>
          )}
        />
      </section>

      {/* Customers panel: lead details on top, live chat below. Collapsible so
          the table can go full-width. */}
      <aside
        className={
          chatCollapsed
            ? "hidden w-10 shrink-0 flex-col items-center border-l bg-card pt-2 lg:flex"
            : "hidden w-[clamp(20rem,30%,30rem)] shrink-0 flex-col overflow-hidden border-l bg-card lg:flex"
        }
      >
        <div
          className={
            chatCollapsed ? "" : "flex shrink-0 justify-end border-b px-1 py-0.5"
          }
        >
          <Button
            variant="ghost"
            size="sm"
            onClick={toggleChat}
            title={chatCollapsed ? "Show chat panel" : "Hide chat panel"}
            className="h-7 w-7 p-0"
          >
            {chatCollapsed ? (
              <PanelRightOpen className="h-4 w-4" />
            ) : (
              <PanelRightClose className="h-4 w-4" />
            )}
          </Button>
        </div>
        {!chatCollapsed &&
          (selectedId ? (
            <ContactDetailPanel id={selectedId} embedded />
          ) : (
            <div className="flex h-full items-center justify-center text-muted-foreground">
              Select a customer to respond
            </div>
          ))}
      </aside>

      {/* Mobile: the detail/chat panel becomes a full-screen overlay,
          driven by the same `?sel=` param as the desktop aside. */}
      <MobileDetailSheet
        open={isMobile && !!selectedId}
        onOpenChange={(o) => !o && clearSel()}
        title="Customer"
      >
        {selectedId && <ContactDetailPanel id={selectedId} embedded />}
      </MobileDetailSheet>
    </div>
  );
}
