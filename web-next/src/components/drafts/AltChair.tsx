import { toast } from "sonner";

import type { DraftItem } from "@/api/types";
import {
  useAltOptions,
  useDrafts,
  useRedraft,
  useSendPhotos,
  useSetAltLot,
} from "@/api/hooks";
import { cn } from "@/lib/utils";
import { ListingImage } from "@/components/crm/ListingImage";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

/** Manual override dropdown: pick the lot to recommend (re-drafts the reply). */
export function AltLotSelector({ draft }: { draft: DraftItem }) {
  const { data } = useAltOptions();
  const setAltLot = useSetAltLot();
  const options = data?.items ?? [];
  const owned = options.filter((o) => o.availability !== "incoming");
  const incoming = options.filter((o) => o.availability === "incoming");

  const optLabel = (o: (typeof options)[number], suffix: string) =>
    `${o.title || o.lot_id} · ${[o.city, o.state].filter(Boolean).join(", ")}` +
    (o.units_left != null ? ` · ~${o.units_left}${suffix}` : "") +
    (o.photo_count > 0 ? ` · 📎${o.photo_count}` : "");

  return (
    <div className="mt-2 flex flex-wrap items-center gap-2">
      <span className="text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
        recommend
      </span>
      <Select
        value={draft.alt_listing_lot_id ?? ""}
        disabled={setAltLot.isPending}
        onValueChange={(v) =>
          v && setAltLot.mutate({ id: draft.id, alt_lot_id: v })
        }
      >
        <SelectTrigger className="h-7 w-72 text-xs">
          <SelectValue placeholder="pick a lot…" />
        </SelectTrigger>
        <SelectContent>
          {owned.length > 0 && (
            <SelectGroup>
              <SelectLabel>In stock</SelectLabel>
              {owned.map((o) => (
                <SelectItem key={o.lot_id} value={o.lot_id} className="text-xs">
                  {optLabel(o, "")}
                </SelectItem>
              ))}
            </SelectGroup>
          )}
          {incoming.length > 0 && (
            <SelectGroup>
              <SelectLabel>Incoming (may get)</SelectLabel>
              {incoming.map((o) => (
                <SelectItem key={o.lot_id} value={o.lot_id} className="text-xs">
                  {optLabel(o, " expected")}
                </SelectItem>
              ))}
            </SelectGroup>
          )}
        </SelectContent>
      </Select>
      {setAltLot.isPending && (
        <span className="text-xs text-muted-foreground">re-drafting…</span>
      )}
    </div>
  );
}

/**
 * Proposed-alternative card: the auto/LLM nearest pick (or operator override)
 * with photo-attach badge + the manual selector. `always` forces the card even
 * when no lot is picked yet (used in the Customers chat pane).
 */
export function AltChair({
  draft,
  always = false,
}: {
  draft: DraftItem;
  always?: boolean;
}) {
  const sendPhotos = useSendPhotos();
  const isRouting =
    (draft.rule_id || "").includes("out_of_area") ||
    (draft.rule_id || "").includes("sold_out");
  if (!draft.alt_listing_lot_id && !isRouting && !always) return null;
  const incoming = draft.route?.availability === "incoming";
  const miles = draft.route?.miles;
  const photoCount = draft.alt_photo_count ?? 0;
  const canSendPhotos =
    photoCount > 0 &&
    !!draft.alt_listing_lot_id &&
    draft.thread_url.startsWith("http");
  const onSendPhotos = async () => {
    if (!draft.alt_listing_lot_id) return;
    const res = await sendPhotos.mutateAsync({
      id: draft.id,
      lot_id: draft.alt_listing_lot_id,
      text: "",
    });
    if (res.ok)
      toast.success(
        res.detail === "queued"
          ? "Photos queued — the poller will send them shortly."
          : "Photos sent."
      );
    else toast.error(res.error || "Photo send failed");
  };
  return (
    <div
      className={cn(
        "mt-3 rounded-xl border border-dashed p-3",
        incoming
          ? "border-amber-300 bg-amber-50/40 dark:bg-amber-950/20"
          : "border-emerald-300 bg-emerald-50/40 dark:bg-emerald-950/20"
      )}
    >
      <div
        className={cn(
          "mb-1.5 flex items-center justify-between text-[11px] font-extrabold uppercase tracking-wide",
          incoming
            ? "text-amber-700 dark:text-amber-400"
            : "text-emerald-700 dark:text-emerald-400"
        )}
      >
        <span>🪑 proposed alternative · attached</span>
        {photoCount > 0 && (
          <span className="rounded-full bg-background/70 px-2 py-0.5 text-muted-foreground">
            📎 {photoCount} photo{photoCount === 1 ? "" : "s"} will attach
          </span>
        )}
      </div>
      {draft.alt_listing_lot_id ? (
        <div className="flex items-center gap-3">
          <ListingImage src={draft.alt_listing_photo} className="h-10 w-10" />
          <div className="flex-1">
            <div className="text-sm font-semibold">
              {draft.alt_listing_title || draft.alt_listing_lot_id}
              {(draft.alt_city || draft.alt_state) && (
                <span className="font-normal text-muted-foreground">
                  {" "}
                  · {[draft.alt_city, draft.alt_state].filter(Boolean).join(", ")}
                </span>
              )}
            </div>
            <div className="mt-0.5 text-xs text-muted-foreground">
              lot {draft.alt_listing_lot_id}
              {draft.alt_units != null &&
                ` · ~${draft.alt_units}${incoming ? " expected" : " available"}`}
              {miles != null && ` · ~${Math.round(miles)} mi`}
              {draft.route?.reason && ` · ${draft.route.reason}`}
            </div>
          </div>
          <div className="text-right">
            <Badge
              variant="soft"
              className={cn(
                incoming
                  ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                  : "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
              )}
            >
              {incoming ? "⏳ arriving soon" : "🟢 in stock"}
            </Badge>
            {draft.alt_url && (
              <a
                href={draft.alt_url}
                target="_blank"
                rel="noreferrer"
                className="mt-1.5 block text-xs font-semibold text-primary hover:underline"
              >
                ↗ listing
              </a>
            )}
          </div>
        </div>
      ) : (
        <div className="text-xs text-muted-foreground">
          No chair recommended yet — pick one to attach its photos.
        </div>
      )}
      <AltLotSelector draft={draft} />
      {canSendPhotos && (
        <div className="mt-2">
          <Button
            size="sm"
            variant="secondary"
            className="gap-1"
            onClick={onSendPhotos}
            disabled={sendPhotos.isPending}
            title="Send this lot's photos to the buyer"
          >
            📎{" "}
            {sendPhotos.isPending
              ? "Sending photos…"
              : `Send ${photoCount} photo${photoCount === 1 ? "" : "s"}`}
          </Button>
        </div>
      )}
    </div>
  );
}

/**
 * In-chat recommend panel for the Customers detail pane. A draft row is the
 * carrier for the recommendation (alt lot + re-drafted text + photo paths),
 * so a lead without one gets a "generate" button first — same machinery as
 * Ready to Send, surfaced where the operator actually chats.
 */
export function RecommendChairs({ leadId }: { leadId: string }) {
  // Drafts are keyed by thread; contact id and draft id share the encoding.
  const { data } = useDrafts("all");
  const redraft = useRedraft();
  const draft = (data?.items ?? []).find((d) => d.id === leadId);

  if (!draft) {
    return (
      <div className="mt-1 mb-4 rounded-xl border border-dashed p-3">
        <div className="mb-1.5 text-[11px] font-extrabold uppercase tracking-wide text-muted-foreground">
          🪑 recommend chairs
        </div>
        <p className="mb-2 text-xs text-muted-foreground">
          No draft yet for this customer — generate one, then pick the lot to
          recommend (nearest in-stock is chosen automatically).
        </p>
        <Button
          variant="outline"
          size="sm"
          disabled={redraft.isPending}
          onClick={() =>
            redraft.mutate(
              { id: leadId },
              { onSuccess: () => toast.success("Draft generated") }
            )
          }
        >
          {redraft.isPending ? "✨ drafting…" : "✨ Generate draft"}
        </Button>
      </div>
    );
  }
  return (
    <div className="mb-4">
      <AltChair draft={draft} always />
    </div>
  );
}
