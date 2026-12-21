"use client";

import dynamic from "next/dynamic";

const Page = dynamic(() => import("@/routes/PipelinePage").then((m) => m.PipelinePage), {
  ssr: false,
  loading: () => <div className="p-6 text-muted-foreground">Loading…</div>,
});

export default function PipelineRoute() {
  return <Page />;
}
