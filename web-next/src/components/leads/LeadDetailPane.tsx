import { useState, useEffect } from "react";
import type { ReactNode } from "react";
import { toast } from "sonner";

import { Check } from "lucide-react";

import {
  useAlertsOptin,
  useContact,
  useLists,
  useListActions,
  useListMemberActions,
  usePatchContact,
} from "@/api/hooks";
import type { LeadDetail } from "@/api/types";
import { TAG_LABELS } from "@/api/types";
import { TagsEditor } from "./TagsEditor";
import { useStageMeta } from "@/lib/stages";
import { formatTs } from "@/lib/format";
import { tagClass } from "@/lib/colors";
import { cn } from "@/lib/utils";
import { ListingImage } from "@/components/crm/ListingImage";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <div className="text-[11px] uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="text-sm">{value || "—"}</div>
    </div>
  );
}

/** black-whole.com alerts status + opt-in (BWCRM-26). Registered buyers show
 * their subscription + last blast; unregistered ones get "Add to alerts"
 * (and "Park + alerts" when the lead carries a park-bound tag). The opt-in
 * queues a pending confirmation draft — nothing is auto-sent. */
function AlertsBlock({ lead }: { lead: LeadDetail }) {
  const optin = useAlertsOptin();
  const alerts = lead.alerts;

  if (alerts?.registered) {
    return (
      <div className="mb-4 rounded-md border p-2 text-sm">
        <div className="flex items-center gap-2">
          <Badge className="bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
            🔔 On alerts
          </Badge>
          <span className="text-xs text-muted-foreground">
            {alerts.source ?? "site"}
            {alerts.status ? ` · ${alerts.status}` : ""}
            {alerts.chair_type ? ` · wants ${alerts.chair_type}` : ""}
            {alerts.quantity_wanted ? ` · ~${alerts.quantity_wanted}` : ""}
          </span>
        </div>
        {alerts.last_blast_at && (
          <div className="mt-1 text-xs text-muted-foreground">
            Last blast: lot {alerts.last_blast_lot_id ?? "?"} ·{" "}
            {formatTs(alerts.last_blast_at)}
            {alerts.last_blast_status ? ` (${alerts.last_blast_status})` : ""}
          </div>
        )}
      </div>
    );
  }

  const hasReach = Boolean(lead.email || lead.phone);
  const parkTag = (lead.tags ?? []).find(
    (t) => t === "await_hub" || t === "await_restock"
  );
  const subscribe = (park: boolean) =>
    optin.mutate(
      { id: lead.id, park, park_tag: park ? parkTag : undefined },
      {
        onSuccess: (r) =>
          toast.success(
            r.parked
              ? "Parked — alerts opt-in draft queued for review"
              : "Added to alerts — confirmation draft queued for review"
          ),
        onError: (e) => toast.error((e as Error).message || "Opt-in failed"),
      }
    );

  return (
    <div className="mb-4 flex flex-wrap gap-2">
      <Button
        variant="outline"
        size="sm"
        onClick={() => subscribe(false)}
        disabled={!hasReach || optin.isPending}
        title={
          hasReach
            ? "Subscribe this buyer to black-whole.com alerts and queue an opt-in confirmation draft"
            : "Needs the buyer's email or phone first (ask in chat)"
        }
      >
        🔔 {optin.isPending ? "Adding…" : "Add to alerts"}
      </Button>
      {parkTag && lead.pipeline_stage !== "parked" && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => subscribe(true)}
          disabled={!hasReach || optin.isPending}
          title={`Move to Parked (${parkTag}) with the alerts opt-in as the park action`}
        >
          🅿 Park + alerts
        </Button>
      )}
    </div>
  );
}

function AddToList({ lead }: { lead: LeadDetail }) {
  const { data } = useLists();
  const memberActions = useListMemberActions();
  const listActions = useListActions();
  const [newName, setNewName] = useState("");
  const lists = data?.items ?? [];
  const memberOf = new Set(lead.lists ?? []);

  const toggle = (name: string) => {
    if (memberOf.has(name)) {
      memberActions.remove.mutate(
        { name, id: lead.id },
        { onSuccess: () => toast.success(`Removed from ${name}`) }
      );
    } else {
      memberActions.add.mutate(
        { name, thread_url: lead.thread_url, id: lead.id },
        { onSuccess: () => toast.success(`Added to ${name}`) }
      );
    }
  };

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm">
          📋 Lists{lead.lists.length ? ` (${lead.lists.length})` : ""}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-56 p-2">
        {lists.length === 0 && (
          <div className="px-1 py-1 text-xs text-muted-foreground">No lists yet.</div>
        )}
        {lists.map((l) => {
          const active = memberOf.has(l.name);
          return (
            <button
              key={l.name}
              onClick={() => toggle(l.name)}
              className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-accent"
            >
              <Check
                className={`h-3.5 w-3.5 ${active ? "opacity-100" : "opacity-0"}`}
              />
              <span className="flex-1 truncate">{l.name}</span>
            </button>
          );
        })}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const name = newName.trim();
            if (!name) return;
            listActions.create.mutate({ name }, {
              onSuccess: () =>
                memberActions.add.mutate({
                  name,
                  thread_url: lead.thread_url,
                  id: lead.id,
                }),
            });
            setNewName("");
          }}
          className="mt-1 flex gap-1 border-t pt-2"
        >
          <Input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="＋ new list"
            className="h-7 text-xs"
          />
          <Button type="submit" size="sm" className="h-7 px-2">
            Add
          </Button>
        </form>
      </PopoverContent>
    </Popover>
  );
}

export function LeadDetailPane({ id }: { id: string | null }) {
  const { data: lead, isLoading } = useContact(id);
  const patch = usePatchContact();
  const { stages } = useStageMeta();
  const [notes, setNotes] = useState("");

  useEffect(() => {
    setNotes(lead?.notes ?? "");
  }, [lead?.id, lead?.notes]);

  if (!id) {
    return (
      <div className="flex h-full items-center justify-center text-muted-foreground">
        Select a lead to see details
      </div>
    );
  }
  if (isLoading || !lead) {
    return <div className="p-6 text-muted-foreground">Loading…</div>;
  }

  const toggle = (
    field: "is_favorite" | "is_watchlist" | "is_hidden" | "is_unserious"
  ) => patch.mutate({ id: lead.id, patch: { [field]: !lead[field] } });

  return (
    <div className="flex h-full flex-col overflow-auto p-5">
      {/* No name/tier header here — the ChatView below this pane is the single
          identity header (name, tier, Messenger link, listing). */}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        {lead.score != null && (
          <Badge variant="secondary">score {lead.score}</Badge>
        )}
        {lead.quote_owed && (
          <Badge
            className="bg-yellow-100 text-yellow-800 dark:bg-yellow-950 dark:text-yellow-300"
            title="Buyer asked for a price and never got the quote — click to clear"
            onClick={() =>
              patch.mutate({ id: lead.id, patch: { quote_owed: false } })
            }
          >
            ⚑ quote owed
          </Badge>
        )}
        {(lead.tags ?? []).map((t) => (
          <Badge key={t} className={tagClass(t)}>
            {TAG_LABELS[t as keyof typeof TAG_LABELS] ?? t}
          </Badge>
        ))}
        {lead.last_msg_at && (
          <span className="text-xs text-muted-foreground">
            last {formatTs(lead.last_msg_at)}
          </span>
        )}
      </div>

      <div className="mb-3 space-y-1">
        <Label className="text-[11px] uppercase tracking-wide text-muted-foreground">
          Pipeline stage
        </Label>
        <Select
          value={lead.pipeline_stage}
          onValueChange={(v) =>
            patch.mutate({ id: lead.id, patch: { pipeline_stage: v } })
          }
        >
          <SelectTrigger className="h-8">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {stages.map((s) => (
              <SelectItem key={s.key} value={s.key}>
                {s.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="mb-4 flex flex-wrap gap-2">
        <Button
          variant={lead.is_favorite ? "default" : "outline"}
          size="sm"
          onClick={() => toggle("is_favorite")}
        >
          ⭐ {lead.is_favorite ? "Favorited" : "Favorite"}
        </Button>
        <Button
          variant={lead.is_watchlist ? "default" : "outline"}
          size="sm"
          onClick={() => toggle("is_watchlist")}
        >
          👁 {lead.is_watchlist ? "Watching" : "Watch"}
        </Button>
        <Button
          variant={lead.is_unserious ? "destructive" : "outline"}
          size="sm"
          onClick={() => toggle("is_unserious")}
        >
          🚫 {lead.is_unserious ? "Unserious" : "Mark unserious"}
        </Button>
        <Button
          variant={lead.is_hidden ? "destructive" : "outline"}
          size="sm"
          onClick={() => toggle("is_hidden")}
        >
          🗄 {lead.is_hidden ? "Unarchive" : "Archive"}
        </Button>
        <AddToList lead={lead} />
        <TagsEditor lead={lead} />
      </div>

      <AlertsBlock lead={lead} />

      {lead.summary && (
        <div className="mb-4 rounded-md border-l-4 border-primary bg-accent p-3 text-sm">
          {lead.summary}
        </div>
      )}

      <div className="mb-4 grid grid-cols-2 gap-3">
        <Fact label="Quantity" value={lead.quantity} />
        <Fact
          label="Location"
          value={[lead.city, lead.state].filter(Boolean).join(", ")}
        />
        <Fact label="Zip" value={lead.zip} />
        <Fact label="Phone" value={lead.phone} />
        <Fact label="Email" value={lead.email} />
        <Fact
          label="Profile"
          value={
            lead.fb_profile_url ? (
              <a
                href={lead.fb_profile_url}
                target="_blank"
                rel="noreferrer"
                className="break-all text-primary hover:underline"
              >
                {lead.fb_profile_url.replace(/^https:\/\/www\.facebook\.com\//, "fb.com/")}
              </a>
            ) : null
          }
        />
        <Fact
          label="Personal chat"
          value={
            lead.personal_thread_url ? (
              <a
                href={lead.personal_thread_url}
                target="_blank"
                rel="noreferrer"
                className="break-all text-primary hover:underline"
              >
                {lead.personal_thread_url.replace(/^https:\/\/www\.facebook\.com\//, "fb.com/")}
              </a>
            ) : null
          }
        />
        <Fact label="Messages" value={lead.message_count} />
      </div>

      {lead.listing_title ? (
        <div className="mb-4 flex items-center gap-3 rounded-md border p-2">
          <ListingImage src={lead.listing_photo} className="h-12 w-12" />
          <div className="text-sm">
            <div className="font-medium">{lead.listing_title}</div>
            {lead.listing_url && (
              <a
                href={lead.listing_url}
                target="_blank"
                rel="noreferrer"
                className="text-xs text-primary hover:underline"
              >
                Open listing ↗
              </a>
            )}
          </div>
        </div>
      ) : (
        <div className="mb-4 rounded-md border border-dashed p-2 text-xs text-muted-foreground">
          Listing not in inventory
        </div>
      )}

      <div className={cn("mt-auto space-y-1")}>
        <Label className="text-[11px] uppercase tracking-wide text-muted-foreground">
          My notes
        </Label>
        <Textarea
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          onBlur={() => {
            if (notes !== (lead.notes ?? ""))
              patch.mutate({ id: lead.id, patch: { notes } });
          }}
          rows={4}
          placeholder="Notes about this lead…"
        />
      </div>
    </div>
  );
}
