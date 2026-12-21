"use client";

import dynamic from "next/dynamic";

const Page = dynamic(() => import("@/routes/AdminPage").then((m) => m.AdminPage), {
  ssr: false,
  loading: () => <div className="p-6 text-muted-foreground">Loading…</div>,
});

export default function CrmAdminRoute() {
  return <Page />;
}
