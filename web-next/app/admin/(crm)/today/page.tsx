"use client";

import dynamic from "next/dynamic";

const Page = dynamic(() => import("@/routes/TodayPage").then((m) => m.TodayPage), {
  ssr: false,
  loading: () => <div className="p-6 text-muted-foreground">Loading…</div>,
});

export default function TodayRoute() {
  return <Page />;
}
