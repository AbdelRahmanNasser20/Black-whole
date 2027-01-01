import * as React from "react";

/**
 * App-chrome visibility, so a page can claim the whole viewport.
 *
 * Ready-to-Send is why this exists: the page header + prep bar + filter
 * toolbar ate ~200px of height, so a tinder deck card never fit on screen and
 * its swipe controls sat below the fold. A page flips `chromeHidden` and the
 * shell drops the sidebar + top bar too.
 *
 * Deliberately NOT persisted here — the flag only lives as long as the page
 * that set it is mounted (pages reset it on unmount), so you can never
 * navigate elsewhere and find the nav gone with no way back. A page that wants
 * the setting to stick across visits persists its own preference and re-applies
 * it on mount.
 */
type FocusModeCtx = {
  chromeHidden: boolean;
  setChromeHidden: (hidden: boolean) => void;
};

const Ctx = React.createContext<FocusModeCtx>({
  chromeHidden: false,
  setChromeHidden: () => {},
});

export function FocusModeProvider({ children }: { children: React.ReactNode }) {
  const [chromeHidden, setChromeHidden] = React.useState(false);
  const value = React.useMemo(
    () => ({ chromeHidden, setChromeHidden }),
    [chromeHidden]
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useFocusMode() {
  return React.useContext(Ctx);
}
