import { useState } from "react";

import type { BuyerListInfo, ListMembers, MatchItem } from "@/api/lotmap";
import { cn } from "@/lib/utils";
import { MatchRow } from "./MatchRow";
import { SetLocationForm } from "./SetLocationForm";

/** The ⭐ favourites pseudo-list: not a row in `lists`, but it opens like one. */
export const FAVORITES_LIST = "⭐ Favorite buyers";

export interface ListsPanelProps {
  lists: BuyerListInfo[] | undefined;
  loading: boolean;
  error: boolean;
  includeArchived: boolean;
  onIncludeArchived: (v: boolean) => void;
  openList: string | null;
  onOpenList: (name: string | null) => void;
  members: ListMembers | undefined;
  membersLoading: boolean;
  selectedMatchId: string | null;
  onSelectMatch: (item: MatchItem) => void;
  onHighlight: (id: string | null) => void;
  onOpenChat: (id: string) => void;
  onJumpToListing: (lotKey: string) => void;
}

export function ListsPanel({
  lists,
  loading,
  error,
  includeArchived,
  onIncludeArchived,
  openList,
  onOpenList,
  members,
  membersLoading,
  selectedMatchId,
  onSelectMatch,
  onHighlight,
  onOpenChat,
  onJumpToListing,
}: ListsPanelProps) {
  const [editing, setEditing] = useState<string | null>(null);

  if (openList) {
    const mapped = members?.items.filter((m) => m.lat != null && m.lon != null) ?? [];
    const unmapped = members?.items.filter((m) => m.lat == null || m.lon == null) ?? [];
    const info = lists?.find((l) => l.name === openList);
    const row = (item: MatchItem, allowSetLocation: boolean) => (
      <div key={`${item.pool}:${item.id}`}>
        <MatchRow
          item={item}
          selected={selectedMatchId === item.id}
          onSelect={() => onSelectMatch(item)}
          onHover={(hovering) => onHighlight(hovering ? item.id : null)}
          onOpenChat={onOpenChat}
          onSetLocation={
            allowSetLocation ? () => setEditing(editing === item.id ? null : item.id) : undefined
          }
        />
        {editing === item.id && <SetLocationForm item={item} onDone={() => setEditing(null)} />}
      </div>
    );

    return (
      <div className="flex h-full min-h-0 flex-col">
        <div className="border-b px-3 py-2">
          <button
            onClick={() => onOpenList(null)}
            className="text-[11px] text-muted-foreground hover:text-foreground"
          >
            ← All lists
          </button>
          <div className="mt-1 truncate text-sm font-semibold" title={openList}>
            {openList}
          </div>
          <div className="mt-0.5 flex items-center gap-2 text-[11px] text-muted-foreground">
            <span>
              <span className="tabular">{members?.total ?? 0}</span> members ·{" "}
              <span className="tabular">{members?.mapped ?? 0}</span> on the map
            </span>
            {info?.lot_key && (
              <button
                onClick={() => onJumpToListing(info.lot_key!)}
                className="ml-auto rounded bg-secondary px-1.5 py-0.5 hover:bg-accent"
                title="Show the lot this list was built for"
              >
                📍 its lot
              </button>
            )}
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {membersLoading && !members && (
            <div className="space-y-2 p-3">
              {[0, 1, 2, 3].map((i) => (
                <div key={i} className="h-6 animate-pulse rounded bg-muted" />
              ))}
            </div>
          )}
          {members && members.total === 0 && (
            <p className="p-6 text-center text-sm text-muted-foreground">
              This list has no members yet.
            </p>
          )}
          {mapped.map((m) => row(m, false))}
          {unmapped.length > 0 && (
            <>
              <div className="border-b bg-muted/40 px-3 py-1.5 text-[11px] text-muted-foreground">
                <span className="tabular">{unmapped.length}</span> without a location — give them
                one and they join the map
              </div>
              {unmapped.map((m) => row(m, m.pool === "buyer"))}
            </>
          )}
        </div>
      </div>
    );
  }

  const rows: BuyerListInfo[] = [
    { name: FAVORITES_LIST, member_count: 0, kind: "favorites", lot_key: null, archived_at: null },
    ...(lists ?? []),
  ];

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center justify-between border-b px-3 py-2">
        <div>
          <div className="text-sm font-semibold">Lists</div>
          <div className="text-[11px] text-muted-foreground">
            Open one to plot its customers instead of a lot's ring.
          </div>
        </div>
        <label className="flex shrink-0 cursor-pointer items-center gap-1 text-[11px] text-muted-foreground">
          <input
            type="checkbox"
            checked={includeArchived}
            onChange={(e) => onIncludeArchived(e.target.checked)}
          />
          archived
        </label>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {loading && !lists && (
          <div className="space-y-2 p-3">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-8 animate-pulse rounded bg-muted" />
            ))}
          </div>
        )}
        {error && (
          <div className="p-4 text-sm">
            <p className="font-medium">Lists didn't load</p>
            <p className="mt-1 text-xs text-muted-foreground">Reload once the API answers.</p>
          </div>
        )}
        {rows.map((l) => (
          <button
            key={l.name}
            onClick={() => onOpenList(l.name)}
            className="flex w-full items-center gap-2 border-b px-3 py-2 text-left transition-colors hover:bg-accent"
          >
            <span className="min-w-0 flex-1">
              <span
                className={cn(
                  "block truncate text-sm",
                  l.archived_at && "text-muted-foreground line-through"
                )}
              >
                {l.name}
              </span>
              <span className="text-[11px] text-muted-foreground">
                {l.kind === "favorites"
                  ? "starred buyers"
                  : l.lot_key
                    ? "auto list for a lot"
                    : l.kind === "channel"
                      ? "broadcast channel"
                      : "saved list"}
                {l.archived_at && " · archived"}
              </span>
            </span>
            {l.kind !== "favorites" && (
              <span className="tabular shrink-0 text-xs text-muted-foreground">
                {l.member_count}
              </span>
            )}
          </button>
        ))}
        {!loading && !error && rows.length === 1 && (
          <p className="p-6 text-center text-sm text-muted-foreground">
            No saved lists yet. Pick a lot and hit <b>Save as list</b>.
          </p>
        )}
      </div>
    </div>
  );
}
