import * as React from "react";
import { toast } from "sonner";
import { Archive, Ban, ListPlus, ListX, X } from "lucide-react";

import { useBulkLeadActions, useListActions, useLists } from "@/api/hooks";
import type { LeadSummary } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";

/** Popover listing every curated list; picking one fires `onPick(name)`. */
function ListPicker({
  trigger,
  onPick,
  allowCreate = false,
}: {
  trigger: React.ReactNode;
  onPick: (name: string) => void;
  allowCreate?: boolean;
}) {
  const { data } = useLists();
  const listActions = useListActions();
  const [open, setOpen] = React.useState(false);
  const [newName, setNewName] = React.useState("");
  const lists = data?.items ?? [];

  const pick = (name: string) => {
    setOpen(false);
    onPick(name);
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent align="start" className="w-56 p-2">
        {lists.length === 0 && (
          <div className="px-1 py-1 text-xs text-muted-foreground">
            No lists yet.
          </div>
        )}
        {lists.map((l) => (
          <button
            key={l.name}
            onClick={() => pick(l.name)}
            className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-accent"
          >
            <span className="flex-1 truncate">{l.name}</span>
            <span className="text-xs text-muted-foreground">
              {l.member_count}
            </span>
          </button>
        ))}
        {allowCreate && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const name = newName.trim();
              if (!name) return;
              listActions.create.mutate({ name }, { onSuccess: () => pick(name) });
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
        )}
      </PopoverContent>
    </Popover>
  );
}

/**
 * Select-mode action bar. Renders above the Customers table whenever rows are
 * selected: add/remove the selection to a curated list, mark unserious, or
 * archive (hide) — e.g. non-customer threads.
 */
export function LeadsBulkBar({
  selected,
  onClear,
}: {
  selected: LeadSummary[];
  onClear: () => void;
}) {
  const bulk = useBulkLeadActions();
  const n = selected.length;
  if (n === 0) return null;

  const ids = selected.map((l) => l.id);
  const threadUrls = selected.map((l) => l.thread_url);
  const busy =
    bulk.addToList.isPending ||
    bulk.removeFromList.isPending ||
    bulk.patch.isPending;

  const done = (msg: string) => {
    toast.success(msg);
    onClear();
  };

  return (
    <div className="flex flex-wrap items-center gap-2 border-b bg-accent/60 px-4 py-2">
      <span className="text-sm font-medium">
        {n} selected
      </span>

      <ListPicker
        allowCreate
        trigger={
          <Button variant="outline" size="sm" className="h-8 gap-1" disabled={busy}>
            <ListPlus className="h-3.5 w-3.5" /> Add to list
          </Button>
        }
        onPick={(name) =>
          bulk.addToList.mutate(
            { name, threadUrls },
            { onSuccess: () => done(`Added ${n} to ${name}`) }
          )
        }
      />
      <ListPicker
        trigger={
          <Button variant="outline" size="sm" className="h-8 gap-1" disabled={busy}>
            <ListX className="h-3.5 w-3.5" /> Remove from list
          </Button>
        }
        onPick={(name) =>
          bulk.removeFromList.mutate(
            { name, ids },
            { onSuccess: () => done(`Removed ${n} from ${name}`) }
          )
        }
      />

      <Button
        variant="outline"
        size="sm"
        className="h-8 gap-1"
        disabled={busy}
        onClick={() =>
          bulk.patch.mutate(
            { ids, patch: { is_unserious: true } },
            { onSuccess: () => done(`Marked ${n} unserious`) }
          )
        }
      >
        <Ban className="h-3.5 w-3.5" /> Unserious
      </Button>
      <Button
        variant="outline"
        size="sm"
        className="h-8 gap-1"
        disabled={busy}
        onClick={() =>
          bulk.patch.mutate(
            { ids, patch: { is_hidden: true } },
            { onSuccess: () => done(`Archived ${n}`) }
          )
        }
      >
        <Archive className="h-3.5 w-3.5" /> Archive
      </Button>

      <Button
        variant="ghost"
        size="sm"
        className="h-8 gap-1 px-2 text-muted-foreground"
        onClick={onClear}
      >
        Clear <X className="h-3.5 w-3.5" />
      </Button>
    </div>
  );
}
