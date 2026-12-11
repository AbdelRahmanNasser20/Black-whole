"use client";

import dynamic from "next/dynamic";

const Page = dynamic(() => import("@/routes/LeadsPage").then((m) => m.LeadsPage), {
  ssr: false,
  loading: () => <div className="p-6 text-muted-foreground">Loading…</div>,
});

export default function CustomersRoute() {
  return <Page />;
}
