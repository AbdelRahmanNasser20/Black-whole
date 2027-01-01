import { useState } from "react";
import { toast } from "sonner";
import { Activity, Power, Zap } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  usePollerStatus, useSetPaused, usePollerPing, usePollerPollNow,
  usePatchPollerSettings, useRestartPoller, useCommandStatus,
} from "@/api/hooks";

export function StatusControls() {
  const { data } = usePollerStatus();
  const setPaused = useSetPaused();
  const patch = usePatchPollerSettings();
  const ping = usePollerPing();
  const pollNow = usePollerPollNow();
  const restart = useRestartPoller();
  const [rtt, setRtt] = useState<number | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [restartId, setRestartId] = useState<string | null>(null);
  // Track the queued restart through the command queue (pending → running →
  // done). It flips to "done" right as the poller exits to redeploy.
  const { data: restartCmd } = useCommandStatus(restartId);

  const s = data?.settings;
  const beat = data?.heartbeats?.[0];
  const state = s?.paused ? "PAUSED" : beat?.freshness === "alive" ? "RUNNING" : "STALE";
  const tone = state === "RUNNING" ? "bg-emerald-500" : state === "PAUSED" ? "bg-amber-500" : "bg-red-500";

  return (
    <Card className="p-4 space-y-4">
      <div className="flex items-center gap-3">
        <span className={`inline-block h-3 w-3 rounded-full ${tone}`} />
        <span className="text-lg font-semibold">{state}</span>
        {beat && <Badge variant="secondary">{beat.host} · pid {beat.pid}</Badge>}
        {beat && <span className="text-xs text-muted-foreground">{beat.phase} · {beat.sends_today ?? 0}/{s?.max_sends_per_day} sends today</span>}
      </div>

      <div className="flex flex-wrap items-center gap-4">
        <label className="flex items-center gap-2 text-sm">
          <Switch checked={!s?.paused}
            onCheckedChange={(v) => setPaused.mutate(!v, {
              onSuccess: () => toast.success(v ? "Poller resumed" : "Poller paused"),
              onError: (e) => toast.error(String(e)),
            })} />
          {s?.paused ? "Paused" : "Running"}
        </label>

        <label className="flex items-center gap-2 text-sm">
          <Switch checked={!!s?.no_send}
            onCheckedChange={(v) => patch.mutate({ no_send: v }, {
              onSuccess: () => toast.success(`Send kill-switch ${v ? "ON" : "off"}`),
            })} />
          Send kill-switch
        </label>

        <label className="flex items-center gap-2 text-sm">
          <Switch checked={!!s?.auto_send_first_reply}
            onCheckedChange={(v) => patch.mutate({ auto_send_first_reply: v }, {
              onSuccess: () => toast.success(`Auto-send first reply ${v ? "ON" : "off"}`),
            })} />
          Auto-send first reply
        </label>
      </div>

      <div className="flex gap-2">
        <Button variant="outline" size="sm" disabled={ping.isPending}
          onClick={() => ping.mutate(undefined, {
            onSuccess: (r) => { setRtt(r.round_trip_ms); toast.success(r.round_trip_ms != null ? `Pong in ${r.round_trip_ms}ms` : "Ping queued"); },
            onError: (e) => toast.error(String(e)),
          })}>
          <Activity className="mr-1 h-4 w-4" /> Ping{rtt != null ? ` (${rtt}ms)` : ""}
        </Button>
        <Button variant="outline" size="sm" disabled={pollNow.isPending}
          onClick={() => pollNow.mutate(undefined, { onSuccess: () => toast.success("Poll requested") })}>
          <Zap className="mr-1 h-4 w-4" /> Poll now
        </Button>
        <Button variant="destructive" size="sm"
          disabled={restart.isPending}
          onClick={() => setConfirmOpen(true)}>
          <Power className="mr-1 h-4 w-4" /> Restart poller
        </Button>
      </div>

      {restartId && (
        <div className="rounded-md bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-500">
          Restart queued (command {restartId.slice(0, 8)}…) — status:{" "}
          <b>{restartCmd?.status ?? "pending"}</b>. The poller pulls the latest
          code and comes back in ~60s; the status dot above will dip then go
          green.
        </div>
      )}

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Restart poller?</DialogTitle>
            <DialogDescription>
              Poller will go dark ~60s and pull the latest code.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setConfirmOpen(false)}>
              Cancel
            </Button>
            <Button variant="destructive" size="sm" disabled={restart.isPending}
              onClick={() => {
                setConfirmOpen(false);
                restart.mutate(undefined, {
                  onSuccess: (r) => { setRestartId(r.id); toast.success("Restart queued — poller redeploying (~60s)"); },
                  onError: (e) => toast.error(String(e)),
                });
              }}>
              <Power className="mr-1 h-4 w-4" /> Restart now
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {beat?.last_error && (
        <div className="rounded-md bg-red-500/10 px-3 py-2 text-xs text-red-600">
          Last error: {beat.last_error}
        </div>
      )}

      {beat?.env_mismatch && Object.keys(beat.env_mismatch).length > 0 && (
        <div className="rounded-md bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-500">
          <div className="font-medium">Settings here override the poller's .env:</div>
          {Object.entries(beat.env_mismatch).map(([k, v]) => (
            <div key={k}>
              {k}: env says <b>{String(v.env)}</b>, settings say <b>{String(v.db)}</b> (settings win)
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
