export function currency(n: number | null | undefined): string {
  return n == null ? "—" : `$${Number(n).toFixed(2)}`;
}

export function formatTs(ts: string | null | undefined): string {
  if (!ts) return "";
  const d = new Date(ts);
  if (isNaN(d.getTime())) return String(ts);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/**
 * Client-side twin of api/ident.encode_id: thread_url -> opaque contact id,
 * the id the app-wide chat panel opens by (useChatPanel().open(contactId(url))).
 */
export function contactId(threadUrl: string): string {
  return btoa(threadUrl).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/**
 * Whole dollars, or `null` when the figure is missing — a `role=va` session
 * gets `null` money fields and must render nothing at all, never "$null".
 */
export function money(n: number | null | undefined): string | null {
  if (n == null || !Number.isFinite(Number(n))) return null;
  return Number(n).toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  });
}

/** "3d 4h left" / "45m left" / "ended", from the API's `hours_left`. */
export function endsLabel(hoursLeft: number | null | undefined, ended = false): string {
  const h = hoursLeft;
  if (ended || h == null || h <= 0) return "ended";
  if (h < 1) return `${Math.max(1, Math.round(h * 60))}m left`;
  if (h < 48) return `${Math.floor(h)}h left`;
  return `${Math.floor(h / 24)}d ${Math.floor(h % 24)}h left`;
}

/** "Sep 21, 4:30 PM" for an auction close time; "" when there isn't one. */
export function endsAt(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      });
}

export function relativeTs(ts: string | null | undefined): string {
  if (!ts) return "—";
  const d = new Date(ts);
  if (isNaN(d.getTime())) return String(ts);
  const diff = Date.now() - d.getTime();
  const m = Math.floor(diff / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  const days = Math.floor(h / 24);
  return `${days}d ago`;
}
