import type { ReactNode } from "react";
import { Link, useSearchParams } from "@/lib/router-shim";
import {
  Columns3,
  DollarSign,
  Send,
  type LucideIcon,
} from "lucide-react";

import { useStats, usePollerStatus } from "@/api/hooks";
import { relativeTs } from "@/lib/format";
import { Card } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageContainer } from "@/components/layout/PageContainer";
import { ServicesPanel } from "@/components/poller/ServicesPanel";
import { StatusControls } from "@/components/poller/StatusControls";
import { SettingsForm } from "@/components/poller/SettingsForm";
import { LiveScreen } from "@/components/poller/LiveScreen";
import { ActivityTimeline } from "@/components/poller/ActivityTimeline";
import { ActivityFeed } from "@/components/poller/ActivityFeed";
import { HealthStrip } from "@/components/poller/HealthStrip";
import { QueuePanel } from "@/components/poller/QueuePanel";

/** One at-a-glance stat card, optionally linking to its deep page. */
function StatCard({
  to,
  label,
  value,
  detail,
  tone,
}: {
  to?: string;
  label: string;
  value: ReactNode;
  detail?: string;
  tone?: "ok" | "warn" | "bad";
}) {
  const dot =
    tone === "ok" ? "bg-emerald-500" : tone === "warn" ? "bg-amber-500" : tone === "bad" ? "bg-red-500" : null;
  const card = (
    <Card className={`h-full p-4 ${to ? "transition-colors hover:bg-accent/50" : ""}`}>
      <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
        {dot && <span className={`inline-block h-2 w-2 rounded-full ${dot}`} />}
        {label}
      </div>
      <div className="mt-1 text-2xl font-semibold leading-tight">{value}</div>
      {detail && <div className="mt-1 truncate text-xs text-muted-foreground">{detail}</div>}
    </Card>
  );
  return to ? (
    <Link to={to} className="block rounded-xl focus:outline-none focus:ring-2 focus:ring-ring">
      {card}
    </Link>
  ) : (
    card
  );
}

interface Tile {
  to: string;
  label: string;
  icon: LucideIcon;
  desc: string;
}

const TILES: Tile[] = [
  { to: "/pipeline", label: "Pipeline", icon: Columns3, desc: "Stage board across every active deal." },
  { to: "/sequencing", label: "Ready to Send", icon: Send, desc: "Review and approve the pending draft queue." },
  { to: "/sales", label: "Sales", icon: DollarSign, desc: "Sold customers, invoices, and revenue totals." },
];

export function AdminPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = searchParams.get("tab") ?? "poller";
  const tiles = TILES;
  const { data: stats } = useStats();
  const { data: poller } = usePollerStatus();

  const s = poller?.settings;
  const beat = poller?.heartbeats?.[0];
  const pollerState = s?.paused ? "PAUSED" : beat?.freshness === "alive" ? "RUNNING" : "STALE";
  const pollerTone = pollerState === "RUNNING" ? "ok" : pollerState === "PAUSED" ? "warn" : "bad";
  const autoSend = !!s?.auto_send_first_reply && !s?.no_send;

  return (
    <PageContainer width="wide">
      <h1 className="text-xl font-semibold">Admin</h1>

      <Tabs
        value={tab}
        onValueChange={(v) =>
          // Merge instead of replace so unrelated params survive a tab switch,
          // and swap the history entry so tabs don't pile up in Back.
          setSearchParams(
            (prev) => {
              const next = new URLSearchParams(prev);
              next.set("tab", v);
              return next;
            },
            { replace: true }
          )
        }
      >
        <TabsList>
          <TabsTrigger value="poller">Poller</TabsTrigger>
          <TabsTrigger value="activity">Activity</TabsTrigger>
          <TabsTrigger value="log">Log</TabsTrigger>
          <TabsTrigger value="queue">Queue</TabsTrigger>
        </TabsList>

        {/* Poller: at-a-glance stats, services/settings, and launcher. */}
        <TabsContent value="poller" className="space-y-4">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatCard
              label="Poller"
              value={pollerState}
              tone={pollerTone}
              detail={
                beat
                  ? `${beat.host} · ${beat.phase ?? "—"} · last poll ${relativeTs(beat.last_poll_at)}`
                  : "no heartbeat yet"
              }
            />
            <StatCard
              label="Auto-send"
              value={autoSend ? "ON" : "off"}
              tone={autoSend ? "ok" : "warn"}
              detail={`${beat?.sends_today ?? 0}/${s?.max_sends_per_day ?? "—"} sends today${s?.no_send ? " · kill-switch ON" : ""}`}
            />
            <StatCard
              to="/sequencing"
              label="Pending drafts"
              value={stats?.pending_drafts ?? "—"}
              detail="waiting for approval"
            />
            <StatCard
              to="/respond"
              label="Awaiting reply"
              value={stats?.awaiting_reply ?? "—"}
              detail="customers whose last message is unanswered"
            />
          </div>

          <Tabs defaultValue="health">
            <TabsList>
              <TabsTrigger value="health">Health & log</TabsTrigger>
              <TabsTrigger value="settings">Settings</TabsTrigger>
            </TabsList>

            {/* Services health */}
            <TabsContent value="health" className="space-y-3">
              <ServicesPanel />
            </TabsContent>

            {/* Poller controls + settings (pause/resume, kill-switch, cadence, caps) */}
            <TabsContent value="settings" className="space-y-3">
              <StatusControls />
              <LiveScreen />
              <SettingsForm />
            </TabsContent>
          </Tabs>

          {/* Launcher */}
          <section className="space-y-2 pt-2">
            <h2 className="text-sm font-semibold text-muted-foreground">Go to</h2>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {tiles.map((t) => (
                <Link
                  key={t.label}
                  to={t.to}
                  className="block rounded-xl focus:outline-none focus:ring-2 focus:ring-ring"
                >
                  <Card className="h-full p-4 transition-colors hover:bg-accent/50">
                    <div className="flex items-center gap-2">
                      <t.icon className="h-4 w-4 text-muted-foreground" />
                      <span className="text-sm font-medium">{t.label}</span>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">{t.desc}</p>
                  </Card>
                </Link>
              ))}
            </div>
          </section>
        </TabsContent>

        {/* Activity, log, and queue — folded in from the old /activity page.
            Flight recorder health strip (BWCRM-49) rides above the timeline. */}
        <TabsContent value="activity" className="space-y-3">
          <HealthStrip />
          <ActivityTimeline />
        </TabsContent>
        <TabsContent value="log">
          <ActivityFeed />
        </TabsContent>
        <TabsContent value="queue">
          <QueuePanel />
        </TabsContent>
      </Tabs>
    </PageContainer>
  );
}
