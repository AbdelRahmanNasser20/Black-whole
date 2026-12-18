import { ChatHeader, ChatView } from "@/components/chat/ChatView";
import { ContactContextStrip } from "./ContactContextStrip";
import { LeadDetailPane } from "./LeadDetailPane";

/**
 * The full contact surface for a single customer: the chat header, then
 * `LeadDetailPane` (tags, pipeline stage, favorite/watch, lists, notes),
 * then the embedded `ChatView` (message history + composer to text them).
 *
 * One component so every page opens the *identical* surface — text the person,
 * add/remove tags, move their pipeline stage, favorite/watch, add to lists —
 * whether they were clicked from the Respond list, a Pipeline card, a Map or
 * Sales or Watchlist pin, or a Sequence card. Kills the copy-pasted
 * header/detail/chat block the Respond & Today pages used to carry.
 *
 * `embedded` renders just the stacked pieces (for the Respond/Today asides and
 * their mobile sheets, which already supply a flex-col h-full container).
 * Default wraps them in the app-wide right-hand overlay drawer that
 * `useChatPanel` opens from anywhere.
 *
 * `offset` is for the second ("compare") slot: since the drawer is a
 * `fixed inset-0` overlay anchored right, a plain second instance would stack
 * directly on top of the first. With `offset`, on desktop (≥xl) the overlay's
 * right edge is pulled left by the panel's own width (max-w-xl = 36rem) and its
 * backdrop is dropped, so the two sheets sit side by side. Below xl it stays a
 * full-screen sheet that simply replaces the first.
 */
export function ContactDetailPanel({
  id,
  onClose,
  embedded = false,
  offset = false,
}: {
  id: string;
  onClose?: () => void;
  embedded?: boolean;
  offset?: boolean;
}) {
  const stacked = (
    <>
      <ChatHeader id={id} onClose={onClose} />
      {/* Detail pane collapsed behind a slim strip by default so the
          transcript keeps its height; expanding reveals the full
          LeadDetailPane (tags, stage, notes, facts, lists, toggles). */}
      <ContactContextStrip
        id={id}
        expandedContent={
          <div className="max-h-[45vh] overflow-auto border-t">
            <LeadDetailPane id={id} />
          </div>
        }
      />
      <div className="min-h-0 flex-1">
        <ChatView id={id} embedded hideHeader />
      </div>
    </>
  );

  if (embedded) return stacked;

  return (
    <div
      className={
        offset
          ? "fixed inset-0 z-40 flex justify-end bg-black/30 xl:right-[36rem] xl:bg-transparent"
          : "fixed inset-0 z-40 flex justify-end bg-black/30"
      }
      onClick={onClose}
    >
      <div
        className="flex h-full w-full max-w-xl flex-col bg-card shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {stacked}
      </div>
    </div>
  );
}
