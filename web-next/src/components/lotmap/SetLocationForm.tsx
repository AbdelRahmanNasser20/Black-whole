import { useState } from "react";

import { useSetBuyerLocation, type MatchItem } from "@/api/lotmap";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/**
 * Give a buyer a place by hand (`geo_source='operator'`).
 *
 * The server refuses anything it can't resolve — a 422 lands here as plain
 * text under the fields rather than a toast, because the fix is in the fields.
 */
export function SetLocationForm({
  item,
  onDone,
}: {
  item: MatchItem;
  onDone: () => void;
}) {
  const setLocation = useSetBuyerLocation();
  const [city, setCity] = useState(item.city ?? "");
  const [state, setState] = useState(item.state ?? "");
  const [zip, setZip] = useState("");
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setError(null);
    try {
      await setLocation.mutateAsync({
        id: item.id,
        patch: {
          city: city.trim() || null,
          state: state.trim().toUpperCase() || null,
          zip: zip.trim() || null,
        },
      });
      onDone();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg.replace(/^\d+:\s*/, ""));
    }
  };

  return (
    <div className="space-y-1.5 border-b bg-primary/5 px-3 py-2">
      <div className="text-[11px] font-medium text-muted-foreground">
        Where is {item.name ?? "this customer"}?
      </div>
      <div className="grid grid-cols-[1fr_3.5rem_4.5rem] gap-1">
        <Input
          autoFocus
          value={city}
          onChange={(e) => setCity(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && save()}
          placeholder="City"
          className="h-8 text-xs"
        />
        <Input
          value={state}
          onChange={(e) => setState(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && save()}
          placeholder="ST"
          maxLength={2}
          className="h-8 text-xs"
        />
        <Input
          value={zip}
          onChange={(e) => setZip(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && save()}
          placeholder="Zip"
          className="h-8 text-xs"
        />
      </div>
      <div className="flex items-center gap-1">
        <Button size="sm" className="h-7" onClick={save} disabled={setLocation.isPending}>
          {setLocation.isPending ? "Saving…" : "Save location"}
        </Button>
        <Button size="sm" variant="ghost" className="h-7" onClick={onDone}>
          Cancel
        </Button>
      </div>
      {error && <div className="text-[11px] text-destructive">{error}</div>}
      <div className="text-[10px] text-muted-foreground">
        A zip is exact, a city is close, a state alone only says "somewhere in {state || "ST"}".
      </div>
    </div>
  );
}
