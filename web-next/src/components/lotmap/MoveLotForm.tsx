import { useState } from "react";

import { usePatchListing } from "@/api/hooks";
import type { LotMapListing } from "@/api/lotmap";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/**
 * "These chairs sit somewhere else now" — city / state / zip straight onto
 * `PATCH /api/inventory/{lot_id}`. Moving a lot moves its ring, so every
 * nearby count on the page changes with it.
 */
export function MoveLotForm({
  listing,
  onDone,
}: {
  listing: LotMapListing;
  onDone: () => void;
}) {
  const patch = usePatchListing();
  const [city, setCity] = useState(listing.city ?? "");
  const [state, setState] = useState(listing.state ?? "");
  const [zip, setZip] = useState(listing.zip ?? "");

  const save = async () => {
    if (!listing.lot_id) return;
    await patch.mutateAsync({
      lotId: listing.lot_id,
      patch: {
        city: city.trim() || null,
        state: state.trim().toUpperCase() || null,
        zip: zip.trim() || null,
      },
    });
    onDone();
  };

  return (
    <div className="space-y-1.5 rounded-lg border bg-card p-3 shadow-lg">
      <div className="text-xs font-semibold">📦 Move lot — where do these chairs sit now?</div>
      <div className="grid grid-cols-[1fr_3.5rem_4.5rem] gap-1">
        <Input
          autoFocus
          value={city}
          onChange={(e) => setCity(e.target.value)}
          placeholder="City"
          className="h-8 text-xs"
        />
        <Input
          value={state}
          onChange={(e) => setState(e.target.value)}
          placeholder="ST"
          maxLength={2}
          className="h-8 text-xs"
        />
        <Input
          value={zip}
          onChange={(e) => setZip(e.target.value)}
          placeholder="Zip"
          className="h-8 text-xs"
        />
      </div>
      <div className="flex items-center gap-1">
        <Button size="sm" className="h-7" onClick={save} disabled={patch.isPending}>
          {patch.isPending ? "Saving…" : "Save"}
        </Button>
        <Button size="sm" variant="ghost" className="h-7" onClick={onDone}>
          Cancel
        </Button>
        {patch.isError && <span className="text-[11px] text-destructive">save failed</span>}
      </div>
      <p className="text-[10px] text-muted-foreground">
        A zip pins the zip centroid; a state alone only pins the state.
      </p>
    </div>
  );
}
