import * as React from "react";

const KEY = "crm-chat-collapsed";

/**
 * App-wide collapsed/expanded state for the chat/detail side panel, persisted
 * to localStorage so it sticks across pages and reloads.
 */
export function useChatCollapse() {
  const [collapsed, setCollapsed] = React.useState(
    () => localStorage.getItem(KEY) === "1"
  );
  const toggle = React.useCallback(() => {
    setCollapsed((c) => {
      localStorage.setItem(KEY, c ? "0" : "1");
      return !c;
    });
  }, []);
  return [collapsed, toggle] as const;
}
