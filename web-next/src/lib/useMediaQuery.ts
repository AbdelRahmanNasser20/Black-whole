import * as React from "react";

/**
 * Subscribe to a CSS media query and re-render when it flips.
 * SSR-safe (returns `false` when `window`/`matchMedia` is unavailable).
 */
export function useMediaQuery(query: string): boolean {
  const getMatch = React.useCallback(() => {
    if (typeof window === "undefined" || !window.matchMedia) return false;
    return window.matchMedia(query).matches;
  }, [query]);

  const [matches, setMatches] = React.useState(getMatch);

  React.useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mql = window.matchMedia(query);
    const onChange = () => setMatches(mql.matches);
    onChange(); // sync in case the query changed between render and effect
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, [query]);

  return matches;
}

/**
 * True on phone/tablet-width viewports — anything below Tailwind's `lg` (1024px).
 * iPhone landscape (~844px) and portrait (~390px) are both mobile by this rule,
 * matching the `lg:` CSS breakpoints used across the app.
 */
export function useIsMobile(): boolean {
  return useMediaQuery("(max-width: 1023px)");
}
