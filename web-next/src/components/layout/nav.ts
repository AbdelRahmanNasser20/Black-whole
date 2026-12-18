import {
  Columns3,
  Cog,
  DollarSign,
  Home,
  Map as MapIcon,
  MessageSquare,
  Send,
  type LucideIcon,
} from "lucide-react";

import type { Stats } from "@/api/types";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Stats key whose value renders as a count badge (optional). */
  badge?: keyof Stats;
  end?: boolean;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    label: "Work",
    items: [
      { to: "/", label: "Today", icon: Home, badge: "awaiting_reply", end: true },
      { to: "/respond", label: "Customers", icon: MessageSquare },
      { to: "/pipeline", label: "Pipeline", icon: Columns3 },
      { to: "/sequencing", label: "Ready to Send", icon: Send, badge: "pending_drafts" },
    ],
  },
  {
    label: "Data",
    items: [
      { to: "/sales", label: "Sales", icon: DollarSign },
    ],
  },
  {
    label: "Geo",
    items: [
      { to: "/map", label: "Map", icon: MapIcon },
    ],
  },
  {
    label: "System",
    items: [
      { to: "/admin", label: "CRM Admin", icon: Cog },
    ],
  },
];

export const NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((g) => g.items);
