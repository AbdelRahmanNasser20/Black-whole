"use client";

import dynamic from "next/dynamic";

// The ported CRM SPA reads localStorage/window during render, so the shell is
// client-only. The middleware has already checked the session.
const Providers = dynamic(() => import("./Providers"), {
  ssr: false,
  loading: () => <div className="p-6 text-muted-foreground">Loading…</div>,
});

export default function CrmLayout({ children }: { children: React.ReactNode }) {
  return <Providers>{children}</Providers>;
}
