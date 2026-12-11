import { MoreHorizontal } from "lucide-react";
import { toast } from "sonner";

import type { LeadSummary } from "@/api/types";
import { useStageMeta } from "@/lib/stages";
import { useLists, useListMemberActions, usePatchContact } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

export function LeadRowActions({ lead }: { lead: LeadSummary }) {
  const patch = usePatchContact();
  const { stages, label: stageLabel } = useStageMeta();
  const { data: listsData } = useLists();
  const listActions = useListMemberActions();
  const lists = listsData?.items ?? [];
  const memberOf = new Set(lead.lists ?? []);

  const toggleList = (name: string) => {
    if (memberOf.has(name)) {
      listActions.remove.mutate(
        { name, id: lead.id },
        { onSuccess: () => toast.success(`Removed from ${name}`) }
      );
    } else {
      listActions.add.mutate(
        { name, thread_url: lead.thread_url, id: lead.id },
        { onSuccess: () => toast.success(`Added to ${name}`) }
      );
    }
  };

  const apply = (patchBody: Record<string, unknown>, label: string) => {
    patch.mutate(
      { id: lead.id, patch: patchBody },
      {
        onSuccess: () => toast.success(label),
        onError: (e) =>
          toast.error("Update failed", { description: String(e) }),
      }
    );
  };

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8"
          onClick={(e) => e.stopPropagation()}
          aria-label="Lead actions"
        >
          <MoreHorizontal className="h-4 w-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        className="w-48"
        onClick={(e) => e.stopPropagation()}
      >
        <DropdownMenuLabel className="truncate">
          {lead.buyer_name || "(no name)"}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onClick={() =>
            apply(
              { is_favorite: !lead.is_favorite },
              lead.is_favorite ? "Removed favorite" : "Marked favorite"
            )
          }
        >
          {lead.is_favorite ? "★ Unfavorite" : "☆ Favorite"}
        </DropdownMenuItem>
        <DropdownMenuItem
          onClick={() =>
            apply(
              { is_watchlist: !lead.is_watchlist },
              lead.is_watchlist ? "Removed from watchlist" : "Added to watchlist"
            )
          }
        >
          {lead.is_watchlist ? "Remove from watchlist" : "Add to watchlist"}
        </DropdownMenuItem>
        <DropdownMenuItem
          onClick={() =>
            apply(
              { is_unserious: !lead.is_unserious },
              lead.is_unserious ? "Marked serious" : "Marked unserious"
            )
          }
        >
          {lead.is_unserious ? "Mark serious" : "Mark unserious"}
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuSub>
          <DropdownMenuSubTrigger>Lists</DropdownMenuSubTrigger>
          <DropdownMenuSubContent>
            {lists.length === 0 && (
              <DropdownMenuItem disabled>No lists yet</DropdownMenuItem>
            )}
            {lists.map((l) => (
              <DropdownMenuCheckboxItem
                key={l.name}
                checked={memberOf.has(l.name)}
                onSelect={(e) => {
                  e.preventDefault();
                  toggleList(l.name);
                }}
              >
                {l.name}
              </DropdownMenuCheckboxItem>
            ))}
          </DropdownMenuSubContent>
        </DropdownMenuSub>
        <DropdownMenuSub>
          <DropdownMenuSubTrigger>Set stage</DropdownMenuSubTrigger>
          <DropdownMenuSubContent>
            <DropdownMenuRadioGroup
              value={lead.pipeline_stage}
              onValueChange={(v) =>
                apply({ pipeline_stage: v }, `Stage → ${stageLabel(v)}`)
              }
            >
              {stages.map((s) => (
                <DropdownMenuRadioItem key={s.key} value={s.key}>
                  {s.label}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuSubContent>
        </DropdownMenuSub>
        {lead.thread_url?.startsWith("http") && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild>
              <a href={lead.thread_url} target="_blank" rel="noreferrer">
                Open in Messenger ↗
              </a>
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
