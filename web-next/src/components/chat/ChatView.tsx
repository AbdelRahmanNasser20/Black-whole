import { useEffect, useRef, type ReactNode } from "react";
import { Copy, ExternalLink, RotateCw, Sparkles, UserRound, X, MessageCircle } from "lucide-react";
import { toast } from "sonner";

import {
  useAnalyzeThread,
  useContact,
  useDrafts,
  useMessages,
  useRefreshThread,
  useResolveProfile,
} from "@/api/hooks";
import {
  cn,
  conversationUrl,
  copyText,
  ebayProfileUrl,
  isEbayThread,
  threadLinkUrl,
  EBAY_CANNOT_SEND,
} from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { PersonalLinks } from "@/components/leads/PersonalLinks";
import { PlatformBadge, TierBadge } from "@/components/crm/Badges";
import { ContactContextStrip } from "@/components/leads/ContactContextStrip";
import { MessageBubble } from "./MessageBubble";
import { Composer } from "./Composer";

/**
 * The one conversation header used everywhere: buyer name + tier + link to
 * the live Facebook thread, the listing (linked when we have its URL), and
 * the Analyze / Reload actions. Pages that show a detail pane mount this at
 * the very top and pass `hideHeader` to the ChatView below it.
 */
export function ChatHeader({ id, onClose }: { id: string; onClose?: () => void }) {
  const { data: lead } = useContact(id);
  const refresh = useRefreshThread();
  const analyze = useAnalyzeThread();
  const resolveProfile = useResolveProfile();
  // eBay buyers: no Facebook thread/profile/re-scrape — link out to eBay and
  // reply there (ebay-messages skill); the eBay sync brings the lines back.
  const ebay = isEbayThread(lead?.thread_url);
  const threadHref = threadLinkUrl(lead?.thread_url);

  const runResolveProfile = () =>
    resolveProfile.mutate(id, {
      onSuccess: (res) => {
        if (!res.ok) toast.error(res.error || "Profile lookup failed");
        else toast.success(res.detail || "Profile link saved");
      },
      onError: (e) => toast.error((e as Error).message || "Profile lookup failed"),
    });

  const runAnalyze = () =>
    analyze.mutate(id, {
      onSuccess: (res) => {
        if (!res.ok) {
          toast.error(res.error || "Analyze failed");
          return;
        }
        if (res.queued) {
          toast.success(res.detail || "Queued — the poller will analyze this thread shortly.");
          return;
        }
        const bits = [
          res.tier,
          res.quantity != null ? `${res.quantity} chairs` : null,
          res.state,
        ].filter(Boolean);
        toast.success(
          [
            "Re-analyzed",
            res.inserted ? `+${res.inserted} new msg` : null,
            bits.join(" · ") || null,
          ]
            .filter(Boolean)
            .join(" · ")
        );
      },
      onError: (e) => toast.error((e as Error).message || "Analyze failed"),
    });

  return (
    <>
      <div className="flex items-start justify-between gap-2 border-b px-4 py-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            {threadHref ? (
              <a
                href={threadHref}
                target="_blank"
                rel="noreferrer"
                title={ebay ? "Open eBay Messages (find this buyer by username)" : "Open this conversation on Facebook"}
                className="group flex min-w-0 items-center gap-1.5 hover:underline"
              >
                <span className="truncate font-semibold">
                  {lead?.buyer_name || "Conversation"}
                </span>
                <ExternalLink className="h-4 w-4 shrink-0 text-muted-foreground group-hover:text-foreground" />
              </a>
            ) : (
              <span className="truncate font-semibold">{lead?.buyer_name || "Conversation"}</span>
            )}
            <TierBadge tier={lead?.tier} />
            <PlatformBadge platform={lead?.platform} />
          </div>
          <PersonalLinks lead={lead} />
          {lead?.listing_title &&
            (lead.listing_url ? (
              <a
                href={lead.listing_url}
                target="_blank"
                rel="noreferrer"
                className="block truncate text-xs text-primary hover:underline"
              >
                🪑 {ebay ? "eBay item: " : ""}{lead.listing_title}
              </a>
            ) : (
              <div className="truncate text-xs text-muted-foreground">
                🪑 {ebay ? "eBay item: " : ""}{lead.listing_title}
              </div>
            ))}
          {ebay && lead?.listing_lot_id && (
            <div className="truncate text-xs text-muted-foreground">
              📦 Lot {lead.listing_lot_id}
            </div>
          )}
          {/* Tag chips moved into the ContactContextStrip mounted directly
              below this header (every surface), so they aren't duplicated. */}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          {ebay && ebayProfileUrl(lead?.thread_url) ? (
            <Button
              variant="outline"
              size="sm"
              className="gap-1"
              onClick={() => window.open(ebayProfileUrl(lead?.thread_url)!, "_blank", "noreferrer")}
              title={`Open the buyer's eBay profile\n${ebayProfileUrl(lead?.thread_url)}`}
            >
              <UserRound className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">eBay profile</span>
            </Button>
          ) : null}
          {ebay ? null : lead?.fb_profile_url ? (
            <div className="flex items-center">
              <Button
                variant="outline"
                size="sm"
                className="gap-1"
                onClick={() => window.open(lead.fb_profile_url!, "_blank", "noreferrer")}
                title={`Open the buyer's personal Facebook profile\n${lead.fb_profile_url}`}
              >
                <UserRound className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Profile</span>
              </Button>
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8 text-muted-foreground"
                onClick={() => copyText(lead.fb_profile_url!, "Copied profile link")}
                title="Copy the profile link"
              >
                <Copy className="h-3.5 w-3.5" />
              </Button>
            </div>
          ) : (
            <Button
              variant="outline"
              size="sm"
              className="gap-1"
              onClick={runResolveProfile}
              disabled={resolveProfile.isPending || !conversationUrl(lead?.thread_url)}
              title="Find and save the buyer's personal Facebook profile link (opens this thread's member list in the local browser; nothing is sent)"
            >
              <UserRound className={cn("h-3.5 w-3.5", resolveProfile.isPending && "animate-pulse")} />
              <span className="hidden sm:inline">
                {resolveProfile.isPending ? "Finding…" : "Find profile"}
              </span>
            </Button>
          )}
          {lead?.personal_thread_url ? (
            <div className="flex items-center">
              <Button
                variant="outline"
                size="sm"
                className="gap-1"
                onClick={() => window.open(lead.personal_thread_url!, "_blank", "noreferrer")}
                title={`Open the buyer's PERSONAL Messenger chat (not the marketplace thread)\n${lead.personal_thread_url}`}
              >
                <MessageCircle className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Chat</span>
              </Button>
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8 text-muted-foreground"
                onClick={() => copyText(lead.personal_thread_url!, "Copied personal chat link")}
                title="Copy the personal chat link"
              >
                <Copy className="h-3.5 w-3.5" />
              </Button>
            </div>
          ) : null}
          {!ebay && (<>
          <Button
            variant="default"
            size="sm"
            onClick={runAnalyze}
            disabled={analyze.isPending}
            className="gap-1"
            title="Re-scrape this thread for fresh messages, then re-run the AI analyzer (updates tier, score, quantity, location & summary)"
          >
            <Sparkles className={cn("h-3.5 w-3.5", analyze.isPending && "animate-pulse")} />
            <span className="hidden sm:inline">
              {analyze.isPending ? "Analyzing…" : "Analyze"}
            </span>
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              refresh.mutate(id, {
                onSuccess: (res) => {
                  if (res.queued)
                    toast.success(res.detail || "Queued — the poller will reload this thread shortly.");
                  else if (!res.ok) toast.error(res.error || "Reload failed");
                },
              })
            }
            disabled={refresh.isPending}
            className="gap-1"
            title="Re-scrape this thread from Facebook (messages only, no AI)"
          >
            <RotateCw className={cn("h-3.5 w-3.5", refresh.isPending && "animate-spin")} />
            <span className="hidden sm:inline">Reload</span>
          </Button>
          </>)}
          {onClose && (
            <Button variant="ghost" size="icon" className="h-8 w-8" onClick={onClose}>
              <X className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>

      {refresh.data && !refresh.data.ok && (
        <div className="bg-destructive/10 px-4 py-1 text-xs text-destructive">
          {refresh.data.error}
        </div>
      )}
      {refresh.data?.queued && (
        <div className="bg-muted px-4 py-1 text-xs text-muted-foreground">
          {refresh.data.detail || "Queued — the poller will reload this thread shortly."}
        </div>
      )}
    </>
  );
}

export function ChatView({
  id,
  onClose,
  footer,
  embedded = false,
  hideHeader = false,
}: {
  id: string;
  onClose?: () => void;
  footer?: ReactNode;
  embedded?: boolean;
  /** Omit the header entirely — for pages that already mount <ChatHeader>
   *  at the top of their panel, above the detail pane. */
  hideHeader?: boolean;
}) {
  const { data: lead } = useContact(id);
  const { data: messages, isLoading } = useMessages(id);
  const { data: drafts } = useDrafts("pending");
  const endRef = useRef<HTMLDivElement>(null);

  // The AI draft (if any) queued for this thread, surfaced in the composer so
  // the operator can edit & send it right here.
  const pendingDraft = lead?.thread_url
    ? drafts?.items.find((d) => d.thread_url === lead.thread_url)
    : undefined;

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "auto" });
  }, [messages?.items.length]);

  const canSend = !!lead?.thread_url?.startsWith("http");

  const panel = (
    <div
      className={cn(
        "flex h-full w-full flex-col bg-card",
        !embedded && "max-w-xl shadow-2xl"
      )}
      onClick={(e) => e.stopPropagation()}
    >
      {!hideHeader && <ChatHeader id={id} onClose={onClose} />}
      {/* Collapsed-by-default context strip: tags + stage + notes editable in
          any chat panel without shrinking the transcript. Pages that mount
          their own detail pane above (hideHeader) bring their own strip. */}
      {!hideHeader && <ContactContextStrip id={id} />}

      <div className="flex-1 space-y-2 overflow-auto bg-muted/40 p-4">
        {isLoading && (
          <div className="text-center text-muted-foreground">Loading messages…</div>
        )}
        {messages?.items.map((m) => (
          <MessageBubble key={m.id} msg={m} />
        ))}
        {messages && messages.items.length === 0 && (
          <div className="text-center text-sm text-muted-foreground">
            No messages captured yet. Click 🔄 Reload.
          </div>
        )}
        <div ref={endRef} />
      </div>

      {footer}
      <Composer
        key={id}
        id={id}
        canSend={canSend}
        cannotSendReason={isEbayThread(lead?.thread_url) ? EBAY_CANNOT_SEND : undefined}
        draftId={pendingDraft?.id}
        draftText={pendingDraft?.draft}
        draftRuleId={pendingDraft?.rule_id}
        draftNeedsSeller={pendingDraft?.needs_seller}
      />
    </div>
  );

  if (embedded) return panel;

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/30" onClick={onClose}>
      {panel}
    </div>
  );
}
