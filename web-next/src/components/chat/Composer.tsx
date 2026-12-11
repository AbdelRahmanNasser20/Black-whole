import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Armchair, Bell, Image, Send, Sparkles } from "lucide-react";

import type { AltOption } from "@/api/types";
import {
  useAlertsOptin,
  useAltOptions,
  useDraftAction,
  useSend,
  useSendPhotos,
  useSetAltLot,
  useSuggest,
} from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

/** Short, distinguishable label for a sendable chair lot in the picker. */
function lotLabel(o: AltOption): string {
  const loc = [o.city, o.state].filter(Boolean).join(", ");
  const units =
    o.units_left != null
      ? ` · ~${o.units_left}${o.availability === "incoming" ? " incoming" : ""}`
      : "";
  const pics = o.photo_count > 0 ? ` · 📎${o.photo_count}` : "";
  return `${o.title || o.lot_id}${loc ? ` · ${loc}` : ""}${units}${pics}`;
}

export function Composer({
  id,
  canSend,
  draftId,
  draftText,
  draftRuleId,
  draftNeedsSeller,
  cannotSendReason,
}: {
  id: string;
  canSend: boolean;
  /** Placeholder shown when `canSend` is false (default: manual lead). */
  cannotSendReason?: string;
  /** Pending AI draft for this thread (if any) — pre-loaded for edit & send. */
  draftId?: string;
  draftText?: string;
  draftRuleId?: string | null;
  draftNeedsSeller?: boolean;
}) {
  const [text, setText] = useState("");
  const [hint, setHint] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [superseded, setSuperseded] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [lotId, setLotId] = useState("");
  const qc = useQueryClient();
  const send = useSend();
  const suggest = useSuggest();
  const altOptions = useAltOptions();
  const setAltLot = useSetAltLot();
  const sendPhotos = useSendPhotos();
  const alertsOptin = useAlertsOptin();
  const { approve } = useDraftAction();

  // Pre-fill the box with this thread's AI draft once it arrives. The Composer
  // is keyed by thread id (remounts per thread), so this fires fresh per chat
  // and never clobbers what the operator types afterwards.
  const prefilled = useRef(false);
  const [fromDraft, setFromDraft] = useState(false);
  useEffect(() => {
    if (!prefilled.current && draftText) {
      setText(draftText);
      setFromDraft(true);
      prefilled.current = true;
    }
  }, [draftText]);

  const onSuggest = async () => {
    setErr(null);
    const res = await suggest.mutateAsync({ id, intent_hint: hint });
    if (res.error) setErr(res.error);
    else setText(res.draft);
  };

  // Recommend the picked lot: re-draft the reply for it and drop the text into
  // the message box so the operator can edit/send it right here in the chat.
  const onRecommend = async () => {
    setErr(null);
    setNote(null);
    try {
      const draft = await setAltLot.mutateAsync({ id, alt_lot_id: lotId });
      setText(draft.draft || "");
      setNote(
        draft.draft
          ? "Draft ready — edit and send, or use “Send photos” to attach this lot’s pictures."
          : "Lot recommended, but no draft text came back — write your own note.",
      );
    } catch (e) {
      setErr((e as Error).message || "Could not draft a recommendation");
    }
  };

  const onSend = async (force = false) => {
    setErr(null);
    setSuperseded(false);
    setNote(null);
    // If this thread has a queued AI draft, send via the draft approve path so
    // the (possibly edited) text goes out AND the draft leaves the pending
    // queue (clearing the ✍️ marker on the customers table). Otherwise it's a
    // plain ad-hoc message.
    if (draftId) {
      const res = await approve.mutateAsync({ id: draftId, text, force });
      if (res.ok) {
        setText("");
        setFromDraft(false);
        setNote(
          res.detail === "queued"
            ? "Approved — the poller will send it shortly."
            : "Sent.",
        );
        qc.invalidateQueries({ queryKey: ["messages", id] });
        qc.invalidateQueries({ queryKey: ["contact", id] });
        qc.invalidateQueries({ queryKey: ["contacts"] });
      } else {
        setErr(res.error || "Send failed");
        // Already answered by the operator since this was drafted
        // (BWCRM-68 lever #1) — offer the override instead of a dead end.
        setSuperseded(res.detail === "superseded");
      }
      return;
    }
    const res = await send.mutateAsync({ id, text });
    if (res.ok) setText("");
    else setErr(res.error || "Send failed");
  };

  const onSendPhotos = async () => {
    setErr(null);
    setNote(null);
    const res = await sendPhotos.mutateAsync({ id, lot_id: lotId, text });
    if (res.ok) {
      setText("");
      setNote(res.detail === "queued" ? "Photos queued — the poller will send them shortly." : "Photos sent.");
    } else {
      setErr(res.error || "Photo send failed");
    }
  };

  // "Add to alerts" (BWCRM-26): subscribe the buyer (email/phone from the
  // contact) + queue the opt-in confirmation as a pending draft. Idempotent —
  // re-clicking never duplicates the subscriber. Nothing is sent here.
  const onAddToAlerts = async () => {
    setErr(null);
    setNote(null);
    try {
      const res = await alertsOptin.mutateAsync({ id });
      setNote(
        res.created
          ? "Added to alerts — the opt-in confirmation is queued as a pending draft (refresh the thread to load it)."
          : "Already on the alerts list — confirmation draft re-queued for review.",
      );
      qc.invalidateQueries({ queryKey: ["contact", id] });
    } catch (e) {
      setErr((e as Error).message || "Could not add to alerts");
    }
  };

  const lots = altOptions.data?.items ?? [];
  const selLot = lots.find((l) => l.lot_id === lotId);
  const canSendPhotos = !!selLot && selLot.photo_count > 0;

  return (
    <div className="border-t bg-card p-3">
      {fromDraft && (
        <div className="mb-2 flex items-center gap-1.5 rounded bg-emerald-500/10 px-2 py-1 text-xs text-emerald-700">
          <Sparkles className="h-3.5 w-3.5 shrink-0" />
          <span>
            AI draft loaded{draftRuleId ? ` (${draftRuleId})` : ""} — edit and
            press Send to approve.
            {draftNeedsSeller && (
              <strong className="ml-1 text-amber-600">
                Needs your review before sending.
              </strong>
            )}
          </span>
        </div>
      )}
      {err && (
        <div className="mb-2 rounded bg-destructive/10 px-2 py-1 text-xs text-destructive">
          {err}
          {superseded && (
            <button
              type="button"
              className="ml-2 underline underline-offset-2 hover:no-underline"
              onClick={() => onSend(true)}
            >
              Send anyway
            </button>
          )}
        </div>
      )}
      {note && (
        <div className="mb-2 rounded bg-emerald-500/10 px-2 py-1 text-xs text-emerald-600">
          {note}
        </div>
      )}
      <div className="mb-2 flex gap-2">
        <Input
          value={hint}
          onChange={(e) => setHint(e.target.value)}
          placeholder="AI intent hint (optional), e.g. 'confirm pickup tomorrow'"
          className="h-8 flex-1 text-xs"
        />
        <Button
          variant="secondary"
          size="sm"
          onClick={onSuggest}
          disabled={suggest.isPending}
          className="gap-1"
        >
          <Sparkles className="h-3.5 w-3.5" />
          {suggest.isPending ? "Thinking…" : "Suggest"}
        </Button>
        <Button
          variant="secondary"
          size="sm"
          onClick={onAddToAlerts}
          disabled={alertsOptin.isPending}
          className="gap-1"
          title="Subscribe this buyer to black-whole.com alerts (needs their email or phone on the contact) and queue an opt-in confirmation draft — never auto-sends"
        >
          <Bell className="h-3.5 w-3.5" />
          {alertsOptin.isPending ? "Adding…" : "Add to alerts"}
        </Button>
      </div>
      {/* Pick a sendable chair lot → recommend it (drafts a reply into the box
          below) and/or send its photos. Sourced from sellable + incoming lots. */}
      <div className="mb-2 space-y-1.5">
        <select
          value={lotId}
          onChange={(e) => setLotId(e.target.value)}
          disabled={altOptions.isLoading}
          className="h-8 w-full rounded-md border bg-background px-2 text-xs"
        >
          <option value="">
            {altOptions.isLoading ? "Loading chair lots…" : "🪑 Pick a chair lot to recommend / send…"}
          </option>
          {lots.map((l) => (
            <option key={l.lot_id} value={l.lot_id}>
              {lotLabel(l)}
            </option>
          ))}
        </select>
        <div className="flex gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={onRecommend}
            disabled={!lotId || setAltLot.isPending}
            className="flex-1 gap-1"
            title="Draft a message recommending this lot, then edit it below before sending"
          >
            <Armchair className="h-3.5 w-3.5" />
            {setAltLot.isPending ? "Drafting…" : "Recommend & draft"}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={onSendPhotos}
            disabled={!canSend || !canSendPhotos || sendPhotos.isPending}
            className="flex-1 gap-1"
            title={
              selLot && !canSendPhotos
                ? "This lot has no photos on disk"
                : "Send this lot’s photos (uses the box below as the note)"
            }
          >
            <Image className="h-3.5 w-3.5" />
            {sendPhotos.isPending ? "Sending…" : "Send photos"}
          </Button>
        </div>
      </div>
      <div className="flex items-end gap-2">
        <Textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={2}
          placeholder={canSend ? "Type a message… (also used as the note when sending photos)" : cannotSendReason || "Manual lead — cannot send"}
          className="flex-1 resize-none"
        />
        <Button
          // Arrow, not a bare reference: onClick would pass the MouseEvent as
          // `force` and silently disable the superseded guard.
          onClick={() => onSend()}
          disabled={!canSend || !text.trim() || send.isPending || approve.isPending}
          className="gap-1"
        >
          <Send className="h-4 w-4" />
          {send.isPending || approve.isPending
            ? "Sending…"
            : draftId
              ? "Approve & Send"
              : "Send"}
        </Button>
      </div>
    </div>
  );
}
