import * as React from "react";
import type { ColumnDef, Table as TableInstance } from "@tanstack/react-table";
import { Columns2 } from "lucide-react";

import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/data-table/DataTable";
import { DataTableViewOptions } from "@/components/data-table/DataTableViewOptions";
import { useChatPanel } from "@/components/chat/ChatPanel";
import { useQueueView } from "@/api/hooks";
import { contactId, relativeTs } from "@/lib/format";
import type { QueueCommand, QueueDraft } from "@/api/types";

// Status chip colors, in the spirit of ActivityFeed's level colors.
const STATUS_COLOR: Record<string, string> = {
  pending: "text-muted-foreground",
  running: "text-blue-600",
  done: "text-emerald-600",
  failed: "text-red-600",
};

function StatusChip({ status }: { status: string }) {
  return (
    <span className={`font-medium ${STATUS_COLOR[status] ?? "text-foreground"}`}>
      {status}
    </span>
  );
}

function RelTime({ ts }: { ts: string | null }) {
  return (
    <span className="whitespace-nowrap text-muted-foreground">
      {ts ? relativeTs(ts) : "—"}
    </span>
  );
}

// Buyer name → opens the global chat panel; compare icon → side-by-side.
// No contact (missing name) falls back to the raw thread link.
function BuyerCell({
  threadUrl,
  buyerName,
}: {
  threadUrl: string | null;
  buyerName: string | null;
}) {
  const { open, openCompare } = useChatPanel();

  if (buyerName && threadUrl) {
    const id = contactId(threadUrl);
    return (
      <span className="inline-flex items-center gap-1 font-medium">
        <button
          type="button"
          className="hover:underline"
          onClick={() => open(id)}
        >
          {buyerName}
        </button>
        <button
          type="button"
          title="Compare side-by-side"
          className="text-muted-foreground hover:text-foreground"
          onClick={() => openCompare(id)}
        >
          <Columns2 className="h-3.5 w-3.5" />
        </button>
      </span>
    );
  }

  if (threadUrl) {
    return (
      <a
        href={threadUrl}
        target="_blank"
        rel="noreferrer"
        className="block max-w-[12rem] truncate text-primary hover:underline"
        title={threadUrl}
      >
        {threadUrl}
      </a>
    );
  }

  return <span className="text-muted-foreground">—</span>;
}

function ListingCell({ title }: { title: string | null }) {
  return title ? (
    <span className="block max-w-[12rem] truncate" title={title}>
      {title}
    </span>
  ) : (
    <span className="text-muted-foreground">—</span>
  );
}

// --- Column defs -----------------------------------------------------------

const draftColumns: ColumnDef<QueueDraft, unknown>[] = [
  {
    id: "buyer",
    header: "Buyer",
    meta: { label: "Buyer" },
    cell: ({ row }) => (
      <BuyerCell
        threadUrl={row.original.thread_url}
        buyerName={row.original.buyer_name}
      />
    ),
  },
  {
    accessorKey: "listing_title",
    header: "Listing",
    meta: { label: "Listing" },
    cell: ({ row }) => <ListingCell title={row.original.listing_title} />,
  },
  {
    id: "trigger",
    header: "Trigger / rule",
    meta: { label: "Trigger / rule" },
    cell: ({ row }) => {
      const { trigger, rule_id } = row.original;
      if (!trigger && !rule_id)
        return <span className="text-muted-foreground">—</span>;
      return (
        <span className="inline-flex items-center gap-1.5">
          {trigger && <span>{trigger}</span>}
          {rule_id && (
            <Badge variant="outline" className="text-[10px] font-normal">
              {rule_id}
            </Badge>
          )}
        </span>
      );
    },
  },
  {
    accessorKey: "drafted_at",
    header: "Drafted",
    meta: { label: "Drafted" },
    cell: ({ row }) => <RelTime ts={row.original.drafted_at} />,
  },
  {
    accessorKey: "needs_seller",
    header: "Needs seller",
    meta: { label: "Needs seller" },
    cell: ({ row }) =>
      row.original.needs_seller ? (
        <Badge className="bg-amber-100 font-normal text-amber-800 dark:bg-amber-950 dark:text-amber-300">
          needs seller
        </Badge>
      ) : (
        <span className="text-muted-foreground">—</span>
      ),
  },
  {
    accessorKey: "draft_preview",
    header: "Preview",
    meta: { label: "Preview", cellClassName: "max-w-sm" },
    cell: ({ row }) => {
      const text = row.original.draft_preview;
      return text ? (
        <span
          className="block truncate text-muted-foreground"
          title={text}
        >
          {text}
        </span>
      ) : (
        <span className="text-muted-foreground">—</span>
      );
    },
  },
];

const commandColumns: ColumnDef<QueueCommand, unknown>[] = [
  {
    accessorKey: "kind",
    header: "Kind",
    meta: { label: "Kind" },
    cell: ({ row }) => <span className="font-medium">{row.original.kind}</span>,
  },
  {
    accessorKey: "status",
    header: "Status",
    meta: { label: "Status" },
    cell: ({ row }) => <StatusChip status={row.original.status} />,
  },
  {
    id: "buyer",
    header: "Buyer",
    meta: { label: "Buyer" },
    cell: ({ row }) => (
      <BuyerCell
        threadUrl={row.original.thread_url}
        buyerName={row.original.buyer_name}
      />
    ),
  },
  {
    accessorKey: "listing_title",
    header: "Listing",
    meta: { label: "Listing" },
    cell: ({ row }) => <ListingCell title={row.original.listing_title} />,
  },
  {
    accessorKey: "requested_at",
    header: "Requested",
    meta: { label: "Requested" },
    cell: ({ row }) => <RelTime ts={row.original.requested_at} />,
  },
  {
    accessorKey: "started_at",
    header: "Started",
    meta: { label: "Started" },
    cell: ({ row }) => <RelTime ts={row.original.started_at} />,
  },
  {
    accessorKey: "finished_at",
    header: "Finished",
    meta: { label: "Finished" },
    cell: ({ row }) => <RelTime ts={row.original.finished_at} />,
  },
  {
    accessorKey: "error",
    header: "Error",
    meta: { label: "Error" },
    cell: ({ row }) =>
      row.original.error ? (
        <span
          className="block max-w-[16rem] truncate text-red-600"
          title={row.original.error}
        >
          {row.original.error}
        </span>
      ) : (
        <span className="text-muted-foreground">—</span>
      ),
  },
  {
    id: "params",
    header: "Params",
    meta: { label: "Params" },
    cell: ({ row }) => {
      const detail = row.original.detail;
      return detail && Object.keys(detail).length ? (
        <details>
          <summary className="cursor-pointer text-muted-foreground">
            params
          </summary>
          <pre className="mt-1 whitespace-pre-wrap font-mono text-[11px] text-muted-foreground">
            {JSON.stringify(detail, null, 2)}
          </pre>
        </details>
      ) : (
        <span className="text-muted-foreground">—</span>
      );
    },
  },
];

// Restore column visibility from localStorage on mount, save on change.
// Rendered inside the table toolbar so it shares the live table instance.
function PersistColumns<TData>({
  table,
  storageKey,
}: {
  table: TableInstance<TData>;
  storageKey: string;
}) {
  const visibility = table.getState().columnVisibility;
  const first = React.useRef(true);

  React.useEffect(() => {
    const raw = localStorage.getItem(storageKey);
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          table.setColumnVisibility(parsed);
        }
      } catch {
        /* ignore malformed persisted state */
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  React.useEffect(() => {
    // Skip the initial (empty) state so we don't clobber the restore above.
    if (first.current) {
      first.current = false;
      return;
    }
    localStorage.setItem(storageKey, JSON.stringify(visibility));
  }, [visibility, storageKey]);

  return null;
}

function QueueTableCard<TData>({
  title,
  count,
  columns,
  data,
  getRowId,
  storageKey,
  emptyMessage,
}: {
  title: string;
  count: number;
  columns: ColumnDef<TData, unknown>[];
  data: TData[];
  getRowId: (row: TData) => string;
  storageKey: string;
  emptyMessage: string;
}) {
  return (
    <Card className="p-4">
      <div className="mb-3 text-sm font-medium">
        {title} <span className="text-muted-foreground">({count})</span>
      </div>
      <DataTable<TData>
        columns={columns}
        data={data}
        getRowId={getRowId}
        manual={false}
        paginated={false}
        pageSize={500}
        emptyMessage={emptyMessage}
        toolbar={(table) => (
          <div className="flex items-center justify-end pb-2">
            <PersistColumns table={table} storageKey={storageKey} />
            <DataTableViewOptions table={table} />
          </div>
        )}
      />
    </Card>
  );
}

export function QueuePanel() {
  const { data } = useQueueView();
  const drafts = data?.drafts ?? [];
  const commands = data?.items ?? [];

  return (
    <div className="space-y-4">
      <QueueTableCard<QueueDraft>
        title="Waiting for your approval"
        count={drafts.length}
        columns={draftColumns}
        data={drafts}
        getRowId={(d) => d.thread_url}
        storageKey="queue-drafts-cols"
        emptyMessage="Nothing waiting for your approval."
      />
      <QueueTableCard<QueueCommand>
        title="Poller commands"
        count={commands.length}
        columns={commandColumns}
        data={commands}
        getRowId={(c) => c.id}
        storageKey="queue-commands-cols"
        emptyMessage="Queue is empty — the poller is idle."
      />
    </div>
  );
}
