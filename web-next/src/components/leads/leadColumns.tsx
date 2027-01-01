import type { ColumnDef } from "@tanstack/react-table";
import { Flame, Star, Ban, PencilLine } from "lucide-react";

import type { LeadSummary } from "@/api/types";
import { TAG_LABELS } from "@/api/types";
import { relativeTs } from "@/lib/format";
import { tagClass } from "@/lib/colors";
import { PlatformBadge, TierBadge, StageBadge } from "@/components/crm/Badges";
import { ebayProfileUrl, isEbayThread } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { DataTableColumnHeader } from "@/components/data-table/DataTableColumnHeader";
import { ListingImage } from "@/components/crm/ListingImage";
import { LeadRowActions } from "./LeadRowActions";
import { PersonalLinks } from "./PersonalLinks";

function ListingThumb({ lead }: { lead: LeadSummary }) {
  return <ListingImage src={lead.listing_photo} className="h-9 w-9" />;
}

export const leadColumns: ColumnDef<LeadSummary, unknown>[] = [
  {
    id: "select",
    enableHiding: false,
    enableSorting: false,
    header: ({ table }) => (
      <Checkbox
        checked={
          table.getIsAllPageRowsSelected() ||
          (table.getIsSomePageRowsSelected() && "indeterminate")
        }
        onCheckedChange={(v) => table.toggleAllPageRowsSelected(!!v)}
        aria-label="Select all on page"
      />
    ),
    cell: ({ row }) => (
      <div onClick={(e) => e.stopPropagation()}>
        <Checkbox
          checked={row.getIsSelected()}
          onCheckedChange={(v) => row.toggleSelected(!!v)}
          aria-label="Select row"
        />
      </div>
    ),
    meta: { cellClassName: "w-8" },
  },
  {
    id: "thumb",
    header: () => null,
    enableHiding: false,
    cell: ({ row }) => <ListingThumb lead={row.original} />,
    meta: { cellClassName: "w-12" },
  },
  {
    accessorKey: "tier",
    header: "Tier",
    meta: { label: "Tier" },
    cell: ({ row }) => <TierBadge tier={row.original.tier} />,
  },
  {
    accessorKey: "pipeline_stage",
    header: ({ column }) => (
      <DataTableColumnHeader column={column} title="Stage" />
    ),
    enableSorting: true,
    meta: { label: "Stage", sortKey: "stage", sortDir: "asc" },
    cell: ({ row }) => <StageBadge stage={row.original.pipeline_stage} />,
  },
  {
    accessorKey: "score",
    header: ({ column }) => (
      <DataTableColumnHeader column={column} title="Score" />
    ),
    enableSorting: true,
    meta: { label: "Score", sortKey: "score", sortDir: "desc" },
    cell: ({ row }) => (
      <span className="font-semibold tabular-nums">
        {row.original.score ?? "—"}
      </span>
    ),
  },
  {
    accessorKey: "buyer_name",
    header: ({ column }) => (
      <DataTableColumnHeader column={column} title="Buyer" />
    ),
    enableSorting: true,
    meta: { label: "Buyer", sortKey: "buyer", sortDir: "asc" },
    cell: ({ row }) => {
      const lead = row.original;
      return (
        <div className="min-w-0">
        <div className="flex items-center gap-1 font-medium">
          {lead.awaiting_reply && (
            <Flame
              className="h-3.5 w-3.5 text-red-500"
              aria-label="Awaiting your reply"
            />
          )}
          {lead.is_favorite && (
            <Star
              className="h-3.5 w-3.5 fill-amber-400 text-amber-400"
              aria-label="Favorite"
            />
          )}
          {lead.is_unserious && (
            <Ban
              className="h-3.5 w-3.5 text-muted-foreground"
              aria-label="Unserious"
            />
          )}
          {lead.has_pending_draft && (
            <PencilLine
              className="h-3.5 w-3.5 text-emerald-600"
              aria-label="Has a draft ready to send"
            />
          )}
          {lead.thread_url?.startsWith("http") ? (
            <a
              href={lead.thread_url}
              target="_blank"
              rel="noreferrer"
              onClick={(e) => e.stopPropagation()}
              className="text-primary hover:underline"
            >
              {lead.buyer_name || "(no name)"}
            </a>
          ) : isEbayThread(lead.thread_url) ? (
            <a
              href={ebayProfileUrl(lead.thread_url) ?? undefined}
              target="_blank"
              rel="noreferrer"
              onClick={(e) => e.stopPropagation()}
              title="eBay buyer profile"
              className="text-primary hover:underline"
            >
              {lead.buyer_name || "(no name)"}
            </a>
          ) : (
            <span>{lead.buyer_name || "(no name)"}</span>
          )}
          <PlatformBadge platform={lead.platform} className="px-1.5 py-0 text-[10px]" />
        </div>
        <PersonalLinks lead={lead} className="mt-0.5" />
        </div>
      );
    },
  },
  {
    accessorKey: "listing_title",
    header: "Listing",
    meta: { label: "Listing", cellClassName: "max-w-[10rem]" },
    cell: ({ row }) => {
      const lead = row.original;
      const title = lead.listing_title || "—";
      return lead.listing_url ? (
        <a
          href={lead.listing_url}
          target="_blank"
          rel="noreferrer"
          onClick={(e) => e.stopPropagation()}
          className="block truncate text-primary hover:underline"
          title={lead.listing_title ?? ""}
        >
          {title}
        </a>
      ) : (
        <span className="block truncate text-muted-foreground" title={title}>
          {title}
        </span>
      );
    },
  },
  {
    accessorKey: "quantity",
    header: ({ column }) => <DataTableColumnHeader column={column} title="Qty" />,
    enableSorting: true,
    meta: { label: "Qty", sortKey: "quantity", sortDir: "desc" },
    cell: ({ row }) => (
      <span className="tabular-nums">{row.original.quantity ?? "—"}</span>
    ),
  },
  {
    id: "location",
    header: "Location",
    meta: { label: "Location" },
    cell: ({ row }) => {
      const { city, state } = row.original;
      return (
        <span className="text-muted-foreground">
          {[city, state].filter(Boolean).join(", ") || "—"}
        </span>
      );
    },
  },
  {
    accessorKey: "last_msg_at",
    header: ({ column }) => (
      <DataTableColumnHeader column={column} title="Last msg" />
    ),
    enableSorting: true,
    meta: { label: "Last msg", sortKey: "last_activity", sortDir: "desc" },
    cell: ({ row }) => (
      <span className="whitespace-nowrap text-xs text-muted-foreground">
        {relativeTs(row.original.last_msg_at)}
      </span>
    ),
  },
  {
    id: "tags",
    header: "Tags",
    meta: { label: "Tags", cellClassName: "max-w-[12rem]" },
    cell: ({ row }) => {
      const tags = row.original.tags ?? [];
      const quoteOwed = row.original.quote_owed;
      if (tags.length === 0 && !quoteOwed)
        return <span className="text-muted-foreground">—</span>;
      return (
        <div className="flex flex-wrap gap-1">
          {quoteOwed && (
            <Badge
              className="bg-yellow-100 font-normal text-yellow-800 dark:bg-yellow-950 dark:text-yellow-300"
              title="Buyer asked for a price and never got the quote"
            >
              ⚑ quote
            </Badge>
          )}
          {tags.slice(0, 2).map((t) => (
            <Badge key={t} className={`font-normal ${tagClass(t)}`}>
              {TAG_LABELS[t as keyof typeof TAG_LABELS] ?? t}
            </Badge>
          ))}
          {tags.length > 2 && (
            <Badge variant="outline" className="font-normal" title={tags.join(", ")}>
              +{tags.length - 2}
            </Badge>
          )}
        </div>
      );
    },
  },
  {
    id: "lists",
    header: "Lists",
    meta: { label: "Lists", cellClassName: "max-w-[12rem]" },
    cell: ({ row }) => {
      const lists = row.original.lists ?? [];
      if (lists.length === 0) return <span className="text-muted-foreground">—</span>;
      return (
        <div className="flex flex-wrap gap-1">
          {lists.slice(0, 2).map((name) => (
            <Badge key={name} variant="secondary" className="font-normal">
              {name}
            </Badge>
          ))}
          {lists.length > 2 && (
            <Badge variant="outline" className="font-normal" title={lists.join(", ")}>
              +{lists.length - 2}
            </Badge>
          )}
        </div>
      );
    },
  },
  {
    accessorKey: "summary",
    header: "Summary",
    meta: { label: "Summary", cellClassName: "max-w-xs" },
    cell: ({ row }) => (
      <span
        className="block truncate text-muted-foreground"
        title={row.original.summary ?? ""}
      >
        {row.original.summary ?? ""}
      </span>
    ),
  },
  {
    id: "actions",
    header: () => null,
    enableHiding: false,
    cell: ({ row }) => <LeadRowActions lead={row.original} />,
    meta: { cellClassName: "w-12" },
  },
];
