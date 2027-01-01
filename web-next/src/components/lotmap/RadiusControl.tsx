import type { MatchSettings } from "@/api/lotmap";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export const RADIUS_MIN = 25;
export const RADIUS_MAX = 1500;
const STEP = 25;

/**
 * The radius slider.
 *
 * `value` is the draft the ring is drawn from, so it moves with the thumb —
 * the fetch behind it is debounced by the page. The marks are the numbers the
 * matcher itself uses: the global default and each auto-widen step.
 */
export function RadiusControl({
  value,
  onChange,
  settings,
  source,
  widenedFrom,
  override,
  onSave,
  onReset,
  saving,
}: {
  value: number;
  onChange: (miles: number) => void;
  settings: MatchSettings | undefined;
  source: "query" | "override" | "default" | "widened";
  widenedFrom: number | null;
  override: number | null;
  onSave: () => void;
  onReset: () => void;
  saving: boolean;
}) {
  const marks = [settings?.default_radius_mi ?? 300, ...(settings?.widen_steps ?? [])].filter(
    (m) => m >= RADIUS_MIN && m <= RADIUS_MAX
  );
  const pos = (m: number) => ((m - RADIUS_MIN) / (RADIUS_MAX - RADIUS_MIN)) * 100;
  const dirty = override == null || override !== value;

  return (
    <div className="border-b px-3 py-2">
      <div className="flex items-baseline justify-between">
        <span className="text-xs font-medium">Search radius</span>
        <span className="flex items-baseline gap-1">
          <input
            type="number"
            value={value}
            min={RADIUS_MIN}
            max={RADIUS_MAX}
            step={STEP}
            onChange={(e) => {
              const n = Number(e.target.value);
              if (Number.isFinite(n)) onChange(Math.max(RADIUS_MIN, Math.min(RADIUS_MAX, n)));
            }}
            className="tabular h-6 w-16 rounded border bg-background px-1 text-right text-xs"
            aria-label="Radius in miles"
          />
          <span className="text-[11px] text-muted-foreground">mi</span>
        </span>
      </div>

      <div className="relative mt-2 pb-6">
        <input
          type="range"
          min={RADIUS_MIN}
          max={RADIUS_MAX}
          step={STEP}
          value={value}
          onChange={(e) => onChange(Number(e.target.value))}
          aria-label="Search radius in miles"
          className={cn(
            "h-1.5 w-full cursor-pointer appearance-none rounded-full bg-muted accent-primary",
            "[&::-webkit-slider-thumb]:h-4 [&::-webkit-slider-thumb]:w-4 [&::-webkit-slider-thumb]:appearance-none",
            "[&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:border-2",
            "[&::-webkit-slider-thumb]:border-background [&::-webkit-slider-thumb]:bg-primary",
            "[&::-webkit-slider-thumb]:shadow",
            "[&::-moz-range-thumb]:h-4 [&::-moz-range-thumb]:w-4 [&::-moz-range-thumb]:rounded-full",
            "[&::-moz-range-thumb]:border-2 [&::-moz-range-thumb]:border-background [&::-moz-range-thumb]:bg-primary"
          )}
        />
        {/* Snap marks: the default and each widen step, so the operator can see
            where the automatic behaviour would have landed. */}
        {marks.map((m) => (
          <button
            key={m}
            onClick={() => onChange(m)}
            title={`Snap to ${m} mi`}
            style={{ left: `${pos(m)}%` }}
            className="absolute top-5 -translate-x-1/2 text-[9px] tabular leading-none text-muted-foreground hover:text-foreground"
          >
            <span className="mx-auto mb-0.5 block h-1.5 w-px bg-border" />
            {m}
          </button>
        ))}
      </div>

      <div className="mt-1 flex flex-wrap items-center gap-1">
        <Button
          size="sm"
          variant="secondary"
          className="h-7 text-[11px]"
          onClick={onSave}
          disabled={saving || !dirty}
          title="Pin this radius to this listing, so the automatic run uses it too"
        >
          {saving ? "Saving…" : "Save as this lot's radius"}
        </Button>
        {override != null && (
          <Button
            size="sm"
            variant="ghost"
            className="h-7 text-[11px]"
            onClick={onReset}
            disabled={saving}
            title="Go back to the global default and auto-widening"
          >
            Reset
          </Button>
        )}
        <span className="ml-auto text-[10px] text-muted-foreground">
          {source === "override" && "this lot's own radius"}
          {source === "widened" && widenedFrom != null && (
            <>
              auto-widened from <span className="tabular">{widenedFrom}</span> mi
            </>
          )}
          {source === "default" && "global default"}
          {source === "query" && "preview — not saved"}
        </span>
      </div>
    </div>
  );
}
