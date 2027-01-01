import * as React from "react";
import { NavLink } from "@/lib/router-shim";
import { ExternalLink, PanelLeftClose, PanelLeftOpen } from "lucide-react";

import { cn } from "@/lib/utils";
import { useStats } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { NAV_GROUPS, type NavItem } from "./nav";

const STORAGE_KEY = "crm-sidebar-collapsed";

function NavRow({
  item,
  collapsed,
  badge,
  onNavigate,
}: {
  item: NavItem;
  collapsed: boolean;
  badge?: number;
  onNavigate?: () => void;
}) {
  const Icon = item.icon;
  const link = (
    <NavLink to={item.to} end={item.end} className="block" onClick={onNavigate}>
      {({ isActive }) => (
        <span
          className={cn(
            "relative flex items-center gap-3 rounded-md text-sm font-medium transition-colors",
            collapsed ? "mx-auto h-10 w-10 justify-center" : "px-3 py-2",
            isActive
              ? "bg-primary text-primary-foreground shadow-sm"
              : "text-muted-foreground hover:bg-accent hover:text-accent-foreground"
          )}
        >
          <Icon className="h-[18px] w-[18px] shrink-0" />
          {!collapsed && <span className="flex-1 truncate">{item.label}</span>}
          {!collapsed && !!badge && (
            <span
              className={cn(
                "tabular ml-auto rounded-full px-1.5 text-xs font-semibold",
                isActive ? "bg-background/25" : "bg-primary/15 text-primary"
              )}
            >
              {badge}
            </span>
          )}
          {collapsed && !!badge && (
            <span
              className={cn(
                "absolute right-1 top-1 h-2 w-2 rounded-full ring-2 ring-card",
                isActive ? "bg-primary-foreground" : "bg-primary"
              )}
            />
          )}
        </span>
      )}
    </NavLink>
  );

  if (!collapsed) return link;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent side="right">
        {item.label}
        {!!badge && ` (${badge})`}
      </TooltipContent>
    </Tooltip>
  );
}

/**
 * The scrollable nav body (groups + rows + badges), shared by the desktop
 * `Sidebar` and the mobile drawer. `onNavigate` fires on any link click —
 * the drawer uses it to close itself.
 */
export function SidebarNav({
  collapsed,
  onNavigate,
}: {
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const { data: stats } = useStats();
  const groups = NAV_GROUPS;
  return (
    <nav className="flex-1 space-y-4 overflow-y-auto p-2">
      {groups.map((group) => (
        <div key={group.label} className="space-y-1">
          {!collapsed && (
            <p className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground/70">
              {group.label}
            </p>
          )}
          {group.items.map((item) => {
            const badge = item.badge
              ? (stats?.[item.badge] as number | undefined)
              : undefined;
            return (
              <NavRow
                key={item.to}
                item={item}
                collapsed={collapsed}
                badge={badge}
                onNavigate={onNavigate}
              />
            );
          })}
        </div>
      ))}
    </nav>
  );
}

export function Sidebar() {
  const [collapsed, setCollapsed] = React.useState(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  });

  const toggle = () => {
    setCollapsed((c) => {
      const next = !c;
      localStorage.setItem(STORAGE_KEY, next ? "1" : "0");
      return next;
    });
  };

  return (
    <aside
      className={cn(
        "hidden h-full shrink-0 flex-col border-r bg-card transition-[width] duration-200 lg:flex",
        collapsed ? "w-16" : "w-60"
      )}
    >
      <div
        className={cn(
          "flex h-14 items-center gap-2 border-b px-4",
          collapsed && "justify-center px-0"
        )}
      >
        <span className="text-xl">🪑</span>
        {!collapsed && (
          <span className="truncate text-sm font-bold tracking-tight">
            Marketplace CRM
          </span>
        )}
      </div>

      <SidebarNav collapsed={collapsed} />

      {/* The rest of the site admin (Inventory, Sales, Deals, ...) is still the
          Python page at /admin. A plain <a>: it is not a Next.js route. */}
      <div className="border-t p-2">
        <a
          href="/admin"
          className={cn(
            "flex items-center gap-3 rounded-md px-3 py-2 text-sm text-muted-foreground hover:bg-accent hover:text-accent-foreground",
            collapsed && "justify-center px-0"
          )}
          title="Site admin"
        >
          <ExternalLink className="h-4 w-4 shrink-0" />
          {!collapsed && <span>Site admin</span>}
        </a>
      </div>

      <div className="border-t p-2">
        <Button
          variant="ghost"
          size="sm"
          onClick={toggle}
          className={cn("w-full justify-start gap-3", collapsed && "justify-center")}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {collapsed ? (
            <PanelLeftOpen className="h-4 w-4" />
          ) : (
            <>
              <PanelLeftClose className="h-4 w-4" />
              <span>Collapse</span>
            </>
          )}
        </Button>
      </div>
    </aside>
  );
}
