"use client";

import dynamic from "next/dynamic";

const Page = dynamic(() => import("@/routes/SalesPage").then((m) => m.SalesPage), {
  ssr: false,
  loading: () => <div className="p-6 text-muted-foreground">Loading…</div>,
});

export default function SalesRoute() {
  return <Page />;
}
