import * as React from "react";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";

/**
 * Full-screen right-side overlay used on mobile (< lg) to host a page's
 * detail/chat panel that sits in a side aside on desktop. Pages keep their
 * desktop aside and gate this on `useIsMobile()`; the same selection state
 * drives both, so there's no parallel state to keep in sync.
 */
export function MobileDetailSheet({
  open,
  onOpenChange,
  title = "Details",
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title?: string;
  children: React.ReactNode;
}) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className="flex w-full max-w-full flex-col p-0 sm:max-w-full"
      >
        <SheetTitle className="sr-only">{title}</SheetTitle>
        {children}
      </SheetContent>
    </Sheet>
  );
}
