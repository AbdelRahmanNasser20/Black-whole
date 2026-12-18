import * as React from "react";
import { SlidersHorizontal } from "lucide-react";

import type { ContactFilters } from "@/api/types";
import { US_STATES } from "@/lib/states";
import { advancedFilterCount } from "@/lib/contactsQuery";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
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
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  DataTableFacetedFilter,
  type FacetOption,
} from "@/components/data-table/DataTableFacetedFilter";

const ANY = "__any__";

function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <Label className="text-xs">{label}</Label>
      {children}
    </div>
  );
}

function ToggleRow({
  label,
  checked,
  onCheckedChange,
}: {
  label: string;
  checked: boolean;
  onCheckedChange: (v: boolean) => void;
}) {
  return (
    <label className="flex cursor-pointer items-center justify-between py-1.5 text-sm">
      <span>{label}</span>
      <Switch checked={checked} onCheckedChange={onCheckedChange} />
    </label>
  );
}

export function LeadsFilterSheet({
  filters,
  onChange,
  onClear,
}: {
  filters: ContactFilters;
  onChange: (patch: Partial<ContactFilters>) => void;
  onClear: () => void;
}) {
  const stateOptions: FacetOption[] = US_STATES.map((s) => ({
    value: s,
    label: s,
  }));
  const count = advancedFilterCount(filters);

  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button variant="outline" size="sm" className="h-8 gap-2">
          <SlidersHorizontal className="h-3.5 w-3.5" />
          Filters
          {count > 0 && (
            <Badge variant="secondary" className="rounded-sm px-1 font-normal">
              {count}
            </Badge>
          )}
        </Button>
      </SheetTrigger>
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
        <SheetHeader className="border-b p-4 text-left">
          <SheetTitle>Advanced filters</SheetTitle>
          <SheetDescription>
            Refine the lead list. Filters apply instantly and sync to the URL.
          </SheetDescription>
        </SheetHeader>

        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-4 p-4">
            <Field label="State">
              <DataTableFacetedFilter
                title="State"
                options={stateOptions}
                selected={filters.state ?? []}
                onChange={(next) =>
                  onChange({ state: next.length ? next : undefined })
                }
              />
            </Field>

            <div className="grid grid-cols-2 gap-3">
              <Field label="Min score">
                <Input
                  type="number"
                  min={1}
                  max={10}
                  value={filters.min_score && filters.min_score > 1 ? filters.min_score : ""}
                  onChange={(e) =>
                    onChange({
                      min_score: e.target.value ? Number(e.target.value) : undefined,
                    })
                  }
                  className="h-8"
                  placeholder="1"
                />
              </Field>
              <Field label="Max score">
                <Input
                  type="number"
                  min={1}
                  max={10}
                  value={filters.max_score ?? ""}
                  onChange={(e) =>
                    onChange({
                      max_score: e.target.value ? Number(e.target.value) : undefined,
                    })
                  }
                  className="h-8"
                  placeholder="10"
                />
              </Field>
              <Field label="Min qty">
                <Input
                  type="number"
                  min={0}
                  value={filters.min_qty ?? ""}
                  onChange={(e) =>
                    onChange({
                      min_qty: e.target.value ? Number(e.target.value) : undefined,
                    })
                  }
                  className="h-8"
                  placeholder="Any"
                />
              </Field>
              <Field label="Max qty">
                <Input
                  type="number"
                  min={0}
                  value={filters.max_qty ?? ""}
                  onChange={(e) =>
                    onChange({
                      max_qty: e.target.value ? Number(e.target.value) : undefined,
                    })
                  }
                  className="h-8"
                  placeholder="Any"
                />
              </Field>
            </div>

            <Field label="City / zip">
              <Input
                value={filters.loc ?? ""}
                onChange={(e) => onChange({ loc: e.target.value || undefined })}
                className="h-8"
                placeholder="e.g. Phoenix, 85004"
              />
            </Field>

            <Field label="Listing title">
              <Input
                value={filters.listing ?? ""}
                onChange={(e) => onChange({ listing: e.target.value || undefined })}
                className="h-8"
                placeholder="Listing contains…"
              />
            </Field>

            <div className="grid grid-cols-2 gap-3">
              <Field label="Platform">
                <Select
                  value={filters.platform ?? ANY}
                  onValueChange={(v) =>
                    onChange({ platform: v === ANY ? undefined : v })
                  }
                >
                  <SelectTrigger className="h-8">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ANY}>Any</SelectItem>
                    <SelectItem value="facebook">Facebook</SelectItem>
                    <SelectItem value="ebay">eBay</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field label="Listing owner">
                <Select
                  value={filters.owner ?? ANY}
                  onValueChange={(v) =>
                    onChange({ owner: v === ANY ? undefined : v })
                  }
                >
                  <SelectTrigger className="h-8">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ANY}>Any</SelectItem>
                    <SelectItem value="ours">Our listing</SelectItem>
                    <SelectItem value="customer">Customer (none)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <Field label="Active since">
                <Input
                  type="date"
                  value={filters.activity_from ?? ""}
                  onChange={(e) =>
                    onChange({ activity_from: e.target.value || undefined })
                  }
                  className="h-8"
                />
              </Field>
              <Field label="Active until">
                <Input
                  type="date"
                  value={filters.activity_to ?? ""}
                  onChange={(e) =>
                    onChange({ activity_to: e.target.value || undefined })
                  }
                  className="h-8"
                />
              </Field>
            </div>

            <Separator />

            <div>
              <ToggleRow
                label="Has phone number"
                checked={!!filters.has_phone}
                onCheckedChange={(v) => onChange({ has_phone: v || undefined })}
              />
              <ToggleRow
                label="Has email"
                checked={!!filters.has_email}
                onCheckedChange={(v) => onChange({ has_email: v || undefined })}
              />
              <ToggleRow
                label="Has red flags"
                checked={!!filters.has_red_flags}
                onCheckedChange={(v) => onChange({ has_red_flags: v || undefined })}
              />
              <ToggleRow
                label="Has pending draft"
                checked={!!filters.has_pending_draft}
                onCheckedChange={(v) =>
                  onChange({ has_pending_draft: v || undefined })
                }
              />
              <ToggleRow
                label="Show archived (hidden) leads"
                checked={!!filters.include_hidden}
                onCheckedChange={(v) => onChange({ include_hidden: v || undefined })}
              />
            </div>
          </div>
        </ScrollArea>

        <SheetFooter className="border-t p-4">
          <Button
            variant="outline"
            size="sm"
            onClick={onClear}
            disabled={count === 0}
            className="w-full"
          >
            Clear advanced filters
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  );
}
