"use client";

import dynamic from "next/dynamic";

const Page = dynamic(() => import("@/routes/SequencingPage").then((m) => m.SequencingPage), {
  ssr: false,
  loading: () => <div className="p-6 text-muted-foreground">Loading…</div>,
});

export default function ReadyRoute() {
  return <Page />;
}
