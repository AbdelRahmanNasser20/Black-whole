import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { ChevronLeft, ChevronRight, GripHorizontal, Sparkles } from "lucide-react";

import type { DraftItem } from "@/api/types";
import { useStageMeta } from "@/lib/stages";
import {
  useAltOptions,
  useAltPhotoIntro,
  useContact,
  useDraftAction,
  useMessages,
  usePatchContact,
  useRedraftOpus,
  useRefreshThread,
  useSendPhotos,
  useSuggest,
} from "@/api/hooks";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { TierBadge } from "@/components/crm/Badges";
import { ListingImage } from "@/components/crm/ListingImage";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { MessageBubble } from "@/components/chat/MessageBubble";

/**
 * Tinder-style presentation of the Ready-to-Send queue: one full card at a
 * time with the whole deal on it — pipeline stage, flags, the live chat, both
 * model drafts, alt-chair recommendation, and a free-write composer. Swipe (or
 * arrow-key / button): right = Approve & Send, left = Skip, up = Dismiss.
 *
 * The deck list is frozen locally so approving/dismissing (which refetches and
 * drops the row) never reshuffles the cards under you; new drafts append.
 *
 * Navigation is decoupled from actions: ←/→ (and the ‹ Prev · Next › buttons)
 * just walk the deck to read chats — nothing sends or mutates. Sending is a
 * deliberate Enter / green button / swipe-right; ↑ / swipe-up dismisses.
 */
export function SequenceDeck({
  items,
  compact = false,
}: {
  items: DraftItem[];
  // Focus mode: shorten the chat pane so the whole card — including the swipe
  // controls — fits one screen without scrolling.
  compact?: boolean;
}) {
  const [deck, setDeck] = useState<DraftItem[]>([]);
  const [pos, setPos] = useState(0);

  useEffect(() => {
    setDeck((prev) => {
      if (prev.length === 0) return items;
      const seen = new Set(prev.map((d) => d.id));
      // Refresh existing cards with latest server data, keep order + position,
      // and append any genuinely-new drafts to the end.
      const merged = prev.map((p) => items.find((i) => i.id === p.id) ?? p);
      const added = items.filter((d) => !seen.has(d.id));
      return [...merged, ...added];
    });
  }, [items]);

  // Actions advance PAST the last card (→ the "cleared the deck" screen);
  // navigation CLAMPS inside the deck so browsing never triggers the celebration.
  const advance = useCallback(() => setPos((p) => p + 1), []);
  const next = useCallback(
    () => setPos((p) => Math.min(p + 1, Math.max(0, deck.length - 1))),
    [deck.length]
  );
  const prev = useCallback(() => setPos((p) => Math.max(0, p - 1)), []);

  const done = pos >= deck.length;
  const current = deck[pos];
  const atStart = pos === 0;
  const atEnd = pos >= deck.length - 1;

  return (
    <div className={cn("mx-auto max-w-2xl", compact && "flex h-full flex-col")}>
      <div className="mb-3 flex shrink-0 items-center justify-between">
        <div className="flex flex-col">
          <span className="text-sm font-semibold text-muted-foreground">
            {deck.length === 0
              ? "No cards"
              : `Card ${Math.min(pos + 1, deck.length)} / ${deck.length}`}
          </span>
          <span className="text-[11px] text-muted-foreground/70">
            ← → browse · Enter send · ↑ dismiss
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <Button
            variant="outline"
            size="sm"
            onClick={prev}
            disabled={atStart}
            className="gap-1"
          >
            <ChevronLeft className="h-3.5 w-3.5" /> Prev
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={next}
            disabled={atEnd}
            className="gap-1"
          >
            Next <ChevronRight className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {deck.length === 0 && (
        <div className="rounded-2xl border border-dashed p-12 text-center text-muted-foreground">
          Nothing staged. Run a prep pass above, or let the poller queue replies.
        </div>
      )}

      {deck.length > 0 && done && (
        <div className="rounded-2xl border border-dashed p-12 text-center">
          <div className="mb-2 text-4xl">🎉</div>
          <div className="font-semibold">You cleared the deck.</div>
          <div className="mb-4 text-sm text-muted-foreground">
            {deck.length} card{deck.length === 1 ? "" : "s"} reviewed.
          </div>
          <Button variant="outline" onClick={() => setPos(0)}>
            ↺ Review from the top
          </Button>
        </div>
      )}

      {current && !done && (
        <DeckCard
          key={current.id}
          draft={current}
          onSend={advance}
          onDismiss={advance}
          onNext={next}
          onPrev={prev}
          compact={compact}
        />
      )}
    </div>
  );
}

type FlyDir = "left" | "right" | "up";

function DeckCard({
  draft,
  onSend,
  onDismiss,
  onNext,
  onPrev,
  compact,
}: {
  draft: DraftItem;
  onSend: () => void;
  onDismiss: () => void;
  onNext: () => void;
  onPrev: () => void;
  compact?: boolean;
}) {
  const { data: contact } = useContact(draft.id);
  const { data: messages, isLoading: msgsLoading } = useMessages(draft.id);
  const patch = usePatchContact();
  const { stages } = useStageMeta();
  const { approve, dismiss } = useDraftAction();
  const redraftOpus = useRedraftOpus();
  const refresh = useRefreshThread();
  const altOptions = useAltOptions();
  const sendPhotos = useSendPhotos();
  const photoIntro = useAltPhotoIntro();
  const suggest = useSuggest();

  const [text, setText] = useState(draft.draft);
  const [hint, setHint] = useState("");
  const [lotId, setLotId] = useState(draft.alt_listing_lot_id ?? "");
  const [leaving, setLeaving] = useState<FlyDir | null>(null);
  const chatRef = useRef<HTMLDivElement>(null);

  useEffect(() => setText(draft.draft), [draft.id, draft.draft]);
  // Scroll the chat pane itself rather than `scrollIntoView` on a sentinel —
  // that walked up and scrolled the page container too, pushing the card's
  // header (and, in focus mode, the deck counter) off screen.
  useEffect(() => {
    const el = chatRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages?.items.length]);

  // `needs_seller` is a warning (amber card + redactor note), not a hard block:
  // once you've reviewed/written a reply you can send it. The only real gate is
  // a live Messenger thread (manual/synthetic imports can't be messaged here);
  // the empty-text check on the Send button still stops blank sends.
  const canSend = draft.thread_url.startsWith("http");
  const busy = approve.isPending || dismiss.isPending || !!leaving;

  const fly = useCallback((dir: FlyDir, cb: () => void) => {
    setLeaving(dir);
    window.setTimeout(cb, 200);
  }, []);

  const doSend = useCallback(async () => {
    if (busy) return;
    if (!canSend) {
      toast.error("Can't message this lead — it has no live Messenger thread (manual/import).");
      return;
    }
    if (!text.trim()) {
      toast.error("Message is empty.");
      return;
    }
    const res = await approve.mutateAsync({ id: draft.id, text });
    if (res.ok) {
      toast.success(
        res.detail === "queued"
          ? "Queued — the poller will send it shortly."
          : "Sent."
      );
      fly("right", onSend);
    } else if (res.detail === "superseded") {
      // The operator already replied here himself (BWCRM-68 lever #1). Don't
      // leave a dead end — let him insist from the toast.
      toast.error(res.error || "You've already replied in this thread.", {
        action: {
          label: "Send anyway",
          onClick: () => {
            void approve
              .mutateAsync({ id: draft.id, text, force: true })
              .then((r) => {
                if (r.ok) {
                  toast.success("Sent.");
                  fly("right", onSend);
                } else toast.error(r.error || "Send failed");
              });
          },
        },
      });
    } else {
      toast.error(res.error || "Send failed");
    }
  }, [busy, canSend, text, approve, draft.id, fly, onSend]);

  const doDismiss = useCallback(async () => {
    if (busy) return;
    await dismiss.mutateAsync(draft.id);
    fly("up", onDismiss);
  }, [busy, dismiss, draft.id, fly, onDismiss]);

  // Swipe-left "next": a brief fly-off for gesture feedback, then advance.
  const doNext = useCallback(() => {
    if (busy) return;
    fly("left", onNext);
  }, [busy, fly, onNext]);

  // Keyboard: arrows BROWSE (pure nav, instant, no mutation), Enter SENDS, ↑
  // dismisses. While typing in the composer only Cmd/Ctrl+Enter is honored
  // (sends) — every other key belongs to the textarea.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      const typing =
        !!t &&
        (t.tagName === "TEXTAREA" || t.tagName === "INPUT" || t.isContentEditable);
      if (typing) {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          void doSend();
        }
        return;
      }
      if (e.key === "ArrowRight") { e.preventDefault(); onNext(); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); onPrev(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); void doDismiss(); }
      else if (e.key === "Enter") { e.preventDefault(); void doSend(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [doSend, onNext, onPrev, doDismiss]);

  // --- pointer drag on the grab handle only (the card body scrolls/selects) ---
  const [drag, setDrag] = useState<{ dx: number; dy: number } | null>(null);
  const start = useRef<{ x: number; y: number } | null>(null);
  const THRESH = 120;

  const onPointerDown = (e: React.PointerEvent) => {
    if (busy) return;
    start.current = { x: e.clientX, y: e.clientY };
    setDrag({ dx: 0, dy: 0 });
    (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent) => {
    if (!start.current) return;
    setDrag({ dx: e.clientX - start.current.x, dy: e.clientY - start.current.y });
  };
  const onPointerUp = () => {
    if (!start.current || !drag) { start.current = null; setDrag(null); return; }
    const { dx, dy } = drag;
    start.current = null;
    setDrag(null);
    if (dy < -THRESH && Math.abs(dy) > Math.abs(dx)) void doDismiss();
    else if (dx > THRESH) void doSend();
    else if (dx < -THRESH) doNext();
  };

  // Card transform: follow the drag, or fly off on commit.
  const transform = leaving
    ? leaving === "right"
      ? "translateX(140%) rotate(8deg)"
      : leaving === "left"
      ? "translateX(-140%) rotate(-8deg)"
      : "translateY(-140%)"
    : drag
    ? `translate(${drag.dx}px, ${drag.dy}px) rotate(${drag.dx / 40}deg)`
    : undefined;

  const dropped = Array.isArray(draft.redact_dropped)
    ? (draft.redact_dropped as string[])
    : [];
  const lots = altOptions.data?.items ?? [];
  const selLot = lots.find((l) => l.lot_id === lotId);
  const canSendPhotos =
    !!selLot && selLot.photo_count > 0 && draft.thread_url.startsWith("http");

  const onDraftPhotoIntro = async () => {
    if (!lotId) return;
    const res = await photoIntro.mutateAsync({ id: draft.id, lot_id: lotId });
    if (res.error) toast.error(res.error);
    else {
      setText(res.text);
      toast.success("Photo intro drafted — review it, then send the photos.");
    }
  };
  const onSendPhotos = async () => {
    if (!lotId) return;
    const res = await sendPhotos.mutateAsync({ id: draft.id, lot_id: lotId, text });
    if (res.ok) {
      toast.success(
        res.detail === "queued"
          ? "Photos queued — the poller will send them shortly."
          : "Photos sent."
      );
      fly("right", onSend);
    } else {
      toast.error(res.error || "Photo send failed");
    }
  };

  const flag = (key: "is_favorite" | "is_watchlist" | "is_unserious" | "is_hidden") => {
    if (!contact) return;
    patch.mutate({ id: draft.id, patch: { [key]: !contact[key] } });
  };

  return (
    <div className={cn("relative", compact && "min-h-0 flex-1")}>
      {/* swipe hint tints */}
      <div
        className={cn(
          "pointer-events-none absolute inset-0 z-10 rounded-2xl transition-opacity",
          drag && drag.dx > 40 && "bg-emerald-500/10 opacity-100",
          drag && drag.dx < -40 && "bg-muted opacity-100",
          drag && drag.dy < -40 && Math.abs(drag.dy) > Math.abs(drag.dx) && "bg-red-500/10 opacity-100",
          (!drag || (Math.abs(drag.dx) <= 40 && drag.dy > -40)) && "opacity-0"
        )}
      />
      <div
        className={cn(
          "overflow-hidden rounded-2xl border bg-card shadow-lg",
          leaving ? "transition-transform duration-200 ease-in" : drag ? "" : "transition-transform",
          draft.needs_seller && "border-amber-400",
          // Focus mode: the card is exactly as tall as the space it's given, so
          // the swipe controls are always on screen. Only the middle scrolls.
          compact && "flex h-full flex-col"
        )}
        style={{ transform }}
      >
        {/* grab handle / header — the only draggable strip */}
        <div
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          className="flex shrink-0 cursor-grab touch-none select-none items-start gap-3 border-b bg-card px-4 py-3 active:cursor-grabbing"
        >
          <GripHorizontal className="mt-1 h-4 w-4 shrink-0 text-muted-foreground/60" />
          <ListingImage src={draft.listing_photo} className="h-11 w-11" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold">{draft.buyer_name || "(no name)"}</span>
              <TierBadge tier={draft.tier} />
              {draft.awaiting_reply && (
                <Badge variant="soft" className="bg-amber-100 text-amber-800">
                  awaiting reply
                </Badge>
              )}
              {draft.needs_seller && (
                <Badge variant="soft" className="bg-amber-100 text-amber-800">
                  needs seller
                </Badge>
              )}
              {draft.ladder_step && (
                <Badge variant="soft" className="bg-indigo-100 text-indigo-700">
                  ⟦ {draft.ladder_step} ⟧
                </Badge>
              )}
            </div>
            {draft.listing_title && (
              <div className="truncate text-xs text-muted-foreground">{draft.listing_title}</div>
            )}
          </div>
        </div>

        {/* pipeline + flags row (above the chat) */}
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-4 py-2.5">
          <Select
            value={contact?.pipeline_stage}
            onValueChange={(v) => patch.mutate({ id: draft.id, patch: { pipeline_stage: v } })}
            disabled={!contact || patch.isPending}
          >
            <SelectTrigger className="h-8 w-auto gap-1 rounded-full border-primary/40 bg-primary/5 px-3 text-xs font-bold text-primary">
              <span className="text-[10px] uppercase tracking-wide opacity-70">Pipeline</span>
              <SelectValue placeholder="—" />
            </SelectTrigger>
            <SelectContent>
              {stages.map((s) => (
                <SelectItem key={s.key} value={s.key} className="text-xs">
                  {s.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <FlagBtn on={!!contact?.is_favorite} onClick={() => flag("is_favorite")}>⭐ Favorite</FlagBtn>
          <FlagBtn on={!!contact?.is_watchlist} onClick={() => flag("is_watchlist")}>👁 Watchlist</FlagBtn>
          <FlagBtn on={!!contact?.is_unserious} onClick={() => flag("is_unserious")}>🚫 Unserious</FlagBtn>
          <FlagBtn on={!!contact?.is_hidden} onClick={() => flag("is_hidden")}>🙈 Hide</FlagBtn>
          {draft.thread_url.startsWith("http") && (
            <a
              href={draft.thread_url}
              target="_blank"
              rel="noreferrer"
              className="rounded-full border px-2.5 py-1 text-[11px] font-semibold text-muted-foreground hover:bg-muted"
            >
              ↗ Facebook
            </a>
          )}
          <Button
            variant="ghost"
            size="sm"
            className="ml-auto h-7 px-2 text-[11px]"
            onClick={() => refresh.mutate(draft.id)}
            disabled={refresh.isPending}
          >
            {refresh.isPending ? "🔄…" : "🔄 Reload"}
          </Button>
        </div>

        {/* live chat */}
        <div
          ref={chatRef}
          className={cn(
            "space-y-2 overflow-auto bg-muted/40 px-4 py-3",
            compact ? "max-h-[28vh] shrink-0" : "max-h-[46vh]"
          )}
        >
          {msgsLoading && <div className="text-center text-sm text-muted-foreground">Loading messages…</div>}
          {messages?.items.map((m) => (
            <MessageBubble key={m.id} msg={m} />
          ))}
          {messages && messages.items.length === 0 && (
            <div className="text-center text-sm text-muted-foreground">
              No messages captured yet. Hit 🔄 Reload.
            </div>
          )}
        </div>

        <div
          className={cn(
            "space-y-3 px-4 py-3",
            compact && "min-h-0 flex-1 overflow-auto"
          )}
        >
          {dropped.length > 0 && (
            <div className="rounded bg-amber-100 px-2 py-1 text-xs text-amber-800">
              Redactor stripped: {dropped.join(", ")}.
            </div>
          )}

          {/* two-model suggestions (compact, read-only) → load into composer */}
          <div className="grid gap-2 sm:grid-cols-2">
            <Suggestion label="🤖 gpt-oss" text={draft.draft} onUse={() => setText(draft.draft)} />
            <Suggestion
              label="🧠 Opus"
              violet
              text={draft.opus_draft}
              onUse={() => draft.opus_draft && setText(draft.opus_draft)}
              action={
                <button
                  className="text-[10px] font-semibold text-violet-700 hover:underline disabled:opacity-50"
                  onClick={() => redraftOpus.mutate(draft.id)}
                  disabled={redraftOpus.isPending}
                >
                  {redraftOpus.isPending ? "…" : draft.opus_draft ? "↻ regen" : "✨ gen"}
                </button>
              }
            />
          </div>

          {/* recommend other chairs + contextual photo-intro */}
          <div className="rounded-xl border border-dashed border-emerald-300 bg-emerald-50/40 p-2.5">
            <div className="mb-1.5 text-[11px] font-extrabold uppercase tracking-wide text-emerald-700">
              🪑 Recommend other chairs
            </div>
            <select
              value={lotId}
              onChange={(e) => setLotId(e.target.value)}
              disabled={altOptions.isLoading}
              className="mb-2 h-8 w-full rounded-md border bg-background px-2 text-xs"
            >
              <option value="">
                {altOptions.isLoading ? "Loading chair lots…" : "Pick a lot to offer…"}
              </option>
              {lots.map((l) => (
                <option key={l.lot_id} value={l.lot_id}>
                  {`${l.title || l.lot_id}${[l.city, l.state].filter(Boolean).join(", ") ? ` · ${[l.city, l.state].filter(Boolean).join(", ")}` : ""}${l.units_left != null ? ` · ~${l.units_left}${l.availability === "incoming" ? " incoming" : ""}` : ""}${l.photo_count > 0 ? ` · 📎${l.photo_count}` : ""}`}
                </option>
              ))}
            </select>
            <div className="flex flex-wrap gap-2">
              <Button
                variant="secondary"
                size="sm"
                className="gap-1"
                onClick={onDraftPhotoIntro}
                disabled={!lotId || photoIntro.isPending}
                title="Draft a message asking if the buyer wants this lot (loads into the composer)"
              >
                <Sparkles className="h-3.5 w-3.5" />
                {photoIntro.isPending ? "Drafting…" : "✨ Draft photo intro"}
              </Button>
              {selLot && (
                <Button
                  size="sm"
                  variant="secondary"
                  className="gap-1"
                  onClick={onSendPhotos}
                  disabled={!canSendPhotos || sendPhotos.isPending}
                  title={
                    selLot.photo_count === 0
                      ? "This lot has no photos on disk"
                      : "Send this lot's photos with the composer text as the note"
                  }
                >
                  📎{" "}
                  {sendPhotos.isPending
                    ? "Sending…"
                    : `Send ${selLot.photo_count} photo${selLot.photo_count === 1 ? "" : "s"} + message`}
                </Button>
              )}
            </div>
          </div>

          {/* your message (what sends) */}
          <div className="rounded-xl border border-primary/40 bg-primary/5 p-2.5">
            <div className="mb-1.5 flex items-center justify-between">
              <span className="text-xs font-bold">
                ✍️ Your message{" "}
                <span className="font-normal text-muted-foreground">— what sends on swipe right</span>
              </span>
            </div>
            <div className="mb-2 flex gap-2">
              <input
                value={hint}
                onChange={(e) => setHint(e.target.value)}
                placeholder="AI hint (optional), e.g. 'confirm pickup Sat'"
                className="h-7 flex-1 rounded-md border bg-background px-2 text-xs"
              />
              <Button
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2 text-[11px]"
                onClick={async () => {
                  const res = await suggest.mutateAsync({ id: draft.id, intent_hint: hint });
                  if (res.error) toast.error(res.error);
                  else setText(res.draft);
                }}
                disabled={suggest.isPending}
              >
                <Sparkles className="h-3.5 w-3.5" />
                {suggest.isPending ? "…" : "Suggest"}
              </Button>
            </div>
            <Textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={3}
              placeholder={
                draft.needs_seller
                  ? "Needs your review — write the reply here."
                  : "Type your own message…"
              }
            />
          </div>
        </div>

        {/* swipe controls */}
        <div className="flex shrink-0 items-center justify-center gap-6 border-t bg-card px-4 py-4">
          <SwipeBtn label="↑ Dismiss" onClick={() => void doDismiss()} disabled={busy}
            className="border-red-200 text-red-600">✕</SwipeBtn>
          <SwipeBtn label="← Skip" onClick={doNext} disabled={busy}
            className="border-border text-muted-foreground">‹</SwipeBtn>
          <button
            onClick={() => void doSend()}
            disabled={busy || !canSend || !text.trim()}
            title={canSend ? "Approve & Send" : "Can't message this lead (manual/import — no live thread)"}
            className="relative flex h-16 w-16 flex-col items-center justify-center rounded-full bg-emerald-600 text-sm font-bold text-white shadow-lg transition disabled:opacity-40"
          >
            Send
            <span className="text-[9px] font-semibold opacity-90">&amp; next →</span>
          </button>
        </div>
      </div>
    </div>
  );
}

function FlagBtn({
  on,
  onClick,
  children,
}: {
  on: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      className={cn(
        "rounded-full border px-2.5 py-1 text-[11px] font-semibold transition",
        on
          ? "border-yellow-400 bg-yellow-100 text-yellow-800"
          : "border-border bg-background text-muted-foreground hover:bg-muted"
      )}
    >
      {children}
    </button>
  );
}

function Suggestion({
  label,
  text,
  onUse,
  action,
  violet,
}: {
  label: string;
  text: string | null;
  onUse: () => void;
  action?: React.ReactNode;
  violet?: boolean;
}) {
  return (
    <div
      className={cn(
        "rounded-lg border p-2",
        violet ? "border-violet-200 bg-violet-50/40" : "border-border"
      )}
    >
      <div className="mb-1 flex items-center justify-between">
        <span
          className={cn(
            "text-[10px] font-bold uppercase tracking-wide",
            violet ? "text-violet-700" : "text-muted-foreground"
          )}
        >
          {label}
        </span>
        {action}
      </div>
      {text ? (
        <>
          <p className="mb-1.5 whitespace-pre-wrap text-xs">{text}</p>
          <button className="text-[10px] font-semibold text-primary hover:underline" onClick={onUse}>
            ⬆ Use this
          </button>
        </>
      ) : (
        <p className="text-[11px] italic text-muted-foreground">none yet</p>
      )}
    </div>
  );
}

function SwipeBtn({
  label,
  onClick,
  disabled,
  className,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-1">
      <button
        onClick={onClick}
        disabled={disabled}
        className={cn(
          "flex h-12 w-12 items-center justify-center rounded-full border bg-card text-xl font-bold shadow-sm transition disabled:opacity-40",
          className
        )}
      >
        {children}
      </button>
      <span className="text-[10px] font-semibold text-muted-foreground">{label}</span>
    </div>
  );
}
