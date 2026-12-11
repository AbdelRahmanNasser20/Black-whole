import { AlertTriangle, CircleDot } from "lucide-react";
import { Card } from "@/components/ui/card";
import { usePollerServices, usePollerStatus } from "@/api/hooks";

export function ServicesPanel() {
  const { data: services } = usePollerServices();
  const { data: status } = usePollerStatus();
  return (
    <Card className="p-4 space-y-3">
      <h2 className="text-sm font-semibold text-muted-foreground">Services</h2>
      {status?.multiple_hosts_warning && (
        <div className="flex items-center gap-2 rounded-md bg-amber-500/10 px-3 py-2 text-sm text-amber-600">
          <AlertTriangle className="h-4 w-4" /> {status.multiple_hosts_warning}
        </div>
      )}
      <div className="grid gap-2 sm:grid-cols-2">
        {(services ?? []).map((s, i) => (
          <div key={i} className="flex items-center gap-2 rounded-md border px-3 py-2">
            <CircleDot className={s.up ? "h-4 w-4 text-emerald-500" : "h-4 w-4 text-red-500"} />
            <div className="min-w-0">
              <div className="text-sm font-medium">{s.name}</div>
              <div className="truncate text-xs text-muted-foreground">
                {s.where}{s.detail ? ` · ${s.detail}` : ""}
              </div>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}
