import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { PanelRightClose, PanelRightOpen, Send, Star, X } from "lucide-react";
import { toast } from "sonner";

import {
  useContacts,
  useStats,
  useDrafts,
  useDraftAction,
  useSend,
  usePatchContact,
} from "@/api/hooks";
import type { DraftItem, LeadSummary } from "@/api/types";
import { cn, EBAY_CANNOT_SEND, isEbayThread } from "@/lib/utils";
import { relativeTs } from "@/lib/format";
import { useChatCollapse } from "@/lib/useChatCollapse";
import { useLeadFilters } from "@/lib/useLeadFilters";
import { useIsMobile } from "@/lib/useMediaQuery";
import { PlatformBadge, TierBadge, StageBadge } from "@/components/crm/Badges";
import { LeadsToolbar } from "@/components/leads/LeadsToolbar";
import { ContactDetailPanel } from "@/components/leads/ContactDetailPanel";
import { TagChips } from "@/components/leads/TagsEditor";
import { MobileDetailSheet } from "@/components/layout/MobileDetailSheet";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const DISMISS_STORAGE_KEY = "crm-today-dismissed";

/** Slim single-line reply box that sends without leaving Today. */
function InlineReply({
  id,
  canSend,
  cannotSendReason,
  onSent,
  onCancel,
}: {
  id: string;
  canSend: boolean;
  cannotSendReason?: string;
  onSent: () => void;
  onCancel: () => void;
}) {
  const [text, setText] = React.useState("");
  const send = useSend();

  const submit = async () => {
    const body = text.trim();
    if (!body) return;
    const res = await send.mutateAsync({ id, text: body });
    if (res.ok) {
      setText("");
      onSent();
    } else {
      toast.error(res.error || "Send failed");
    }
  };

  return (
    <div className="mt-2 flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
      <Input
        autoFocus
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") submit();
          if (e.key === "Escape") onCancel();
        }}
        placeholder={canSend ? "Quick reply…" : cannotSendReason || "Manual lead — cannot send"}
        disabled={!canSend}
        className="h-8 flex-1 text-sm"
      />
      <Button
        size="sm"
        className="h-8 gap-1"
        onClick={submit}
        disabled={!canSend || !text.trim() || send.isPending}
      >
        <Send className="h-3.5 w-3.5" />
        {send.isPending ? "Sending…" : "Send"}
      </Button>
    </div>
  );
}

function LeadRow({
  lead,
  draft,
  selected,
  onSelect,
  onHandled,
  onDismiss,
}: {
  lead: LeadSummary;
  draft?: DraftItem;
  selected: boolean;
  onSelect: () => void;
  onHandled: (id: string) => void;
  onDismiss: () => void;
}) {
  const [replying, setReplying] = React.useState(false);
  const patch = usePatchContact();
  const { approve } = useDraftAction();
  const canSend = lead.thread_url.startsWith("http");

  const toggleFavorite = (e: React.MouseEvent) => {
    e.stopPropagation();
    patch.mutate({ id: lead.id, patch: { is_favorite: !lead.is_favorite } });
  };

  const approveDraft = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!draft) return;
    approve.mutate(
      { id: draft.id },
      {
        onSuccess: (res) => {
          if (res.ok) {
            toast.success(res.detail === "queued" ? "Queued to send" : "Sent");
            onHandled(lead.id);
          } else {
            toast.error(res.error || "Send failed");
          }
        },
      }
    );
  };

  return (
    <div
      onClick={onSelect}
      className={cn(
        "w-full cursor-pointer border-b px-3 py-2 text-left transition-colors hover:bg-accent",
        selected && "bg-accent"
      )}
    >
      <div className="flex items-center gap-3">
        <TierBadge tier={lead.tier} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1 truncate font-medium">
            {lead.awaiting_reply && <span title="Awaiting your reply">🔴</span>}
            {lead.buyer_name || "(no name)"}
            <PlatformBadge platform={lead.platform} className="px-1.5 py-0 text-[10px]" />
          </div>
          <div className="truncate text-xs text-muted-foreground">
            {lead.summary || lead.listing_title || "—"}
          </div>
          {lead.tags.length > 0 && (
            <div className="mt-0.5 flex flex-wrap items-center gap-1">
              <TagChips tags={lead.tags} max={3} className="px-1.5 py-0 text-[10px]" />
            </div>
          )}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <StageBadge stage={lead.pipeline_stage} />
          <span className="text-[11px] text-muted-foreground">
            {relativeTs(lead.last_msg_at)}
          </span>
        </div>
      </div>

      {/* Pending draft preview — so you can see exactly what Approve & Send
          would send before tapping it. */}
      {draft && (
        <div
          className={cn(
            "mt-2 whitespace-pre-wrap rounded-md border px-2.5 py-1.5 text-xs",
            draft.needs_seller
              ? "border-amber-400 bg-amber-50 dark:border-amber-500/60 dark:bg-amber-950/40"
              : "border-border bg-muted/50"
          )}
        >
          <span className="font-semibold text-muted-foreground">
            {draft.needs_seller ? "Draft (needs your edit): " : "Will send: "}
          </span>
          {draft.draft || <span className="italic text-muted-foreground">(empty draft)</span>}
        </div>
      )}

      {/* Action row — wraps on narrow widths so nothing overflows. */}
      <div className="mt-2 flex flex-wrap items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 gap-1 px-2"
          onClick={toggleFavorite}
          title={lead.is_favorite ? "Unfavorite" : "Favorite"}
        >
          <Star
            className={cn(
              "h-3.5 w-3.5",
              lead.is_favorite && "fill-amber-400 text-amber-500"
            )}
          />
        </Button>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs"
          onClick={() => setReplying((v) => !v)}
        >
          {replying ? "Cancel" : "Reply"}
        </Button>
        {draft && canSend && !draft.needs_seller && (
          <Button
            size="sm"
            className="h-7 gap-1 px-2 text-xs"
            onClick={approveDraft}
            disabled={approve.isPending}
            title={`Approve & send the pending draft: "${draft.draft.slice(0, 80)}"`}
          >
            <Send className="h-3.5 w-3.5" />
            Approve & Send
          </Button>
        )}
        <Button
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs"
          onClick={onSelect}
        >
          Open chat
        </Button>
        <Button
          variant="ghost"
          size="sm"
          className="ml-auto h-7 gap-1 px-2 text-xs text-muted-foreground hover:text-destructive"
          onClick={onDismiss}
          title="Dismiss from Today (returns if the buyer messages again)"
        >
          <X className="h-3.5 w-3.5" />
          Dismiss
        </Button>
      </div>

      {replying && (
        <InlineReply
          id={lead.id}
          canSend={canSend}
          cannotSendReason={isEbayThread(lead.thread_url) ? EBAY_CANNOT_SEND : undefined}
          onSent={() => {
            setReplying(false);
            onHandled(lead.id);
          }}
          onCancel={() => setReplying(false)}
        />
      )}
    </div>
  );
}

function Section({
  title,
  leads,
  draftsByThread,
  selectedId,
  onSelect,
  onHandled,
  onDismiss,
}: {
  title: string;
  leads: LeadSummary[];
  draftsByThread: Map<string, DraftItem>;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onHandled: (id: string) => void;
  onDismiss: (lead: LeadSummary) => void;
}) {
  return (
    <div>
      <div className="sticky top-0 z-10 bg-muted px-3 py-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {title} · {leads.length}
      </div>
      {leads.length === 0 && (
        <div className="px-3 py-4 text-sm text-muted-foreground">
          Nothing here right now 🎉
        </div>
      )}
      {leads.map((l) => (
        <LeadRow
          key={l.id}
          lead={l}
          draft={draftsByThread.get(l.thread_url)}
          selected={selectedId === l.id}
          onSelect={() => onSelect(l.id)}
          onHandled={onHandled}
          onDismiss={() => onDismiss(l)}
        />
      ))}
    </div>
  );
}

export function TodayPage() {
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [chatCollapsed, toggleChat] = useChatCollapse();
  // Same customer again → collapse/expand the sidebar but KEEP them selected,
  // so reopening the panel returns to whoever was last.
  const selectToggle = React.useCallback(
    (id: string) => {
      if (selectedId === id) {
        toggleChat();
        return;
      }
      if (chatCollapsed) toggleChat();
      setSelectedId(id);
    },
    [selectedId, chatCollapsed, toggleChat]
  );
  const isMobile = useIsMobile();
  const qc = useQueryClient();

  const { data: stats } = useStats();
  // Same shared filter set as the Customers/Pipeline pages (URL + localStorage).
  // Each Today section keeps its anchor (awaiting_reply / favorites) and layers
  // the chosen filters (tier, state, score, draft, search…) on top.
  const { filters, patch, onReset } = useLeadFilters();
  const awaiting = useContacts({
    ...filters,
    awaiting_reply: true,
    sort: "last_activity",
    limit: 100,
  });
  // eBay buyers get their own always-on section, pinned above everything and
  // NOT narrowed by the shared filters: an unanswered eBay buyer canceled an
  // order on 2026-10-15 ("tried communicating on price to ship and have not
  // gotten an answer"). eBay rows are unscored (no analyzer pass), so a tier
  // or score filter would otherwise hide every one of them.
  const ebayAwaiting = useContacts({
    tier: [],
    platform: "ebay",
    awaiting_reply: true,
    sort: "last_activity",
    limit: 50,
  });
  const favorites = useContacts({
    ...filters,
    favorites: true,
    sort: "last_activity",
    limit: 100,
  });
  const drafts = useDrafts("pending");

  // Pending drafts keyed by thread so each row can offer Approve & Send.
  const draftsByThread = React.useMemo(() => {
    const m = new Map<string, DraftItem>();
    for (const d of drafts.data?.items ?? []) m.set(d.thread_url, d);
    return m;
  }, [drafts.data]);

  // Optimistic auto-drop: once a lead is replied to / approved, hide it from
  // "Needs your reply" immediately. `awaiting_reply` is computed server-side
  // (last message must be from the seller), so on the queued/cloud send path
  // the row won't drop on its own until the poller actually sends — hence the
  // local set. We prune ids the server no longer reports as awaiting, so a
  // buyer's later reply re-surfaces the lead correctly.
  const [handledIds, setHandledIds] = React.useState<Set<string>>(new Set());
  const awaitingItems = awaiting.data?.items ?? [];
  React.useEffect(() => {
    const live = new Set(awaitingItems.map((i) => i.id));
    setHandledIds((prev) => {
      const next = new Set([...prev].filter((id) => live.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [awaitingItems]);

  const markHandled = React.useCallback(
    (id: string) => {
      setHandledIds((prev) => new Set(prev).add(id));
      qc.invalidateQueries({ queryKey: ["contacts"] });
      qc.invalidateQueries({ queryKey: ["stats"] });
    },
    [qc]
  );

  // Dismissing a lead hides it from Today and persists across reloads. We store
  // the last_msg_at at dismiss time, so if the buyer messages again (newer
  // last_msg_at) the lead returns — you never lose a re-engaged buyer.
  const [dismissed, setDismissed] = React.useState<Record<string, string>>(() => {
    try {
      return JSON.parse(localStorage.getItem(DISMISS_STORAGE_KEY) || "{}");
    } catch {
      return {};
    }
  });
  const dismiss = React.useCallback((lead: LeadSummary) => {
    setDismissed((prev) => {
      const next = { ...prev, [lead.id]: lead.last_msg_at ?? "" };
      localStorage.setItem(DISMISS_STORAGE_KEY, JSON.stringify(next));
      return next;
    });
  }, []);
  const isDismissed = React.useCallback(
    (lead: LeadSummary) =>
      lead.id in dismissed && (lead.last_msg_at ?? "") <= dismissed[lead.id],
    [dismissed]
  );

  const visibleEbay = (ebayAwaiting.data?.items ?? []).filter(
    (l) => !handledIds.has(l.id) && !isDismissed(l)
  );
  const visibleAwaiting = awaitingItems.filter(
    (l) => !handledIds.has(l.id) && !isDismissed(l) && l.platform !== "ebay"
  );
  const visibleFavorites = (favorites.data?.items ?? []).filter(
    (l) => !isDismissed(l)
  );

  return (
    <div className="flex h-full">
      <section className="flex min-w-0 flex-1 flex-col border-r bg-card">
        <div className="border-b px-4 py-3">
          <h1 className="text-lg font-bold">🏠 Today</h1>
          <p className="text-sm text-muted-foreground">
            {stats?.awaiting_reply ?? 0} awaiting your reply · {stats?.favorites ?? 0}{" "}
            you're following
          </p>
        </div>
        <LeadsToolbar
          filters={filters}
          onChange={patch}
          onReset={onReset}
          total={visibleEbay.length + visibleAwaiting.length + visibleFavorites.length}
          isFetching={awaiting.isFetching || favorites.isFetching}
        />
        <div className="min-h-0 flex-1 overflow-auto">
          {visibleEbay.length > 0 && (
            <Section
              title="🛒 eBay — needs your reply (reply on eBay)"
              leads={visibleEbay}
              draftsByThread={draftsByThread}
              selectedId={selectedId}
              onSelect={selectToggle}
              onHandled={markHandled}
              onDismiss={dismiss}
            />
          )}
          <Section
            title="Needs your reply"
            leads={visibleAwaiting}
            draftsByThread={draftsByThread}
            selectedId={selectedId}
            onSelect={selectToggle}
            onHandled={markHandled}
            onDismiss={dismiss}
          />
          <Section
            title="Following up"
            leads={visibleFavorites}
            draftsByThread={draftsByThread}
            selectedId={selectedId}
            onSelect={selectToggle}
            onHandled={markHandled}
            onDismiss={dismiss}
          />
        </div>
      </section>

      <aside
        className={cn(
          "hidden flex-col overflow-hidden bg-card lg:flex",
          chatCollapsed
            ? "w-10 shrink-0 items-center pt-2"
            : "w-[clamp(24rem,36%,34rem)] shrink-0"
        )}
      >
        <div
          className={cn(
            !chatCollapsed && "flex shrink-0 justify-end border-b px-1 py-0.5"
          )}
        >
          <Button
            variant="ghost"
            size="sm"
            onClick={toggleChat}
            title={chatCollapsed ? "Show chat panel" : "Hide chat panel"}
            className="h-7 w-7 p-0"
          >
            {chatCollapsed ? (
              <PanelRightOpen className="h-4 w-4" />
            ) : (
              <PanelRightClose className="h-4 w-4" />
            )}
          </Button>
        </div>
        {!chatCollapsed &&
          (selectedId ? (
            <ContactDetailPanel id={selectedId} embedded />
          ) : (
            <div className="flex h-full items-center justify-center text-muted-foreground">
              Select someone to respond
            </div>
          ))}
      </aside>

      {/* Mobile: tapping a lead opens the full conversation as an overlay. */}
      <MobileDetailSheet
        open={isMobile && !!selectedId}
        onOpenChange={(o) => !o && setSelectedId(null)}
        title="Conversation"
      >
        {selectedId && <ContactDetailPanel id={selectedId} embedded />}
      </MobileDetailSheet>
    </div>
  );
}
