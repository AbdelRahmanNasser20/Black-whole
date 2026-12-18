import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { usePollerStatus, usePatchPollerSettings } from "@/api/hooks";
import type { PollerSettings } from "@/api/types";

const FIELDS: { key: keyof PollerSettings; label: string; type: "number" | "text" }[] = [
  { key: "cadence_min", label: "Cadence (min)", type: "number" },
  { key: "quiet_hours", label: "Quiet hours (e.g. 1-7; empty = always on)", type: "text" },
  { key: "max_sends_per_day", label: "Max sends / day", type: "number" },
  { key: "min_seconds_between_sends", label: "Min seconds between sends", type: "number" },
  { key: "watchlist_radius_mi", label: "Watchlist radius (mi)", type: "number" },
];

export function SettingsForm() {
  const { data } = usePollerStatus();
  const patch = usePatchPollerSettings();
  const [form, setForm] = useState<Partial<PollerSettings>>({});

  useEffect(() => { if (data?.settings) setForm(data.settings); }, [data?.settings]);

  return (
    <Card className="p-4 space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">
        {FIELDS.map((f) => (
          <div key={f.key} className="space-y-1">
            <Label htmlFor={f.key}>{f.label}</Label>
            <Input id={f.key} type={f.type} value={String(form[f.key] ?? "")}
              onChange={(e) => setForm((p) => ({
                ...p,
                [f.key]: f.type === "number" ? Number(e.target.value) : e.target.value,
              }))} />
          </div>
        ))}
      </div>
      <div className="flex items-center gap-3">
        <Button size="sm" disabled={patch.isPending}
          onClick={() => patch.mutate(form, {
            onSuccess: () => toast.success("Settings saved"),
            onError: (e) => toast.error(String(e)),
          })}>Save</Button>
      </div>
    </Card>
  );
}
