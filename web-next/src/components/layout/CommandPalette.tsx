import * as React from "react";
import { useNavigate } from "@/lib/router-shim";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";

import { api, qs } from "@/api/client";
import type { LeadList } from "@/api/types";
import { FILTER_STORAGE_KEY } from "@/lib/useLeadFilters";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { NAV_ITEMS } from "./nav";

interface Ctx {
  open: () => void;
}
const CommandPaletteContext = React.createContext<Ctx | null>(null);

export function useCommandPalette() {
  const ctx = React.useContext(CommandPaletteContext);
  if (!ctx)
    throw new Error("useCommandPalette must be used within CommandPaletteProvider");
  return ctx;
}

export function CommandPaletteProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const navigate = useNavigate();
  const [open, setOpen] = React.useState(false);
  const [query, setQuery] = React.useState("");
  const [debounced, setDebounced] = React.useState("");

  // Global ⌘K / Ctrl+K.
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setOpen((o) => !o);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  React.useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 200);
    return () => clearTimeout(t);
  }, [query]);

  const { data } = useQuery({
    queryKey: ["lead-search", debounced],
    queryFn: () =>
      api.get<LeadList>(
        "/contacts" + qs({ search: debounced, limit: 6, sort: "last_activity" })
      ),
    enabled: open && debounced.length >= 2,
  });

  const visibleItems = NAV_ITEMS;
  const q = query.trim().toLowerCase();
  const pages = q
    ? visibleItems.filter((i) => i.label.toLowerCase().includes(q))
    : visibleItems;
  const leads = data?.items ?? [];

  const go = (to: string) => {
    setOpen(false);
    setQuery("");
    navigate(to);
  };

  // Jump to a lead's chat WITHOUT dropping the saved lead filters: merge the
  // persisted filter params into the URL alongside ?sel=. Navigating to a bare
  // /respond?sel=<id> would otherwise strip the filters from the URL, and the
  // already-mounted Respond page would then persist that empty set over the
  // saved filters. Carrying them through keeps the table filtered + storage intact.
  const goLead = (id: string) => {
    setOpen(false);
    setQuery("");
    const params = new URLSearchParams(localStorage.getItem(FILTER_STORAGE_KEY) || "");
    params.set("sel", id);
    navigate({ pathname: "/respond", search: params.toString() });
  };

  return (
    <CommandPaletteContext.Provider value={{ open: () => setOpen(true) }}>
      {children}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="overflow-hidden p-0 shadow-lg">
          <Command shouldFilter={false}>
            <CommandInput
              value={query}
              onValueChange={setQuery}
              placeholder="Jump to a page or search leads…"
            />
            <CommandList>
              <CommandEmpty>No results found.</CommandEmpty>
              {pages.length > 0 && (
                <CommandGroup heading="Pages">
                  {pages.map((item) => {
                    const Icon = item.icon;
                    return (
                      <CommandItem
                        key={item.to}
                        value={`page:${item.to}`}
                        onSelect={() => go(item.to)}
                      >
                        <Icon className="h-4 w-4" />
                        {item.label}
                      </CommandItem>
                    );
                  })}
                </CommandGroup>
              )}
              {leads.length > 0 && (
                <CommandGroup heading="Leads">
                  {leads.map((lead) => (
                    <CommandItem
                      key={lead.id}
                      value={`lead:${lead.id}`}
                      onSelect={() => goLead(lead.id)}
                    >
                      <Search className="h-4 w-4 opacity-50" />
                      <span className="flex-1 truncate">
                        {lead.buyer_name || "(no name)"}
                      </span>
                      <span className="truncate text-xs text-muted-foreground">
                        {[lead.city, lead.state].filter(Boolean).join(", ")}
                      </span>
                    </CommandItem>
                  ))}
                </CommandGroup>
              )}
            </CommandList>
          </Command>
        </DialogContent>
      </Dialog>
    </CommandPaletteContext.Provider>
  );
}
