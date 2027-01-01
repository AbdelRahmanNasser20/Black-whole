import type { ReactNode } from "react";
import { LogOut, Menu, Search } from "lucide-react";

import { useLogout, useStats } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { ModeToggle } from "@/components/mode-toggle";
import { useCommandPalette } from "./CommandPalette";

function Metric({
  label,
  value,
  className,
}: {
  label: string;
  value: ReactNode;
  className?: string;
}) {
  return (
    <div className="flex flex-col">
      <span className="text-[11px] uppercase tracking-wide text-muted-foreground">
        {label}
      </span>
      <span className={`tabular text-lg font-semibold ${className ?? ""}`}>
        {value}
      </span>
    </div>
  );
}

export function TopBar({ onMenuClick }: { onMenuClick?: () => void }) {
  const { data } = useStats();
  const logout = useLogout();
  const palette = useCommandPalette();

  return (
    <header className="flex h-14 items-center gap-2 border-b bg-card px-3 lg:gap-6 lg:px-6">
      <Button
        variant="ghost"
        size="sm"
        onClick={onMenuClick}
        className="h-9 w-9 shrink-0 p-0 lg:hidden"
        aria-label="Open navigation"
      >
        <Menu className="h-5 w-5" />
      </Button>

      <Button
        variant="outline"
        size="sm"
        onClick={palette.open}
        className="h-9 w-9 justify-center gap-2 p-0 text-muted-foreground lg:w-64 lg:justify-start lg:px-3"
      >
        <Search className="h-4 w-4 shrink-0" />
        <span className="hidden flex-1 text-left lg:inline">Search…</span>
        <kbd className="pointer-events-none hidden rounded border bg-muted px-1.5 font-mono text-[10px] font-medium lg:inline">
          ⌘K
        </kbd>
      </Button>

      <div className="ml-auto flex items-center gap-2 lg:gap-6">
        {/* Stat strip. Shrinks gracefully: the three headline metrics show from
            lg, and the two lower-priority ones only appear at xl so they never
            collide with the search box between lg and xl. */}
        <div className="hidden items-center gap-4 lg:flex xl:gap-6">
          <Metric label="Leads" value={data?.total ?? "—"} />
          <Metric
            label="Hot"
            value={data?.hot ?? "—"}
            className="text-red-600 dark:text-red-400"
          />
          <Metric
            label="Warm"
            value={data?.warm ?? "—"}
            className="text-orange-600 dark:text-orange-400"
          />
          <div className="hidden items-center gap-4 xl:flex xl:gap-6">
            <Metric
              label="Favorites"
              value={data?.favorites ?? "—"}
              className="text-amber-600 dark:text-amber-400"
            />
            <Metric
              label="Pending"
              value={data?.pending_drafts ?? "—"}
              className="text-blue-600 dark:text-blue-400"
            />
          </div>
        </div>
        <ModeToggle />
        <Button
          variant="ghost"
          size="sm"
          onClick={() => logout.mutate()}
          disabled={logout.isPending}
          className="h-9 w-9 shrink-0 p-0"
          aria-label="Sign out"
          title="Sign out"
        >
          <LogOut className="h-4 w-4" />
        </Button>
      </div>
    </header>
  );
}
