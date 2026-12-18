import * as React from "react";
import { Sidebar, SidebarNav } from "./Sidebar";
import { TopBar } from "./TopBar";
import { CommandPaletteProvider } from "./CommandPalette";
import { FocusModeProvider, useFocusMode } from "./FocusMode";
import { ChatPanelProvider } from "@/components/chat/ChatPanel";
import {
  Sheet,
  SheetContent,
  SheetTitle,
} from "@/components/ui/sheet";

export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <CommandPaletteProvider>
      <ChatPanelProvider>
      <FocusModeProvider>
        <AppShellBody>{children}</AppShellBody>
      </FocusModeProvider>
      </ChatPanelProvider>
    </CommandPaletteProvider>
  );
}

function AppShellBody({ children }: { children: React.ReactNode }) {
  const [mobileNavOpen, setMobileNavOpen] = React.useState(false);
  // A page in focus mode (the Ready-to-Send deck) gets the sidebar + top bar
  // too. The page that set the flag owns the way back out.
  const { chromeHidden } = useFocusMode();

  return (
    <div className="flex h-full">
      {/* Desktop sidebar (hidden under lg) */}
      {!chromeHidden && <Sidebar />}

      {/* Mobile nav drawer */}
      <Sheet open={mobileNavOpen} onOpenChange={setMobileNavOpen}>
        <SheetContent side="left" className="flex w-72 flex-col p-0">
          <SheetTitle className="sr-only">Navigation</SheetTitle>
          <div className="flex h-14 items-center gap-2 border-b px-4">
            <span className="text-xl">🪑</span>
            <span className="truncate text-sm font-bold tracking-tight">
              Marketplace CRM
            </span>
          </div>
          <SidebarNav
            collapsed={false}
            onNavigate={() => setMobileNavOpen(false)}
          />
        </SheetContent>
      </Sheet>

      <div className="flex min-w-0 flex-1 flex-col">
        {!chromeHidden && <TopBar onMenuClick={() => setMobileNavOpen(true)} />}
        <main className="min-h-0 flex-1 overflow-hidden bg-background">
          {children}
        </main>
      </div>
    </div>
  );
}
