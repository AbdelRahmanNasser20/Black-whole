import * as React from "react";
import type { Table as TableInstance } from "@tanstack/react-table";
import { Search, X } from "lucide-react";

import type { ContactFilters, LeadSummary, Tier } from "@/api/types";
import { CONTACT_TAGS, TAG_LABELS } from "@/api/types";
import { useStageMeta } from "@/lib/stages";
import { useLists, useStats } from "@/api/hooks";
import { activeFilterCount } from "@/lib/contactsQuery";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  DataTableFacetedFilter,
  type FacetOption,
} from "@/components/data-table/DataTableFacetedFilter";
import { DataTableViewOptions } from "@/components/data-table/DataTableViewOptions";
import { LeadsFilterSheet } from "./LeadsFilterSheet";

// Advanced-filter fields, cleared together from the Filters sheet.
const ADVANCED_KEYS: (keyof ContactFilters)[] = [
  "state", "min_score", "max_score", "min_qty", "max_qty", "loc", "listing",
  "platform", "owner", "activity_from", "activity_to", "has_phone",
  "has_email", "has_red_flags", "has_pending_draft", "include_hidden",
];

const TIERS: Tier[] = ["hot", "warm", "cold", "dead"];

// Last-message timeframe presets → `activity_from` (ISO date, server filters
// on contacts.last_msg_at).
const TIMEFRAMES = [
  { key: "7d", label: "Last 7 days", days: 7 },
  { key: "30d", label: "Last 30 days", days: 30 },
  { key: "3mo", label: "Last 3 months", days: 90 },
  { key: "6mo", label: "Last 6 months", days: 180 },
] as const;

function dateNDaysAgo(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toISOString().slice(0, 10);
}

/** Compact "last message within…" preset select. Custom ranges live in the sheet. */
export function TimeframeSelect({
  filters,
  onChange,
}: {
  filters: ContactFilters;
  onChange: (patch: Partial<ContactFilters>) => void;
}) {
  const active =
    !filters.activity_to &&
    TIMEFRAMES.find((tf) => filters.activity_from === dateNDaysAgo(tf.days));
  const value = active
    ? active.key
    : filters.activity_from || filters.activity_to
      ? "custom"
      : "any";

  return (
    <Select
      value={value}
      onValueChange={(v) => {
        if (v === "any") {
          onChange({ activity_from: undefined, activity_to: undefined });
          return;
        }
        const tf = TIMEFRAMES.find((t) => t.key === v);
        if (tf)
          onChange({
            activity_from: dateNDaysAgo(tf.days),
            activity_to: undefined,
          });
      }}
    >
      <SelectTrigger className="h-8 w-[150px]">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="any">🕓 Any time</SelectItem>
        {TIMEFRAMES.map((tf) => (
          <SelectItem key={tf.key} value={tf.key}>
            {tf.label}
          </SelectItem>
        ))}
        {value === "custom" && <SelectItem value="custom">Custom range</SelectItem>}
      </SelectContent>
    </Select>
  );
}

/** Toggle chip backed by a boolean filter field. */
export function ToggleChip({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Button
      variant={active ? "default" : "outline"}
      size="sm"
      className="h-8"
      onClick={onClick}
    >
      {children}
    </Button>
  );
}

export function LeadsToolbar({
  filters,
  onChange,
  onReset,
  table,
  total,
  isFetching,
  unit = "lead",
}: {
  filters: ContactFilters;
  onChange: (patch: Partial<ContactFilters>) => void;
  onReset: () => void;
  // Optional: only the column-visibility menu needs it. Pages without a table
  // (e.g. Today) reuse this toolbar for the identical filter set.
  table?: TableInstance<LeadSummary>;
  total: number;
  isFetching: boolean;
  // Noun for the count line ("12 leads" / "12 drafts"). Defaults to "lead".
  unit?: string;
}) {
  const { data: stats } = useStats();
  const { stages } = useStageMeta();
  const { data: listsData } = useLists();
  const [search, setSearch] = React.useState(filters.search ?? "");

  // Keep the local input in sync when filters are reset / loaded from the URL.
  React.useEffect(() => {
    setSearch(filters.search ?? "");
  }, [filters.search]);

  // Debounce search → filter so typing doesn't refetch on every keystroke.
  React.useEffect(() => {
    const cur = filters.search ?? "";
    if (search === cur) return;
    const t = setTimeout(() => onChange({ search: search || undefined }), 350);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  const tierOptions: FacetOption[] = TIERS.map((t) => ({
    value: t,
    label: t[0].toUpperCase() + t.slice(1),
    count: stats?.[t] as number | undefined,
  }));

  const stageOptions: FacetOption[] = stages.map((s) => ({
    value: s.key,
    label: s.label,
    // Per-stage counts only exist for the built-in FSM stages in /api/stats.
    count: stats?.[`stage_${s.key}` as keyof typeof stats] as number | undefined,
  }));

  const tagOptions: FacetOption[] = CONTACT_TAGS.map((t) => ({
    value: t,
    label: TAG_LABELS[t],
  }));

  const listOptions: FacetOption[] = (listsData?.items ?? []).map((l) => ({
    value: l.name,
    label: l.name,
    count: l.member_count,
  }));

  const activeCount = activeFilterCount(filters);

  return (
    <div className="flex flex-col gap-2 border-b bg-background px-4 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search buyer or summary…"
            className="h-8 w-64 pl-8"
          />
        </div>

        <DataTableFacetedFilter
          title="Tier"
          options={tierOptions}
          selected={filters.tier}
          onChange={(next) => onChange({ tier: next as Tier[] })}
        />
        <DataTableFacetedFilter
          title="Stage"
          options={stageOptions}
          selected={filters.stage ?? []}
          onChange={(next) =>
            onChange({ stage: next.length ? next : undefined })
          }
        />
        <DataTableFacetedFilter
          title="Tags"
          options={tagOptions}
          selected={filters.tag ?? []}
          onChange={(next) => onChange({ tag: next.length ? next : undefined })}
        />
        {listOptions.length > 0 && (
          <DataTableFacetedFilter
            title="List"
            options={listOptions}
            selected={filters.lists ?? []}
            onChange={(next) =>
              onChange({ lists: next.length ? next : undefined })
            }
          />
        )}

        <TimeframeSelect filters={filters} onChange={onChange} />

        <LeadsFilterSheet
          filters={filters}
          onChange={onChange}
          onClear={() =>
            onChange(
              Object.fromEntries(
                ADVANCED_KEYS.map((k) => [k, undefined])
              ) as Partial<ContactFilters>
            )
          }
        />

        <Separator orientation="vertical" className="mx-1 h-6" />

        <ToggleChip
          active={filters.platform === "ebay"}
          onClick={() =>
            onChange({ platform: filters.platform === "ebay" ? undefined : "ebay" })
          }
        >
          🛒 eBay
        </ToggleChip>
        <ToggleChip
          active={!!filters.favorites}
          onClick={() => onChange({ favorites: !filters.favorites || undefined })}
        >
          ⭐ Favorites
        </ToggleChip>
        <ToggleChip
          active={!!filters.watchlist}
          onClick={() => onChange({ watchlist: !filters.watchlist || undefined })}
        >
          👁 Watchlist
        </ToggleChip>
        <ToggleChip
          active={!!filters.awaiting_reply}
          onClick={() =>
            onChange({ awaiting_reply: !filters.awaiting_reply || undefined })
          }
        >
          🔴 Awaiting
        </ToggleChip>
        <ToggleChip
          active={!!filters.quote_owed}
          onClick={() => onChange({ quote_owed: !filters.quote_owed || undefined })}
        >
          ⚑ Quote owed{stats?.quote_owed ? ` (${stats.quote_owed})` : ""}
        </ToggleChip>
        <ToggleChip
          active={!!filters.unserious}
          onClick={() => onChange({ unserious: !filters.unserious || undefined })}
        >
          🚫 Unserious
        </ToggleChip>

        {activeCount > 0 && (
          <Button
            variant="ghost"
            size="sm"
            className="h-8 gap-1 px-2 text-muted-foreground"
            onClick={onReset}
          >
            Reset
            <X className="h-3.5 w-3.5" />
          </Button>
        )}

        {table && <DataTableViewOptions table={table} />}
      </div>

      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        {isFetching && <span>Loading…</span>}
        <span>
          {total.toLocaleString()} {unit}{total === 1 ? "" : "s"}
        </span>
        {activeCount > 0 && (
          <Badge variant="secondary" className="rounded-sm font-normal">
            {activeCount} filter{activeCount === 1 ? "" : "s"}
          </Badge>
        )}
      </div>
    </div>
  );
}
