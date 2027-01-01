import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * Scroll + width wrapper for document-style routes (Admin, Listings, Sandbox).
 *
 * The app shell's <main> is `overflow-hidden` so app-frame pages can own their
 * own internal scroll panes. Document pages have no such pane, so without this
 * wrapper any content taller than the viewport is clipped with no scrollbar
 * (the "can't scroll down" bug). The outer div is the scroll container
 * (full-width, so the scrollbar sits at the viewport edge); the inner div
 * centres the content and caps its width.
 */
const WIDTHS = {
  default: "max-w-5xl",
  wide: "max-w-7xl",
  full: "max-w-none",
} as const;

export function PageContainer({
  children,
  width = "default",
  className,
}: {
  children: ReactNode;
  width?: keyof typeof WIDTHS;
  className?: string;
}) {
  return (
    <div className="h-full overflow-y-auto overscroll-contain">
      <div className={cn("mx-auto w-full space-y-4 p-4", WIDTHS[width], className)}>
        {children}
      </div>
    </div>
  );
}
