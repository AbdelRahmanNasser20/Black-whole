import { useState } from "react";
import { ExternalLink, Monitor, Info } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";

/**
 * Live screen (BWCRM-46): embeds the Pi poller's noVNC client so an admin can
 * watch the real Chromium the poller drives. The Pi runs x11vnc on display :0
 * and websockify(+noVNC) on :6080, bound to its Tailscale interface — so this
 * only loads for viewers on the tailnet.
 *
 * Lazy by design: the iframe is not mounted until the operator clicks Connect
 * (a live VNC stream is heavy, and pointless off-Tailscale).
 */
const VNC_URL =
  process.env.NEXT_PUBLIC_POLLER_VNC_URL ?? "http://100.99.195.81:6080/vnc.html";

// An http: iframe inside an https: page is silently blocked as mixed content
// (the Render deploy is https; the Pi's noVNC is plain http on the tailnet).
// A top-level navigation to http is still allowed, so in that case we keep the
// "Open full screen" link and skip the doomed embed.
const MIXED_CONTENT =
  typeof window !== "undefined" &&
  window.location.protocol === "https:" &&
  VNC_URL.startsWith("http:");

export function LiveScreen() {
  const [connected, setConnected] = useState(false);

  return (
    <Card className="p-4 space-y-3">
      <div className="flex items-center gap-2">
        <Monitor className="h-4 w-4 text-muted-foreground" />
        <span className="text-sm font-medium">Live screen</span>
        <a
          href={VNC_URL}
          target="_blank"
          rel="noreferrer"
          className="ml-auto"
        >
          <Button variant="outline" size="sm">
            <ExternalLink className="mr-1 h-4 w-4" /> Open full screen
          </Button>
        </a>
      </div>

      <div className="flex items-start gap-2 rounded-md bg-muted/50 px-3 py-2 text-xs text-muted-foreground">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        <span>
          Streams the Pi's real Chromium over noVNC. Requires{" "}
          <b>Tailscale</b> on this device — the stream is bound to the tailnet,
          not the public internet.
        </span>
      </div>

      {MIXED_CONTENT ? (
        <div className="flex flex-col items-center gap-3 rounded-md border border-dashed py-10 text-center">
          <p className="max-w-md text-sm text-muted-foreground">
            This page is served over HTTPS but the Pi's noVNC stream is plain
            HTTP, so the browser blocks the embed (mixed content). Use{" "}
            <b>Open full screen</b> above — a new tab straight to the stream
            still works.
          </p>
        </div>
      ) : connected ? (
        <div className="overflow-hidden rounded-md border">
          <iframe
            title="Poller live screen (noVNC)"
            src={VNC_URL}
            className="h-[600px] w-full bg-black"
            allow="fullscreen"
          />
        </div>
      ) : (
        <div className="flex flex-col items-center gap-3 rounded-md border border-dashed py-10 text-center">
          <p className="text-sm text-muted-foreground">
            The live screen isn't loaded yet.
          </p>
          <Button size="sm" onClick={() => setConnected(true)}>
            <Monitor className="mr-1 h-4 w-4" /> Connect
          </Button>
        </div>
      )}
    </Card>
  );
}
