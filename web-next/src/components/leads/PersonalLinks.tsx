import { Copy } from "lucide-react";

import { cn, copyText } from "@/lib/utils";

type Linked = {
  fb_profile_url?: string | null;
  personal_thread_url?: string | null;
};

const short = (u: string) => u.replace(/^https:\/\/www\.facebook\.com\//, "fb.com/");

/** The buyer's PERSONAL links, shown right under their name wherever a
 *  contact is rendered: profile page (`contacts.fb_profile_url`) and personal
 *  Messenger chat (`contacts.personal_thread_url` — never the marketplace
 *  thread). Renders nothing when neither is stored. Clicks don't bubble, so
 *  it is safe inside clickable table rows. */
export function PersonalLinks({ lead, className }: { lead?: Linked | null; className?: string }) {
  const profile = lead?.fb_profile_url || null;
  const chat = lead?.personal_thread_url || null;
  if (!profile && !chat) return null;
  const stop = (e: React.MouseEvent) => e.stopPropagation();
  return (
    <div
      className={cn("flex min-w-0 flex-wrap items-center gap-x-1 text-xs font-normal", className)}
      onClick={stop}
    >
      {profile && (
        <>
          <a
            href={profile}
            target="_blank"
            rel="noreferrer"
            title={`Personal Facebook profile\n${profile}`}
            className="truncate text-primary hover:underline"
          >
            {short(profile)}
          </a>
          <button
            type="button"
            onClick={() => copyText(profile, "Copied profile link")}
            title="Copy the profile link"
            className="text-muted-foreground hover:text-foreground"
          >
            <Copy className="h-3 w-3" />
          </button>
        </>
      )}
      {profile && chat && <span className="text-muted-foreground">·</span>}
      {chat && (
        <>
          <a
            href={chat}
            target="_blank"
            rel="noreferrer"
            title={`Personal Messenger chat (not the marketplace thread)\n${chat}`}
            className="text-primary hover:underline"
          >
            chat
          </a>
          <button
            type="button"
            onClick={() => copyText(chat, "Copied personal chat link")}
            title="Copy the personal chat link"
            className="text-muted-foreground hover:text-foreground"
          >
            <Copy className="h-3 w-3" />
          </button>
        </>
      )}
    </div>
  );
}
