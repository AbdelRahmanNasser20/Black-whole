import { useEffect, useState } from "react";
import { toast } from "sonner";

import type { DraftItem } from "@/api/types";
import {
  useDraftAction,
  useRedraft,
  useRedraftOpus,
  useRefreshThread,
} from "@/api/hooks";
import { cn } from "@/lib/utils";
import { AuditBadge } from "@/components/common/AuditBadge";
import { TierBadge } from "@/components/crm/Badges";
import { ContactContextStrip } from "@/components/leads/ContactContextStrip";
import { ListingImage } from "@/components/crm/ListingImage";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ChatView } from "@/components/chat/ChatView";
import { AltChair } from "./AltChair";
import { PromptEditor } from "./PromptEditor";

export function SequenceCard({ draft, highlight = false }: { draft: DraftItem; highlight?: boolean }) {
  const [text, setText] = useState(draft.draft);
  const [err, setErr] = useState<string | null>(null);
  const [superseded, setSuperseded] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [chatOpen, setChatOpen] = useState(false);
  const [promptOpen, setPromptOpen] = useState(false);
  const { approve, dismiss, edit } = useDraftAction();
  const redraft = useRedraft();
  const redraftOpus = useRedraftOpus();
  const refresh = useRefreshThread();

  useEffect(() => setText(draft.draft), [draft.thread_url, draft.draft]);

  const dropped = Array.isArray(draft.redact_dropped)
    ? (draft.redact_dropped as string[])
    : [];
  // `needs_seller` is a heads-up (amber badge + redactor warning), NOT a hard
  // block: once the operator has reviewed/written a reply, they can send it.
  // The only real gate is a live Messenger thread (manual/synthetic imports
  // can't be messaged from here). The non-empty-text check below still applies.
  const canSend = draft.thread_url.startsWith("http");

  const onApprove = async (force = false) => {
    setErr(null);
    setSuperseded(false);
    const res = await approve.mutateAsync({ id: draft.id, text, force });
    if (!res.ok) {
      setErr(res.error || "Send failed");
      // The operator has already replied here himself since this was drafted
      // (BWCRM-68 lever #1). Offer the override rather than a dead end.
      setSuperseded(res.detail === "superseded");
    } else if (res.detail === "queued")
      setNote("Queued — the running poller will send it on its next pass.");
  };

  return (
    <div
      className={cn(
        "rounded-2xl border bg-card p-4 shadow-sm",
        draft.needs_seller && "border-amber-400 dark:border-amber-500",
        // Rows from the most recent prep scrape get a green wash + accent.
        highlight && "border-emerald-300 bg-emerald-50/60 ring-1 ring-emerald-200 dark:bg-emerald-950/30"
      )}
    >
      {highlight && (
        <div className="mb-2 inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-emerald-700">
          🆕 just scraped
        </div>
      )}
      <div className="flex items-start gap-3">
        <ListingImage src={draft.listing_photo} className="h-12 w-12" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold">{draft.buyer_name || "(no name)"}</span>
            <TierBadge tier={draft.tier} />
            {draft.awaiting_reply && (
              <Badge
                variant="soft"
                className="bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
              >
                awaiting reply
              </Badge>
            )}
            {draft.needs_seller && (
              <Badge
                variant="soft"
                className="bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
              >
                needs seller
              </Badge>
            )}
            {/* BWCRM-42 self-audit verdict for the production (gpt-oss) draft. */}
            <AuditBadge audit={draft.decision?.audit} />
          </div>
          {draft.listing_title && (
            <div className="text-xs text-muted-foreground">{draft.listing_title}</div>
          )}
        </div>
        {draft.ladder_step && (
          <Badge variant="soft" className="bg-indigo-100 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300">
            ⟦ {draft.ladder_step} ⟧
          </Badge>
        )}
      </div>

      {/* Slim per-card context bar: tags + stage + notes, collapsed by
          default so the draft/compare area keeps its space. */}
      <ContactContextStrip
        id={draft.id}
        className="mt-2 overflow-hidden rounded-md border"
      />

      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {draft.thread_url.startsWith("http") && (
          <Button variant="outline" size="sm" asChild>
            <a href={draft.thread_url} target="_blank" rel="noreferrer">
              ↗ Facebook
            </a>
          </Button>
        )}
        <Button
          variant="outline"
          size="sm"
          onClick={() => refresh.mutate(draft.id)}
          disabled={refresh.isPending}
        >
          {refresh.isPending ? "🔄…" : "🔄 Reload"}
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => redraft.mutate({ id: draft.id })}
          disabled={redraft.isPending}
        >
          {redraft.isPending ? "✨…" : "✨ Re-draft"}
        </Button>
        <Button variant="outline" size="sm" onClick={() => setPromptOpen(true)}>
          🧪 Edit prompt
        </Button>
        <Button
          variant="secondary"
          size="sm"
          className="ml-auto"
          onClick={() => setChatOpen(true)}
        >
          💬 Open chat
        </Button>
      </div>

      {refresh.data && !refresh.data.ok && (
        <div className="mt-2 rounded bg-destructive/10 px-2 py-1 text-xs text-destructive">
          {refresh.data.error}
        </div>
      )}
      {refresh.data?.queued && (
        <div className="mt-2 rounded bg-muted px-2 py-1 text-xs text-muted-foreground">
          {refresh.data.detail || "Queued — the poller will reload this thread shortly."}
        </div>
      )}
      {dropped.length > 0 && (
        <div className="mt-2 rounded bg-amber-100 px-2 py-1 text-xs text-amber-800 dark:bg-amber-950 dark:text-amber-300">
          Redactor stripped: {dropped.join(", ")}.
        </div>
      )}

      {/* Two-model compare: editable gpt-oss draft (sends) next to Opus. */}
      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <div>
          <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
            🤖 gpt-oss · auto
            <span className="font-normal normal-case"> · editable, this is what sends</span>
          </div>
          <Textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={4}
            disabled={draft.needs_seller && !draft.draft}
            placeholder={
              draft.needs_seller ? "No draft — the bot left this for the seller." : ""
            }
          />
          {draft.llm_reasoning && (
            <details className="mt-1 text-xs">
              <summary className="cursor-pointer text-muted-foreground">
                why the bot wrote this
              </summary>
              <pre className="mt-1 whitespace-pre-wrap rounded bg-muted/50 p-2 font-mono">
                {draft.llm_reasoning}
              </pre>
            </details>
          )}
        </div>

        <div>
          <div className="mb-1 flex items-center justify-between text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
            <span className="inline-flex items-center gap-1.5">
              🧠 Opus · Claude Code
              <AuditBadge audit={draft.opus_audit} className="normal-case tracking-normal" />
            </span>
            <Button
              variant="outline"
              size="sm"
              className="h-6 px-1.5 text-[10px]"
              onClick={() => redraftOpus.mutate(draft.id)}
              disabled={redraftOpus.isPending}
            >
              {redraftOpus.isPending
                ? "🧠 generating…"
                : draft.opus_draft
                ? "↻ regenerate"
                : "✨ generate"}
            </Button>
          </div>
          {draft.opus_draft ? (
            <div className="flex h-[calc(100%-1.25rem)] flex-col rounded-md border border-violet-200 bg-violet-50/40 p-2 dark:border-violet-900 dark:bg-violet-950/20">
              <p className="flex-1 whitespace-pre-wrap text-sm">{draft.opus_draft}</p>
              {draft.opus_reasoning && (
                <details className="mt-1 text-xs">
                  <summary className="cursor-pointer text-muted-foreground">
                    why Opus wrote this
                  </summary>
                  <pre className="mt-1 whitespace-pre-wrap rounded bg-muted/50 p-2 font-mono">
                    {draft.opus_reasoning}
                  </pre>
                </details>
              )}
              <Button
                variant="outline"
                size="sm"
                className="mt-2 h-6 self-start px-2 text-[11px]"
                onClick={() => setText(draft.opus_draft || "")}
              >
                ⬆ Use this
              </Button>
            </div>
          ) : (
            <div className="flex h-full min-h-[5.5rem] items-center justify-center rounded-md border border-dashed border-violet-200 bg-violet-50/30 p-2 text-center text-xs text-muted-foreground dark:border-violet-900 dark:bg-violet-950/10">
              {redraftOpus.isPending
                ? "Asking Claude Code (Opus)…"
                : "No Opus draft yet — click ✨ generate to compare."}
            </div>
          )}
        </div>
      </div>

      <AltChair draft={draft} />

      {err && (
        <div className="mt-2 rounded bg-destructive/10 px-2 py-1 text-xs text-destructive">
          {err}
          {superseded && (
            <button
              type="button"
              className="ml-2 underline underline-offset-2 hover:no-underline"
              onClick={() => onApprove(true)}
            >
              Send anyway
            </button>
          )}
        </div>
      )}
      {note && (
        <div className="mt-2 rounded bg-muted px-2 py-1 text-xs text-muted-foreground">
          {note}
        </div>
      )}

      <div className="mt-3 flex gap-2">
        <Button
          // Arrow, not a bare reference: onClick would pass the MouseEvent as
          // `force` and silently disable the superseded guard.
          onClick={() => onApprove()}
          disabled={!canSend || !text.trim() || approve.isPending}
          title={canSend ? "Send via Messenger" : "Can't message this lead (manual/import — no live thread)"}
        >
          {approve.isPending ? "Sending…" : "✅ Approve & Send"}
        </Button>
        <Button
          variant="secondary"
          onClick={() =>
            edit.mutate(
              { id: draft.id, text },
              { onSuccess: () => toast.success("Draft saved") }
            )
          }
          disabled={edit.isPending}
        >
          ✏ Edit
        </Button>
        <Button
          variant="secondary"
          onClick={() => dismiss.mutate(draft.id)}
          disabled={dismiss.isPending}
        >
          ✖ Dismiss
        </Button>
      </div>

      {chatOpen && (
        <ChatView id={draft.id} onClose={() => setChatOpen(false)} />
      )}
      <PromptEditor open={promptOpen} onClose={() => setPromptOpen(false)} threadId={draft.id} />
    </div>
  );
}
