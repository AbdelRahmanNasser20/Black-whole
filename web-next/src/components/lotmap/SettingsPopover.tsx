import { useState } from "react";
import { Settings } from "lucide-react";

import {
  useMatchSettings,
  usePatchMatchSettings,
  useRunSweep,
  type MatchSettings,
  type SweepReport,
} from "@/api/lotmap";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

const NUMBERS: { key: keyof MatchSettings; label: string; hint: string }[] = [
  { key: "default_radius_mi", label: "Default radius", hint: "miles, when a lot has no own radius" },
  { key: "min_placed_buyers", label: "Widen below", hint: "buyers in ring before it widens" },
  { key: "recency_days", label: "Active within", hint: "days since the last message" },
  { key: "min_quantity", label: "Or wants at least", hint: "chairs" },
  { key: "refresh_minutes", label: "Re-run every", hint: "minutes" },
];

/** Operator settings for the automatic matcher, plus a manual sweep. */
export function SettingsPopover() {
  const settings = useMatchSettings();
  const patch = usePatchMatchSettings();
  const sweep = useRunSweep();
  const [report, setReport] = useState<SweepReport | null>(null);
  const s = settings.data;

  const setNumber = (key: keyof MatchSettings, value: number) => {
    if (!Number.isFinite(value)) return;
    patch.mutate({ [key]: value } as Partial<MatchSettings>);
  };

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="secondary"
          size="sm"
          className="h-8 w-8 p-0 shadow-md"
          title="Matching settings"
        >
          <Settings className="h-4 w-4" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-72 space-y-2.5">
        <div>
          <div className="text-sm font-semibold">Matching</div>
          <p className="text-[11px] text-muted-foreground">
            How the automatic run picks customers for a new lot.
          </p>
        </div>

        {settings.isLoading && <div className="h-20 animate-pulse rounded bg-muted" />}
        {settings.isError && (
          <p className="text-xs text-muted-foreground">
            Settings aren't available — the API didn't answer.
          </p>
        )}

        {s && (
          <>
            <label className="flex items-center justify-between gap-2 text-xs">
              <span>Run automatically</span>
              <input
                type="checkbox"
                checked={s.enabled}
                onChange={(e) => patch.mutate({ enabled: e.target.checked })}
              />
            </label>
            <label className="flex items-center justify-between gap-2 text-xs">
              <span>Telegram ping</span>
              <input
                type="checkbox"
                checked={s.notify}
                onChange={(e) => patch.mutate({ notify: e.target.checked })}
              />
            </label>
            {NUMBERS.map((n) => (
              <label key={n.key} className="flex items-center justify-between gap-2 text-xs">
                <span className="min-w-0">
                  <span className="block">{n.label}</span>
                  <span className="block text-[10px] text-muted-foreground">{n.hint}</span>
                </span>
                <input
                  type="number"
                  defaultValue={String(s[n.key])}
                  onBlur={(e) => setNumber(n.key, Number(e.target.value))}
                  className="tabular h-7 w-20 shrink-0 rounded border bg-background px-1 text-right"
                />
              </label>
            ))}
            <div className="text-[11px] text-muted-foreground">
              Widens through{" "}
              <span className="tabular">{s.widen_steps.join(" → ") || "no steps"}</span> mi.
            </div>
          </>
        )}

        <div className="flex items-center gap-2 border-t pt-2">
          <Button
            size="sm"
            variant="secondary"
            className="h-7 text-[11px]"
            disabled={sweep.isPending}
            onClick={() =>
              sweep.mutate(undefined, {
                onSuccess: (r) => setReport(r),
                onError: () => setReport(null),
              })
            }
          >
            {sweep.isPending ? "Running…" : "Run sweep now"}
          </Button>
          {report && (
            <span className="tabular text-[10px] text-muted-foreground">
              {report.created ?? 0} new · {report.refreshed ?? 0} refreshed ·{" "}
              {report.archived ?? 0} archived
            </span>
          )}
          {sweep.isError && (
            <span className="text-[10px] text-muted-foreground">
              Sweep isn't wired up yet.
            </span>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
