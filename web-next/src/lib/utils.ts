import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import { toast } from "sonner";

/** Merge conditional class names, de-duping conflicting Tailwind utilities. */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/**
 * External link to the live conversation for a stored thread_url, normalized
 * to the canonical facebook.com form (handles messenger.com / marketplace
 * variants). Synthetic `manual:fb_export:` URLs have no live page → null
 * (hide the link).
 */
export function conversationUrl(threadUrl?: string | null): string | null {
  if (!threadUrl || !threadUrl.startsWith("http")) return null;
  const m = threadUrl.match(/\/t\/(\d+)/);
  return m ? `https://www.facebook.com/messages/t/${m[1]}/` : threadUrl;
}

/** eBay buyer threads are stored as `ebay:conv/<username>` (scripts/ebay_sync.py). */
export function isEbayThread(threadUrl?: string | null): boolean {
  return !!threadUrl && threadUrl.startsWith("ebay:");
}

/** The eBay username behind an `ebay:conv/<username>` thread, else null. */
export function ebayUsername(threadUrl?: string | null): string | null {
  if (!threadUrl || !threadUrl.startsWith("ebay:conv/")) return null;
  return threadUrl.slice("ebay:conv/".length) || null;
}

/** eBay has no stable per-conversation URL — open the seller's Messages
 *  inbox (the ebay-messages skill finds the thread by username). */
export const EBAY_MESSAGES_URL = "https://www.ebay.com/mesg";

/** Composer placeholder on an eBay thread: no send from the CRM. */
export const EBAY_CANNOT_SEND =
  "eBay buyer — reply on eBay (ebay-messages skill, after your OK); it syncs back here";

/** The buyer's public eBay profile (feedback page). */
export function ebayProfileUrl(threadUrl?: string | null): string | null {
  const u = ebayUsername(threadUrl);
  return u ? `https://www.ebay.com/usr/${encodeURIComponent(u)}` : null;
}

/** Where the "open this conversation" link goes: the Facebook thread, or the
 *  eBay Messages inbox for an eBay buyer; null for manual/import leads. */
export function threadLinkUrl(threadUrl?: string | null): string | null {
  if (isEbayThread(threadUrl)) return EBAY_MESSAGES_URL;
  return conversationUrl(threadUrl);
}

/** Copy text to the clipboard with a toast either way (the operator copies
 *  profile links / thread links from a phone, so feedback matters). */
export function copyText(text: string, okMsg = "Copied") {
  navigator.clipboard
    .writeText(text)
    .then(() => toast.success(okMsg))
    .catch(() => toast.error("Copy failed"));
}
