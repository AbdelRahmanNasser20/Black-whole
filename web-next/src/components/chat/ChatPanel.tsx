import {
  createContext,
  useCallback,
  useContext,
  useState,
  type ReactNode,
} from "react";

import { ContactDetailPanel } from "@/components/leads/ContactDetailPanel";

/**
 * App-wide contact panel. One shared `ContactDetailPanel` instance (detail +
 * tags + pipeline stage + embedded chat), opened from any page by id, so
 * clicking a customer anywhere shows the same full surface the Respond/Today
 * pages do — not just a bare chat.
 *
 * `toggle(id)` is the click handler to wire to a customer row: it opens that
 * customer's panel, and clicking the same customer again collapses it.
 */
type ChatPanelCtx = {
  openId: string | null;
  compareId: string | null;
  toggle: (id: string) => void;
  open: (id: string) => void;
  close: () => void;
  openCompare: (id: string) => void;
  closeCompare: () => void;
};

const Ctx = createContext<ChatPanelCtx | null>(null);

export function ChatPanelProvider({ children }: { children: ReactNode }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [compareId, setCompareId] = useState<string | null>(null);

  const open = useCallback((id: string) => setOpenId(id), []);
  const close = useCallback(() => {
    setOpenId(null);
    setCompareId(null);
  }, []);
  const toggle = useCallback(
    (id: string) =>
      setOpenId((prev) => {
        const next = prev === id ? null : id;
        // Closing the primary also drops any pinned compare, so it doesn't
        // resurface on the next open. Idempotent inner-set keeps this pure.
        if (next === null) setCompareId((c) => (c === null ? c : null));
        return next;
      }),
    []
  );
  // Compare: pin a second contact beside the first. Opening compare with the
  // panel closed just opens it normally; opening the primary's own id is a no-op.
  const openCompare = useCallback((id: string) => {
    setOpenId((prev) => {
      if (!prev) return id;
      // Same id as the primary → no-op. Same id already compared → no-op.
      setCompareId((c) => (prev === id || c === id ? c : id));
      return prev;
    });
  }, []);
  const closeCompare = useCallback(() => setCompareId(null), []);

  return (
    <Ctx.Provider
      value={{ openId, compareId, toggle, open, close, openCompare, closeCompare }}
    >
      {children}
      {openId && <ContactDetailPanel id={openId} onClose={close} />}
      {openId && compareId && (
        <ContactDetailPanel id={compareId} onClose={closeCompare} offset />
      )}
    </Ctx.Provider>
  );
}

export function useChatPanel(): ChatPanelCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error("useChatPanel must be used within <ChatPanelProvider>");
  return c;
}
