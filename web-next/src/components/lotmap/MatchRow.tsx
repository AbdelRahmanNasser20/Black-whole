import type { MatchItem } from "@/api/lotmap";
import { TierBadge } from "@/components/crm/Badges";
import { fmtDuration, fmtMiles, type Drive } from "@/lib/routing";
import { relativeTs } from "@/lib/format";
import { conversationUrl } from "@/lib/utils";
import { cn } from "@/lib/utils";
import { POOL_DOT } from "./palette";

/** "🚗 312 mi · 4h 50m" when OSRM has an answer, else the straight line. */
export function DistanceLine({
  miles,
  drive,
  className = "",
}: {
  miles: number | null;
  drive?: Drive | null;
  className?: string;
}) {
  if (miles == null) return null;
  const road = drive?.distance_m != null ? fmtMiles(drive.distance_m / 1609.344) : null;
  return (
    <span className={cn("tabular", className)} title={road ? `straight line ${fmtMiles(miles)}` : "straight line"}>
      {road ? (
        <>
          🚗 {road}
          {drive?.duration_s != null && ` · ${fmtDuration(drive.duration_s)}`}
        </>
      ) : (
        <>📏 {fmtMiles(miles)}</>
      )}
    </span>
  );
}

export interface MatchRowProps {
  item: MatchItem;
  selected: boolean;
  drive?: Drive | null;
  onSelect: () => void;
  onHover: (hovering: boolean) => void;
  onOpenChat: (id: string) => void;
  onRoute?: () => void;
  onSetLocation?: () => void;
}

export function MatchRow({
  item,
  selected,
  drive,
  onSelect,
  onHover,
  onOpenChat,
  onRoute,
  onSetLocation,
}: MatchRowProps) {
  const mapped = item.lat != null && item.lon != null;
  const place = [item.city, item.state].filter(Boolean).join(", ");
  const chat = item.thread_url ? conversationUrl(item.thread_url) : null;

  return (
    <div
      onMouseEnter={() => onHover(true)}
      onMouseLeave={() => onHover(false)}
      className={cn(
        "flex items-center gap-2 border-b px-3 py-1.5 transition-colors hover:bg-accent/60",
        selected && "bg-accent"
      )}
    >
      <button
        onClick={onSelect}
        disabled={!mapped}
        title={mapped ? "Show on the map" : "No location yet"}
        className="flex min-w-0 flex-1 items-center gap-2 text-left disabled:cursor-default"
      >
        <span
          className={cn(
            "h-2 w-2 shrink-0 rounded-full",
            POOL_DOT[item.pool] ?? "bg-slate-400",
            item.bucket === "rough" && "opacity-40 ring-1 ring-current",
            item.cooldown && "opacity-50"
          )}
          aria-hidden
        />
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-1 truncate text-sm">
            {item.awaiting_reply && <span title="Awaiting your reply">🔴</span>}
            <span className="truncate font-medium">{item.name ?? "(no name)"}</span>
            {item.is_favorite && <span title="Favorite buyer">⭐</span>}
          </span>
          <span className="flex items-center gap-1.5 truncate text-[11px] text-muted-foreground">
            {item.quantity != null && (
              <span className="tabular font-semibold text-foreground/70">{item.quantity}</span>
            )}
            <span className="truncate">
              {place || (item.pool === "org" ? item.org_type ?? "org" : "location unknown")}
            </span>
            {item.cooldown && (
              <span
                className="shrink-0 rounded bg-muted px-1 text-[10px]"
                title={`Last pitched ${relativeTs(item.last_outreach_at)}`}
              >
                pitched {relativeTs(item.last_outreach_at)}
              </span>
            )}
          </span>
        </span>
        {item.pool === "buyer" && item.tier && <TierBadge tier={item.tier as never} />}
      </button>

      <div className="flex shrink-0 flex-col items-end gap-0.5">
        {item.distance_mi != null && (
          <DistanceLine
            miles={item.distance_mi}
            drive={drive}
            className="whitespace-nowrap text-[11px] text-muted-foreground"
          />
        )}
        <div className="flex items-center">
          {onSetLocation && (
            <button
              onClick={onSetLocation}
              title="Set this customer's location"
              className="rounded px-1 text-xs hover:bg-background"
            >
              📍
            </button>
          )}
          {onRoute && mapped && (
            <button
              onClick={onRoute}
              title="Draw the drive here"
              className="rounded px-1 text-sm hover:bg-background"
            >
              🚗
            </button>
          )}
          {item.pool === "buyer" && (
            <button
              onClick={() => onOpenChat(item.id)}
              title="Open chat"
              className="rounded px-1 text-sm hover:bg-background"
            >
              💬
            </button>
          )}
          {chat && (
            <a
              href={chat}
              target="_blank"
              rel="noreferrer"
              title="Open in Messenger"
              className="rounded px-1 text-sm hover:bg-background"
            >
              ↗
            </a>
          )}
          {!chat && item.website && (
            <a
              href={item.website}
              target="_blank"
              rel="noreferrer"
              title="Open website"
              className="rounded px-1 text-sm hover:bg-background"
            >
              ↗
            </a>
          )}
        </div>
      </div>
    </div>
  );
}
