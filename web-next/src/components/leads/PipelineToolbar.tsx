import * as React from "react";
import { Search, X } from "lucide-react";

import type { ContactFilters, Tier } from "@/api/types";
import { CONTACT_TAGS, TAG_LABELS } from "@/api/types";
import { useLists, useStats } from "@/api/hooks";
import { activeFilterCount } from "@/lib/contactsQuery";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import {
  DataTableFacetedFilter,
  type FacetOption,
} from "@/components/data-table/DataTableFacetedFilter";
import { LeadsFilterSheet } from "./LeadsFilterSheet";
import { TimeframeSelect, ToggleChip } from "./LeadsToolbar";

const TIERS: Tier[] = ["hot", "warm", "cold", "dead"];

// Advanced-filter fields, cleared together from the Filters sheet.
const ADVANCED_KEYS: (keyof ContactFilters)[] = [
  "state", "min_score", "max_score", "min_qty", "max_qty", "loc", "listing",
  "platform", "owner", "activity_from", "activity_to", "has_phone",
  "has_email", "has_red_flags", "has_pending_draft", "include_hidden",
];

/**
 * Filter bar for the Pipeline board. Reuses the Customers filter primitives but
 * drops the Stage facet (each column IS a stage) and the table view-options.
 * Filter state is shared with Customers via `useLeadFilters`, so selections
 * translate between the two pages.
 */
export function PipelineToolbar({
  filters,
  onChange,
  onReset,
}: {
  filters: ContactFilters;
  onChange: (patch: Partial<ContactFilters>) => void;
  onReset: () => void;
}) {
  const { data: stats } = useStats();
  const { data: listsData } = useLists();
  const [search, setSearch] = React.useState(filters.search ?? "");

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
    <div className="flex flex-wrap items-center gap-2 border-b bg-background px-4 py-2">
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search buyer or summary…"
          className="h-8 w-56 pl-8"
        />
      </div>

      <DataTableFacetedFilter
        title="Tier"
        options={tierOptions}
        selected={filters.tier}
        onChange={(next) => onChange({ tier: next as Tier[] })}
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
          onChange={(next) => onChange({ lists: next.length ? next : undefined })}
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
        onClick={() => onChange({ awaiting_reply: !filters.awaiting_reply || undefined })}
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

      {activeCount > 0 && (
        <Badge variant="secondary" className="rounded-sm font-normal">
          {activeCount} filter{activeCount === 1 ? "" : "s"}
        </Badge>
      )}
    </div>
  );
}
