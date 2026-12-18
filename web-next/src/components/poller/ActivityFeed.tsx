import { useState } from "react";
import { ChevronDown, ChevronRight, MessageSquare } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Pager } from "@/components/data-table/Pager";
import { usePollerEvents } from "@/api/hooks";
import { useChatPanel } from "@/components/chat/ChatPanel";
import { contactId, relativeTs } from "@/lib/format";
import type { PollerEvent } from "@/api/types";

/**
 * The Log tab, in plain English (BWCRM-48).
 *
 * The raw poller_events ring buffer, translated into one-liners a human can
 * skim ("Read 3 new messages from Diego", "Drafted a reply to Patrick — needs
 * your approval", "Sent reply to Yolene"), grouped by conversation with the
 * buyer name prominent and clickable (opens the same app-wide chat panel every
 * other page uses). Technical fields (raw kind, params JSON) are demoted to an
 * expandable "details" line.
 */

const COLOR: Record<PollerEvent["level"], string> = {
  success: "text-emerald-600",
  error: "text-red-600",
  muted: "text-muted-foreground",
  info: "text-foreground",
};

function titleCase(s: string): string {
  return s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Plain-English one-liner for a poller event. Falls back to a humanized kind
 *  so a brand-new event kind still reads sensibly instead of as `snake_case`. */
function describe(e: PollerEvent): string {
  const d = (e.detail ?? {}) as Record<string, unknown>;
  const n = (v: unknown) => (Array.isArray(v) ? v.length : Number(v) || 0);
  switch (e.kind) {
    case "new_customer_message":
      return "New message received";
    case "poll_complete": {
      const read = n(d.processed);
      const seen = n(d.threads_seen);
      if (read > 0) return `Read ${read} new message${read === 1 ? "" : "s"}`;
      return seen > 0
        ? `Checked inbox — ${seen} conversation${seen === 1 ? "" : "s"} open`
        : "Checked inbox — nothing new";
    }
    case "draft_upserted":
      return "Drafted a reply — needs your approval";
    case "opus_drafted":
      return "Drafted a second option (Opus)";
    case "auto_sent":
      return "Auto-sent a reply";
    case "approved_sent":
      return "Sent reply (you approved)";
    case "auto_send_skipped":
      return "Skipped auto-send";
    case "startup":
      return "Poller started";
    case "shutdown":
      return "Poller stopped";
    case "sidebar_degraded":
      return "Inbox view blocked (PIN/login wall)";
    case "sidebar_recovered":
      return "Inbox view recovered";
    case "pin_auto_entered":
      return "Entered the security PIN automatically";
    case "settings_env_mismatch":
      return "Settings disagree with this host's .env";
    case "quiet_skip":
      return "Skipped — quiet hours";
    case "paused_skip":
      return "Skipped — poller paused";
    case "command_done":
      return `Ran command${d.kind ? ` (${d.kind})` : ""}`;
    case "approved_sweep":
      return `Delivered ${n(d.sent)} approved repl${n(d.sent) === 1 ? "y" : "ies"}`;
    default:
      if (e.kind.endsWith("_failed") || e.kind.endsWith("_error"))
        return `Problem: ${titleCase(e.kind.replace(/_(failed|error)$/, ""))}`;
      return titleCase(e.kind);
  }
}

type Group = {
  key: string;
  buyer: string | null;
  threadUrl: string | null;
  events: PollerEvent[];
};

/** Cluster consecutive events that share a conversation, so the buyer's name
 *  heads a run of their activity instead of repeating on every line. */
function groupByConversation(events: PollerEvent[]): Group[] {
  const groups: Group[] = [];
  for (const e of events) {
    const key = e.thread_url || (e.buyer_name ? `name:${e.buyer_name}` : "system");
    const last = groups[groups.length - 1];
    if (last && last.key === key) {
      last.events.push(e);
    } else {
      groups.push({ key, buyer: e.buyer_name, threadUrl: e.thread_url, events: [e] });
    }
  }
  return groups;
}

function EventLine({ e }: { e: PollerEvent }) {
  const [open, setOpen] = useState(false);
  const hasDetail = !!e.detail && Object.keys(e.detail).length > 0;
  return (
    <div>
      <button
        className="flex w-full items-baseline gap-2 text-left"
        onClick={() => hasDetail && setOpen((v) => !v)}
      >
        <span className={COLOR[e.level] ?? "text-foreground"}>{describe(e)}</span>
        <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">
          {relativeTs(e.ts)}
        </span>
        {hasDetail &&
          (open ? (
            <ChevronDown className="h-3 w-3 shrink-0 text-muted-foreground" />
          ) : (
            <ChevronRight className="h-3 w-3 shrink-0 text-muted-foreground" />
          ))}
      </button>
      {open && hasDetail && (
        <pre className="mt-1 overflow-x-auto rounded bg-muted/50 p-2 text-[10px] leading-relaxed text-muted-foreground">
          {`kind: ${e.kind}\n${JSON.stringify(e.detail, null, 2)}`}
        </pre>
      )}
    </div>
  );
}

function ConversationGroup({ group }: { group: Group }) {
  const { open } = useChatPanel();
  const buyer = group.buyer;
  const clickable = !!(buyer && group.threadUrl);

  return (
    <div className="rounded-md border border-border/60 p-2.5">
      <div className="mb-1.5 flex items-center gap-1.5 text-xs">
        {clickable ? (
          <button
            className="inline-flex items-center gap-1 font-semibold text-primary hover:underline"
            onClick={() => open(contactId(group.threadUrl as string))}
            title="Open conversation"
          >
            <MessageSquare className="h-3 w-3" /> {buyer}
          </button>
        ) : (
          <span className="font-semibold text-muted-foreground">{buyer ?? "Poller"}</span>
        )}
      </div>
      <div className="space-y-1 text-xs">
        {group.events.map((e) => (
          <EventLine key={e.id} e={e} />
        ))}
      </div>
    </div>
  );
}

const PAGE_SIZE = 50;

export function ActivityFeed() {
  const [page, setPage] = useState(0);
  const { data, isFetching } = usePollerEvents(page, PAGE_SIZE);
  const events = data ?? [];
  const groups = groupByConversation(events);
  // A full page back implies there may be another; a short page is the end.
  const canNext = events.length === PAGE_SIZE;

  return (
    <Card className="p-4">
      <h2 className="mb-2 text-sm font-semibold text-muted-foreground">Activity log</h2>
      <div className="space-y-2">
        {groups.map((g, i) => (
          <ConversationGroup key={`${g.key}-${i}`} group={g} />
        ))}
        {!events.length && (
          <div className="text-xs text-muted-foreground">No recent activity.</div>
        )}
      </div>
      <Pager
        page={page}
        canPrev={page > 0}
        canNext={canNext}
        onPrev={() => setPage((p) => Math.max(0, p - 1))}
        onNext={() => setPage((p) => p + 1)}
        busy={isFetching}
        label={`Page ${page + 1}${canNext ? "" : " · end"}`}
      />
    </Card>
  );
}
