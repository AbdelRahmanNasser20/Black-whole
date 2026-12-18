import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Beaker,
  LayoutList,
  Layers,
  Loader2,
  Maximize2,
  Minimize2,
  Zap,
} from "lucide-react";

import { useDrafts, usePrep, usePrepStatus } from "@/api/hooks";
import type { DraftedRange } from "@/api/hooks";
import type { DraftItem } from "@/api/types";
import { SequenceCard } from "@/components/drafts/SequenceCard";
import { SequenceDeck } from "@/components/drafts/SequenceDeck";
import { cn } from "@/lib/utils";
import { PromptEditor } from "@/components/drafts/PromptEditor";
import { PageHeader } from "@/components/common/PageHeader";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { LeadsToolbar } from "@/components/leads/LeadsToolbar";
import { useFocusMode } from "@/components/layout/FocusMode";
import { useLeadFilters } from "@/lib/useLeadFilters";

// Focus mode is sticky per operator — the deck is a repeat workflow, so having
// to re-hide the bars every visit would be the annoying part.
const FOCUS_KEY = "sequencing:focus";

// Local (operator-tz) YYYY-MM-DD `days` ago — matches how drafted_at is stored
// (naive local ISO), so date math lines up with the "just scraped" badge.
function localDate(daysAgo: number): string {
  const d = new Date();
  d.setDate(d.getDate() - daysAgo);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate()
  ).padStart(2, "0")}`;
}

type ScrapePreset = "any" | "last_run" | "today" | "7d" | "custom";

// Compact "staged when…" filter for the draft queue (drafts.drafted_at).
// Presets cover the common asks; "Custom range" reveals two date inputs.
function ScrapeDateFilter({
  preset,
  onPreset,
  customFrom,
  customTo,
  onCustom,
  lastRunStart,
  disabled,
}: {
  preset: ScrapePreset;
  onPreset: (p: ScrapePreset) => void;
  customFrom: string;
  customTo: string;
  onCustom: (next: { from?: string; to?: string }) => void;
  lastRunStart: string | null;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="text-xs font-semibold text-muted-foreground">Staged</span>
      <Select value={preset} onValueChange={(v) => onPreset(v as ScrapePreset)}>
        <SelectTrigger className="h-9 w-[150px]">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="any">🕓 Any scrape time</SelectItem>
          <SelectItem value="last_run" disabled={!lastRunStart}>
            Last prep run
          </SelectItem>
          <SelectItem value="today">Today</SelectItem>
          <SelectItem value="7d">Last 7 days</SelectItem>
          <SelectItem value="custom">Custom range…</SelectItem>
        </SelectContent>
      </Select>
      {preset === "custom" && (
        <>
          <Input
            type="date"
            value={customFrom}
            max={customTo || undefined}
            onChange={(e) => onCustom({ from: e.target.value })}
            disabled={disabled}
            aria-label="Staged from date"
            className="h-9 w-[140px]"
          />
          <span className="text-xs text-muted-foreground">→</span>
          <Input
            type="date"
            value={customTo}
            min={customFrom || undefined}
            onChange={(e) => onCustom({ to: e.target.value })}
            disabled={disabled}
            aria-label="Staged to date"
            className="h-9 w-[140px]"
          />
        </>
      )}
    </div>
  );
}

// Cards mounted per lane before the scroll sentinel asks for more — each
// SequenceCard is heavy (textareas, images, Opus panel), so mounting the whole
// queue at once froze the page.
const LANE_PAGE = 6;

// A draft belongs to the most recent prep batch when it was (re)staged at or
// after that run's start. `drafted_at` and `started_at` are both naive local
// ISO strings (same format), so a lexicographic compare is chronological.
function justScraped(d: DraftItem, lastRunStart: string | null): boolean {
  return !!lastRunStart && !!d.drafted_at && d.drafted_at >= lastRunStart;
}

function Lane({
  title,
  dot,
  items,
  lastRunStart,
}: {
  title: string;
  dot: string;
  items: DraftItem[];
  lastRunStart: string | null;
}) {
  const freshCount = items.filter((d) => justScraped(d, lastRunStart)).length;
  const [visible, setVisible] = useState(LANE_PAGE);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const hasMore = visible < items.length;

  // Mount the next page of cards when the sentinel scrolls into view.
  // `visible` is a dep so each bump re-observes: the observer fires its initial
  // callback on observe(), chain-loading until the sentinel leaves the margin.
  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || !hasMore) return;
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting))
          setVisible((v) => v + LANE_PAGE);
      },
      { rootMargin: "300px" }
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, [hasMore, visible, items.length]);

  return (
    <div>
      <div className="mb-3 flex items-center gap-2 px-0.5 text-sm font-bold">
        <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: dot }} />
        {title}{" "}
        <span className="font-semibold text-muted-foreground">({items.length})</span>
        {freshCount > 0 && (
          <Badge variant="secondary" className="bg-emerald-100 text-[10px] text-emerald-700">
            🆕 {freshCount} just scraped
          </Badge>
        )}
      </div>
      {items.length === 0 && (
        <div className="rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">
          Nothing here yet.
        </div>
      )}
      <div className="space-y-4">
        {items.slice(0, visible).map((d) => (
          <SequenceCard key={d.id} draft={d} highlight={justScraped(d, lastRunStart)} />
        ))}
        {hasMore && (
          <div
            ref={sentinelRef}
            className="flex items-center justify-center gap-2 rounded-xl border border-dashed p-4 text-sm text-muted-foreground"
          >
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading more chats… ({Math.min(visible, items.length)} of {items.length})
          </div>
        )}
      </div>
    </div>
  );
}

// Placeholder card shown while the draft queue is fetching.
function CardSkeleton() {
  return (
    <div className="rounded-2xl border bg-card p-4 shadow-sm">
      <div className="flex items-start gap-3">
        <Skeleton className="h-12 w-12 rounded-md" />
        <div className="flex-1 space-y-2">
          <Skeleton className="h-4 w-40" />
          <Skeleton className="h-3 w-56" />
        </div>
      </div>
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
      <div className="mt-3 flex gap-2">
        <Skeleton className="h-9 w-36" />
        <Skeleton className="h-9 w-20" />
      </div>
    </div>
  );
}

function LaneSkeleton() {
  return (
    <div>
      <div className="mb-3 flex items-center gap-2 px-0.5">
        <Skeleton className="h-2.5 w-2.5 rounded-full" />
        <Skeleton className="h-4 w-32" />
      </div>
      <div className="space-y-4">
        <CardSkeleton />
        <CardSkeleton />
      </div>
    </div>
  );
}

export function SequencingPage() {
  // Same filter set as the Customers page (shared state) — slice the staged
  // replies by tier/state/score/etc. exactly like a lead list.
  const { filters, patch, onReset } = useLeadFilters();
  const prep = usePrep();
  const { data: prepStatus } = usePrepStatus();

  // Start of the most recent prep run — drives the "just scraped" highlight and
  // the "Last prep run" scrape-date preset.
  const lastRunStart = prepStatus?.started_at ?? null;

  // Scrape-date scope (drafts.drafted_at). Drafts-only, so it lives outside the
  // shared lead filters.
  const [scrapePreset, setScrapePreset] = useState<ScrapePreset>("any");
  const [customFrom, setCustomFrom] = useState("");
  const [customTo, setCustomTo] = useState("");
  const drafted = useMemo<DraftedRange>(() => {
    switch (scrapePreset) {
      case "last_run":
        return lastRunStart ? { drafted_from: lastRunStart } : {};
      case "today":
        return { drafted_from: localDate(0) };
      case "7d":
        return { drafted_from: localDate(7) };
      case "custom":
        return {
          drafted_from: customFrom || undefined,
          drafted_to: customTo || undefined,
        };
      default:
        return {};
    }
  }, [scrapePreset, lastRunStart, customFrom, customTo]);

  const { data, isLoading, isFetching } = useDrafts("pending", filters, drafted);
  const [promptOpen, setPromptOpen] = useState(false);
  const [limit, setLimit] = useState(30);
  const [withOpus, setWithOpus] = useState(true);
  const [view, setView] = useState<"list" | "deck">(
    () => (localStorage.getItem("sequencing:view") as "list" | "deck") || "list"
  );
  const setViewMode = (v: "list" | "deck") => {
    setView(v);
    localStorage.setItem("sequencing:view", v);
  };

  // Focus mode — drop the page header, the prep bar and the filter toolbar
  // (and, via the shell, the sidebar + top bar) so a deck card gets the whole
  // viewport instead of ~200px less. The slim strip below always survives, so
  // there's a one-click way back even with everything else hidden.
  const { setChromeHidden } = useFocusMode();
  const [focus, setFocus] = useState(
    () => localStorage.getItem(FOCUS_KEY) === "1"
  );
  const toggleFocus = useCallback(() => {
    setFocus((f) => {
      const next = !f;
      localStorage.setItem(FOCUS_KEY, next ? "1" : "0");
      return next;
    });
  }, []);

  // Always restore the app chrome on unmount — leaving this page must never
  // strand the operator on another route with no nav.
  useEffect(() => {
    setChromeHidden(focus);
    return () => setChromeHidden(false);
  }, [focus, setChromeHidden]);

  // `f` toggles focus. Skipped inside text fields and inside radix
  // popovers/dialogs, which use letter keys for type-ahead.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "f" && e.key !== "F") return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (
        t?.closest?.(
          'input, textarea, select, [contenteditable="true"], [role="dialog"], [role="listbox"], [role="menu"]'
        )
      )
        return;
      e.preventDefault();
      toggleFocus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleFocus]);

  const items = useMemo(() => data?.items ?? [], [data]);
  const unanswered = items.filter((d) => d.awaiting_reply);
  const active = items.filter((d) => !d.awaiting_reply);

  const clampLimit = (n: number) => Math.max(1, Math.min(100, Math.round(n) || 1));
  const running = prepStatus?.running || prep.isPending;
  const lastError = prep.data && !prep.data.ok ? prep.data.error : null;

  return (
    <div className="flex h-full flex-col">
      {!focus && (
        <PageHeader
          title="📨 Ready to Send"
          description="Staged replies for active deals. Open a card's chat to read the live thread."
        />
      )}

      {/* Prep bar — sits above the filter so scraping controls are the first
          thing you see. Hidden (not unmounted) in focus mode so a scrape in
          flight keeps rendering its progress the moment you unhide. */}
      <div className={cn("border-b bg-card px-6 py-3", focus && "hidden")}>
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-1.5">
            <span className="text-xs font-semibold text-muted-foreground">Last</span>
            <Input
              type="number"
              min={1}
              max={100}
              value={limit}
              onChange={(e) => setLimit(clampLimit(Number(e.target.value)))}
              disabled={running}
              aria-label="Number of recent chats to scrape"
              className="h-9 w-16 text-center"
            />
            <Button
              onClick={() => prep.mutate({ mode: "recent", limit: clampLimit(limit), with_opus: withOpus })}
              disabled={running}
              className="gap-2"
            >
              <Zap className="h-4 w-4" />
              Prep deals
            </Button>
          </div>
          <Button
            variant="outline"
            onClick={() => prep.mutate({ mode: "unanswered", limit: clampLimit(limit), with_opus: withOpus })}
            disabled={running}
            className="gap-2"
          >
            🟠 Catch up last {clampLimit(limit)} unanswered
          </Button>
          <label className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm font-medium">
            <Checkbox
              checked={withOpus}
              onCheckedChange={(v) => setWithOpus(!!v)}
              disabled={running}
            />
            🧠 draft w/ Opus
          </label>
          <Button variant="outline" onClick={() => setPromptOpen(true)} className="gap-2">
            <Beaker className="h-4 w-4" />
            Edit prompt
            <Badge variant="secondary" className="ml-1 text-[10px]">
              TESTING
            </Badge>
          </Button>
          <ScrapeDateFilter
            preset={scrapePreset}
            onPreset={setScrapePreset}
            customFrom={customFrom}
            customTo={customTo}
            onCustom={({ from, to }) => {
              if (from !== undefined) setCustomFrom(from);
              if (to !== undefined) setCustomTo(to);
            }}
            lastRunStart={lastRunStart}
            disabled={running}
          />
          {running && (
            <div className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">
              <span>
                ⏳ scraping {prepStatus?.processed ?? 0}
                {prepStatus?.total ? ` / ${prepStatus.total}` : ""}
                {prepStatus?.queued ? ` · ${prepStatus.queued} staged` : ""}
              </span>
              <span className="h-1.5 w-40 overflow-hidden rounded-full bg-muted">
                <span
                  className="block h-full bg-primary transition-all"
                  style={{
                    width: prepStatus?.total
                      ? `${Math.min(100, (100 * (prepStatus.processed ?? 0)) / prepStatus.total)}%`
                      : "40%",
                  }}
                />
              </span>
            </div>
          )}
        </div>
        <div className="mt-2 text-xs text-muted-foreground">
          ⓘ Live scrape drives your logged-in Chromium — runs on your machine, and
          not while the poller holds the browser.
        </div>
        {lastError && (
          <div className="mt-2 rounded bg-destructive/10 px-2 py-1 text-xs text-destructive">
            {lastError}
          </div>
        )}
      </div>

      {!focus && (
        <LeadsToolbar
          filters={filters}
          onChange={patch}
          onReset={onReset}
          total={items.length}
          isFetching={isFetching}
          unit="draft"
        />
      )}

      {/* Control strip — the one bar focus mode keeps, so the view toggle and
          the way out of focus never scroll away or disappear. */}
      <div className="flex shrink-0 items-center gap-2 border-b bg-background px-4 py-1.5">
        {focus && (
          <span className="mr-auto truncate text-xs font-semibold text-muted-foreground">
            📨 {items.length.toLocaleString()} staged
            {isFetching ? " · loading…" : ""}
          </span>
        )}
        <div className={cn("inline-flex rounded-full bg-muted p-1", !focus && "ml-auto")}>
          <button
            onClick={() => setViewMode("list")}
            className={cn(
              "flex items-center gap-1.5 rounded-full px-3 py-1 text-sm font-semibold transition",
              view === "list" ? "bg-card text-foreground shadow-sm" : "text-muted-foreground"
            )}
          >
            <LayoutList className="h-4 w-4" /> List
          </button>
          <button
            onClick={() => setViewMode("deck")}
            className={cn(
              "flex items-center gap-1.5 rounded-full px-3 py-1 text-sm font-semibold transition",
              view === "deck" ? "bg-card text-foreground shadow-sm" : "text-muted-foreground"
            )}
          >
            <Layers className="h-4 w-4" /> Deck ⚡
          </button>
        </div>
        <Button
          variant={focus ? "default" : "outline"}
          size="sm"
          onClick={toggleFocus}
          className="h-8 shrink-0 gap-1.5"
          aria-pressed={focus}
          title={
            focus
              ? "Bring back the header, prep bar and filters (F)"
              : "Hide every bar and give the card the whole screen (F)"
          }
        >
          {focus ? (
            <>
              <Minimize2 className="h-3.5 w-3.5" /> Show bars
            </>
          ) : (
            <>
              <Maximize2 className="h-3.5 w-3.5" /> Focus
            </>
          )}
        </Button>
      </div>

      <div className={cn("min-h-0 flex-1 overflow-auto", focus ? "px-3 py-3" : "p-6")}>
        {isLoading && (
          <div>
            <div className="mb-4 flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading chats…
            </div>
            {view === "deck" ? (
              <div className="mx-auto max-w-xl">
                <CardSkeleton />
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                <LaneSkeleton />
                <LaneSkeleton />
              </div>
            )}
          </div>
        )}
        {!isLoading && view === "list" && items.length === 0 && (
          <div className="rounded-xl border border-dashed p-10 text-center text-muted-foreground">
            No pending drafts. Run a prep pass above, or let the poller stage replies.
          </div>
        )}

        {view === "deck" && !isLoading && (
          <SequenceDeck items={items} compact={focus} />
        )}

        {view === "list" && items.length > 0 && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Lane title="🟠 Unanswered" dot="#d97706" items={unanswered} lastRunStart={lastRunStart} />
            <Lane title="🤝 Active deals" dot="#16a34a" items={active} lastRunStart={lastRunStart} />
          </div>
        )}
      </div>

      <PromptEditor open={promptOpen} onClose={() => setPromptOpen(false)} />
    </div>
  );
}
