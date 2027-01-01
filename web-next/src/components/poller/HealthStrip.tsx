import { Activity, AlertCircle, Clock, Timer, UserX } from "lucide-react";
import { Card } from "@/components/ui/card";
import { usePollerHealth } from "@/api/hooks";
import { relativeTs } from "@/lib/format";

/** Compact "flight recorder" health strip for the Admin → Activity tab
 *  (BWCRM-49): last-24h uptime, first-touch latency, and leads with no reply.
 *  Degrades to a clear "not enabled yet" note when migration 018 is unapplied. */

function fmtDuration(s: number | null | undefined): string {
  if (s == null) return "—";
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.round(s / 60)}m`;
  if (s < 86400) return `${(s / 3600).toFixed(1)}h`;
  return `${(s / 86400).toFixed(1)}d`;
}

function Tile({
  icon: Icon,
  label,
  value,
  detail,
  tone,
}: {
  icon: typeof Activity;
  label: string;
  value: string;
  detail?: string;
  tone?: "ok" | "warn" | "bad";
}) {
  const color =
    tone === "ok" ? "text-emerald-600" : tone === "warn" ? "text-amber-600" : tone === "bad" ? "text-red-600" : "text-foreground";
  return (
    <Card className="p-3">
      <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
        <Icon className="h-3.5 w-3.5" /> {label}
      </div>
      <div className={`mt-1 text-lg font-semibold leading-none ${color}`}>{value}</div>
      {detail && <div className="mt-1 text-[11px] text-muted-foreground">{detail}</div>}
    </Card>
  );
}

export function HealthStrip() {
  const { data, isLoading } = usePollerHealth();

  if (isLoading) {
    return (
      <Card className="p-3 text-xs text-muted-foreground">Loading flight recorder…</Card>
    );
  }

  if (!data || !data.enabled) {
    return (
      <Card className="flex items-center gap-2 p-3 text-xs text-muted-foreground">
        <AlertCircle className="h-4 w-4 shrink-0 text-amber-600" />
        <span>
          Flight recorder not enabled yet — apply migration{" "}
          <code className="rounded bg-muted px-1">018_flight_recorder.sql</code> to see
          uptime, reply latency, and no-reply counts here.
        </span>
      </Card>
    );
  }

  const uptime = data.uptime_pct ?? 0;
  const uptimeTone = uptime >= 90 ? "ok" : uptime >= 50 ? "warn" : "bad";
  const noReply = data.leads_no_reply ?? 0;

  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      <Tile
        icon={Activity}
        label="Uptime · 24h"
        value={`${uptime}%`}
        tone={uptimeTone}
        detail={`${data.runs_24h ?? 0} runs · last ${relativeTs(data.last_run_at)}`}
      />
      <Tile
        icon={Timer}
        label="First reply · median"
        value={fmtDuration(data.first_touch_median_s)}
        detail={`p90 ${fmtDuration(data.first_touch_p90_s)}`}
      />
      <Tile
        icon={UserX}
        label="Leads, no reply"
        value={String(noReply)}
        tone={noReply > 0 ? "warn" : "ok"}
        detail="buyers never answered"
      />
      <Tile
        icon={data.errors_24h ? AlertCircle : Clock}
        label="Errors · 24h"
        value={String(data.errors_24h ?? 0)}
        tone={data.errors_24h ? "bad" : "ok"}
        detail={`${data.active_hours_24h ?? 0}/24 active hours`}
      />
    </div>
  );
}
