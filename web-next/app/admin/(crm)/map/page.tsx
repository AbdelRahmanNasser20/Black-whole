"use client";

import dynamic from "next/dynamic";

const Page = dynamic(() => import("@/routes/MapPage").then((m) => m.MapPage), {
  ssr: false,
  loading: () => <div className="p-6 text-muted-foreground">Loading…</div>,
});

export default function MapRoute() {
  return <Page />;
}
