import { useEffect, useState } from "react";
import { Link } from "@/lib/router-shim";
import {
  ArrowDownLeft, ArrowUpRight, Bot, ChevronDown, ChevronRight, Clock,
  Columns2, ExternalLink, FileText, MessageSquare, Search, ShieldAlert, User,
} from "lucide-react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Pager } from "@/components/data-table/Pager";
import { usePollerActivityFeed } from "@/api/hooks";
import { useChatPanel } from "@/components/chat/ChatPanel";
import { contactId } from "@/lib/format";
import { conversationUrl } from "@/lib/utils";
import type { ActivityItem } from "@/api/types";

function fmtLatency(s: number | null | undefined): string {
  if (s == null) return "—";
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.round(s / 60)}m`;
  if (s < 86400) return `${(s / 3600).toFixed(1)}h`;
  return `${(s / 86400).toFixed(1)}d`;
}

function fmtTs(ts: string | null): string {
  if (!ts) return "";
  const d = new Date(ts);
  const today = new Date().toDateString() === d.toDateString();
  return today
    ? d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
    : d.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

const TYPE_META: Record<ActivityItem["type"], { icon: typeof User; label: string; tone: string }> = {
  received: { icon: ArrowDownLeft, label: "Message in", tone: "text-blue-600" },
  drafted: { icon: FileText, label: "Draft staged", tone: "text-amber-600" },
  sent: { icon: ArrowUpRight, label: "Reply sent", tone: "text-emerald-600" },
};

const TYPE_FILTERS: { value: string; label: string }[] = [
  { value: "", label: "All" },
  { value: "received", label: "Messages in" },
  { value: "drafted", label: "Drafts" },
  { value: "sent", label: "Sent" },
];

function Row({ item }: { item: ActivityItem }) {
  const [open, setOpen] = useState(false);
  const { open: openChat, openCompare } = useChatPanel();
  const meta = TYPE_META[item.type];
  const Icon = meta.icon;
  // Every row expands: sends/drafts reveal reasoning + links, received
  // messages reveal the full text + links to the contact.
  const liveUrl = conversationUrl(item.thread_url);

  return (
    <div className="rounded-md border border-border/60">
      <div
        role="button"
        tabIndex={0}
        className="flex w-full cursor-pointer items-start gap-3 px-3 py-2 text-left hover:bg-muted/40"
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            setOpen((v) => !v);
          }
        }}
      >
        <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${meta.tone}`} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className={`font-medium ${meta.tone}`}>{meta.label}</span>
            {item.buyer_name && (
              <span className="inline-flex items-center gap-1 font-medium">
                <User className="h-3 w-3" />
                <button
                  type="button"
                  className="hover:underline"
                  onClick={(e) => {
                    e.stopPropagation();
                    openChat(contactId(item.thread_url));
                  }}
                >
                  {item.buyer_name}
                </button>
                <button
                  type="button"
                  title="Compare side-by-side"
                  className="text-muted-foreground hover:text-foreground"
                  onClick={(e) => {
                    e.stopPropagation();
                    openCompare(contactId(item.thread_url));
                  }}
                >
                  <Columns2 className="h-3 w-3" />
                </button>
              </span>
            )}
            {item.listing_title && (
              <span className="truncate text-muted-foreground">{item.listing_title}</span>
            )}
            {item.type === "sent" && item.method && (
              <Badge variant={item.method === "auto_send" ? "default" : "secondary"} className="text-[10px]">
                {item.method === "auto_send" ? "auto-sent" : "operator approved"}
              </Badge>
            )}
            {item.type === "sent" && item.latency_s != null && (
              <span className="inline-flex items-center gap-1 text-muted-foreground">
                <Clock className="h-3 w-3" /> replied in {fmtLatency(item.latency_s)}
              </span>
            )}
            {item.type === "drafted" && item.status && (
              <Badge variant="outline" className="text-[10px]">{item.status}</Badge>
            )}
            <span className="ml-auto shrink-0 text-muted-foreground">{fmtTs(item.ts)}</span>
            {open
              ? <ChevronDown className="h-3 w-3 shrink-0 text-muted-foreground" />
              : <ChevronRight className="h-3 w-3 shrink-0 text-muted-foreground" />}
          </div>
          {item.body && (
            <p className={`mt-1 text-xs text-foreground/90 ${open ? "whitespace-pre-wrap" : "line-clamp-2"}`}>
              {item.body}
            </p>
          )}
        </div>
      </div>

      {open && (
        <div className="space-y-2 border-t border-border/60 bg-muted/20 px-3 py-2 text-xs">
          {item.decision?.explanation && (
            <div className="flex items-start gap-2">
              <Bot className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
              <div>
                <span className="font-medium">Why: </span>
                {item.decision.explanation}
                {item.decision.source === "canned_rule" && item.decision.rule_id && (
                  <Badge variant="outline" className="ml-2 text-[10px]">{item.decision.rule_id}</Badge>
                )}
              </div>
            </div>
          )}
          {item.decision && item.decision.auto_send === false && (item.decision.blocked_by?.length ?? 0) > 0 && (
            <div className="flex items-start gap-2 text-amber-700 dark:text-amber-500">
              <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <div>
                <span className="font-medium">Not auto-sent because: </span>
                {item.decision.blocked_by!.join(", ")}
              </div>
            </div>
          )}
          {item.llm_reasoning && (
            <details className="rounded bg-background/60 p-2">
              <summary className="cursor-pointer font-medium text-muted-foreground">
                Model thinking
              </summary>
              <pre className="mt-1 whitespace-pre-wrap font-sans text-[11px] leading-relaxed text-muted-foreground">
                {item.llm_reasoning}
              </pre>
            </details>
          )}
          {!item.decision?.explanation && item.trigger && (
            <div className="text-muted-foreground">Trigger: {item.trigger}</div>
          )}
          {item.received_at && item.type === "sent" && (
            <div className="text-muted-foreground">
              Buyer wrote {fmtTs(item.received_at)} → reply out {fmtTs(item.ts)}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3 pt-1">
            <Link
              to={`/respond?sel=${contactId(item.thread_url)}`}
              className="inline-flex items-center gap-1 font-medium text-primary hover:underline"
            >
              <MessageSquare className="h-3 w-3" /> Open in CRM
            </Link>
            {liveUrl && (
              <a
                href={liveUrl}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-muted-foreground hover:underline"
              >
                <ExternalLink className="h-3 w-3" /> Live conversation
              </a>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

const PAGE_SIZE = 50;

export function ActivityTimeline() {
  const [days, setDays] = useState(7);
  const [type, setType] = useState("");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);

  // Debounce the text filter so we don't refetch per keystroke.
  useEffect(() => {
    const t = setTimeout(() => setQ(search.trim()), 350);
    return () => clearTimeout(t);
  }, [search]);

  // Any filter change resets to the first page.
  useEffect(() => {
    setPage(0);
  }, [days, type, q]);

  const feed = usePollerActivityFeed(days, type ? [type] : [], q, page, PAGE_SIZE);
  const items = feed.data?.items ?? [];
  const s = feed.data?.summary;
  const canNext = !!feed.data?.has_more;

  return (
    <div className="space-y-3">
      {s && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
          {[
            { label: "Messages in", value: s.received },
            { label: "Auto-sent", value: s.auto_sent },
            { label: "Approved & sent", value: s.approved_sent },
            { label: "Median reply time", value: fmtLatency(s.median_latency_s) },
            { label: "Avg reply time", value: fmtLatency(s.avg_latency_s) },
          ].map((t) => (
            <Card key={t.label} className="p-3">
              <div className="text-lg font-semibold leading-none">{t.value}</div>
              <div className="mt-1 text-[11px] text-muted-foreground">{t.label} · {s.days}d</div>
            </Card>
          ))}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">Window:</span>
        {[1, 7, 30].map((d) => (
          <Button key={d} size="sm" variant={days === d ? "default" : "outline"}
            className="h-8 px-2.5 text-xs" onClick={() => setDays(d)}>
            {d}d
          </Button>
        ))}
        <span className="ml-2 text-xs text-muted-foreground">Show:</span>
        {TYPE_FILTERS.map((f) => (
          <Button key={f.value} size="sm" variant={type === f.value ? "default" : "outline"}
            className="h-8 px-2.5 text-xs" onClick={() => setType(f.value)}>
            {f.label}
          </Button>
        ))}
        <div className="relative ml-auto w-full sm:w-56">
          <Search className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by buyer, listing, or text…"
            className="h-8 pl-7 text-xs"
          />
        </div>
      </div>

      <div className="space-y-1.5">
        {items.map((item, i) => (
          <Row key={`${item.type}-${item.thread_url}-${item.ts}-${i}`} item={item} />
        ))}
        {!feed.isLoading && !items.length && (
          <div className="py-8 text-center text-sm text-muted-foreground">
            No activity matches this filter.
          </div>
        )}
      </div>

      {(page > 0 || canNext) && (
        <Pager
          page={page}
          canPrev={page > 0}
          canNext={canNext}
          onPrev={() => setPage((p) => Math.max(0, p - 1))}
          onNext={() => setPage((p) => p + 1)}
          busy={feed.isFetching}
          label={`Page ${page + 1}${canNext ? "" : " · end"}`}
        />
      )}
    </div>
  );
}
