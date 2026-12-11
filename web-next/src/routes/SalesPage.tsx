import { Fragment, useRef, useState } from "react";
import type { ColumnDef } from "@tanstack/react-table";
import { Paperclip, Plus, X } from "lucide-react";
import { toast } from "sonner";

import {
  useSales,
  useSale,
  useInvoiceActions,
  useAttachmentActions,
  attachmentUrl,
} from "@/api/hooks";
import type { Invoice, SaleSummary } from "@/api/types";
import { currency, formatTs } from "@/lib/format";
import { useIsMobile } from "@/lib/useMediaQuery";
import { MobileDetailSheet } from "@/components/layout/MobileDetailSheet";
import { PageHeader } from "@/components/common/PageHeader";
import { useChatPanel } from "@/components/chat/ChatPanel";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { DataTable } from "@/components/data-table/DataTable";
import { DataTableColumnHeader } from "@/components/data-table/DataTableColumnHeader";

function Attachments({ saleId, invoice }: { saleId: string; invoice: Invoice }) {
  const { upload, remove } = useAttachmentActions(saleId);
  const fileRef = useRef<HTMLInputElement>(null);

  return (
    <div className="mt-1 flex flex-wrap items-center gap-1.5">
      {invoice.attachments.map((a) => (
        <span
          key={a.id}
          className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-xs"
        >
          <a
            href={attachmentUrl(a.id)}
            target="_blank"
            rel="noreferrer"
            className="text-primary hover:underline"
          >
            📎 {a.filename}
          </a>
          <button
            onClick={() => remove.mutate(a.id)}
            className="text-muted-foreground hover:text-destructive"
            title="Remove attachment"
          >
            <X className="h-3 w-3" />
          </button>
        </span>
      ))}
      <input
        ref={fileRef}
        type="file"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) upload.mutate({ invoiceId: invoice.invoice_id, file: f });
          if (fileRef.current) fileRef.current.value = "";
        }}
      />
      <Button
        variant="outline"
        size="sm"
        className="h-6 gap-1 border-dashed px-1.5 text-xs"
        onClick={() => fileRef.current?.click()}
        disabled={upload.isPending}
      >
        <Paperclip className="h-3 w-3" />
        {upload.isPending ? "Uploading…" : "Attach"}
      </Button>
    </div>
  );
}

function SaleDetailPane({ id }: { id: string }) {
  const { data: sale } = useSale(id);
  const { add, remove } = useInvoiceActions();
  const { open: openChat } = useChatPanel();
  const [form, setForm] = useState({ amount: "", quantity: "", notes: "", custom_id: "" });

  if (!sale) return <div className="p-4 text-muted-foreground">Loading…</div>;

  const submit = () => {
    add.mutate(
      {
        id,
        body: {
          amount: Number(form.amount) || 0,
          quantity: Number(form.quantity) || 0,
          notes: form.notes,
          custom_id: form.custom_id,
        },
      },
      { onSuccess: () => toast.success("Invoice saved") }
    );
    setForm({ amount: "", quantity: "", notes: "", custom_id: "" });
  };

  return (
    <div className="overflow-auto p-5">
      <div className="flex items-start justify-between gap-2">
        <h2 className="text-base font-bold">💵 {sale.buyer_name || "(no name)"}</h2>
        <Button
          variant="ghost"
          size="sm"
          className="shrink-0"
          onClick={() => openChat(id)}
          title="Open the live chat for this buyer"
        >
          💬 Chat
        </Button>
      </div>
      {sale.listing_title && (
        <div className="mb-3 text-sm text-muted-foreground">{sale.listing_title}</div>
      )}

      <div className="mb-4 space-y-2">
        {sale.invoices.map((inv) => (
          <Fragment key={inv.invoice_id}>
            <div className="rounded-lg border p-2.5">
              <div className="flex items-center justify-between text-sm">
                <span className="font-mono text-xs text-muted-foreground">
                  {inv.custom_id || inv.invoice_id}
                </span>
                <button
                  onClick={() => remove.mutate({ invoiceId: inv.invoice_id, id })}
                  className="text-xs text-destructive hover:underline"
                >
                  delete
                </button>
              </div>
              <div className="mt-1 flex gap-4 text-sm">
                <span className="font-semibold">{currency(inv.amount)}</span>
                <span className="text-muted-foreground">{inv.quantity ?? "—"} units</span>
                <span className="text-xs text-muted-foreground">{inv.date ?? "—"}</span>
              </div>
              <Attachments saleId={id} invoice={inv} />
            </div>
          </Fragment>
        ))}
        {sale.invoices.length === 0 && (
          <p className="text-sm text-muted-foreground">No invoices yet.</p>
        )}
      </div>

      <Separator className="my-4" />

      <div className="rounded-lg border p-3">
        <div className="mb-2 text-xs font-semibold uppercase text-muted-foreground">
          Add invoice
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div className="space-y-1">
            <Label className="text-xs">Amount</Label>
            <Input
              type="number"
              value={form.amount}
              onChange={(e) => setForm({ ...form, amount: e.target.value })}
              className="h-8"
            />
          </div>
          <div className="space-y-1">
            <Label className="text-xs">Quantity</Label>
            <Input
              type="number"
              value={form.quantity}
              onChange={(e) => setForm({ ...form, quantity: e.target.value })}
              className="h-8"
            />
          </div>
          <div className="space-y-1">
            <Label className="text-xs">Custom ID</Label>
            <Input
              value={form.custom_id}
              onChange={(e) => setForm({ ...form, custom_id: e.target.value })}
              className="h-8"
            />
          </div>
          <div className="space-y-1">
            <Label className="text-xs">Notes</Label>
            <Input
              value={form.notes}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
              className="h-8"
            />
          </div>
        </div>
        <Button
          onClick={submit}
          disabled={add.isPending}
          size="sm"
          className="mt-3 gap-2"
        >
          <Plus className="h-4 w-4" />
          {add.isPending ? "Saving…" : "Save invoice"}
        </Button>
      </div>
    </div>
  );
}

const columns: ColumnDef<SaleSummary, unknown>[] = [
  {
    accessorKey: "buyer_name",
    header: ({ column }) => <DataTableColumnHeader column={column} title="Buyer" />,
    enableSorting: true,
    meta: { label: "Buyer", sortKey: "buyer_name", sortDir: "asc" },
    cell: ({ row }) => (
      <span className="font-medium">{row.original.buyer_name || "(no name)"}</span>
    ),
  },
  {
    id: "listing",
    header: "Listing",
    meta: { label: "Listing" },
    cell: ({ row }) => (
      <span className="text-muted-foreground">
        {row.original.listing_title || row.original.lot_title || "—"}
      </span>
    ),
  },
  {
    accessorKey: "revenue",
    header: ({ column }) => <DataTableColumnHeader column={column} title="Revenue" />,
    enableSorting: true,
    meta: { label: "Revenue", sortKey: "revenue", sortDir: "desc" },
    cell: ({ row }) => <span className="tabular-nums">{currency(row.original.revenue)}</span>,
  },
  {
    accessorKey: "units",
    header: ({ column }) => <DataTableColumnHeader column={column} title="Units" />,
    enableSorting: true,
    meta: { label: "Units", sortKey: "units", sortDir: "desc" },
    cell: ({ row }) => <span className="tabular-nums">{row.original.units}</span>,
  },
  {
    accessorKey: "sold_at",
    header: ({ column }) => <DataTableColumnHeader column={column} title="Sold" />,
    enableSorting: true,
    meta: { label: "Sold", sortKey: "sold_at", sortDir: "desc" },
    cell: ({ row }) => (
      <span className="whitespace-nowrap text-xs text-muted-foreground">
        {formatTs(row.original.sold_at)}
      </span>
    ),
  },
];

export function SalesPage() {
  const { data, isLoading } = useSales();
  const [selected, setSelected] = useState<string | null>(null);
  const isMobile = useIsMobile();
  const items = data?.items ?? [];

  return (
    <div className="flex h-full">
      <section className="flex min-w-0 flex-1 flex-col">
        <PageHeader
          title="💵 Sales"
          description={
            <span className="flex flex-wrap gap-x-4 gap-y-1">
              <span>{data?.customers ?? 0} customers</span>
              <span>{currency(data?.revenue)} revenue</span>
              <span>{data?.units ?? 0} units</span>
              <span>{data?.total_invoices ?? 0} invoices</span>
            </span>
          }
        />
        <div className="min-h-0 flex-1">
          <DataTable<SaleSummary>
            columns={columns}
            data={items}
            getRowId={(s) => s.id}
            manual={false}
            pageSize={50}
            onRowClick={(s) => setSelected(s.id)}
            selectedRowId={selected}
            isLoading={isLoading}
            emptyMessage="No sales recorded yet. Mark a lead as sold from its detail pane."
          />
        </div>
      </section>
      <aside className="hidden w-[clamp(20rem,28%,28rem)] shrink-0 overflow-auto border-l bg-card lg:block">
        {selected ? (
          <SaleDetailPane id={selected} />
        ) : (
          <div className="flex h-full items-center justify-center text-muted-foreground">
            Select a sale
          </div>
        )}
      </aside>

      {/* Mobile: invoice detail becomes a full-screen overlay. */}
      <MobileDetailSheet
        open={isMobile && !!selected}
        onOpenChange={(o) => !o && setSelected(null)}
        title="Sale"
      >
        {selected && (
          <div className="min-h-0 flex-1 overflow-auto">
            <SaleDetailPane id={selected} />
          </div>
        )}
      </MobileDetailSheet>
    </div>
  );
}
