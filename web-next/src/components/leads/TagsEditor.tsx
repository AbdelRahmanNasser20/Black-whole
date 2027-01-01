import { toast } from "sonner";
import { Check } from "lucide-react";

import { usePatchContact } from "@/api/hooks";
import { CONTACT_TAGS, TAG_LABELS } from "@/api/types";
import { tagClass } from "@/lib/colors";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";

/** Tag editor popover — same toggle pattern as AddToList, closed vocabulary.
 *  `compact` renders a tiny 🏷 trigger for tight spots (chat header, deck card). */
export function TagsEditor({
  lead,
  compact = false,
}: {
  lead: { id: string; tags?: string[] | null };
  compact?: boolean;
}) {
  const patch = usePatchContact();
  const tags = lead.tags ?? [];
  const active = new Set(tags);

  const toggle = (tag: string) => {
    const next = active.has(tag)
      ? tags.filter((t) => t !== tag)
      : [...tags, tag];
    patch.mutate(
      { id: lead.id, patch: { tags: next } },
      { onSuccess: () => toast.success(`Tags updated`) }
    );
  };

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant={compact ? "ghost" : "outline"}
          size="sm"
          className={cn(compact && "h-6 px-1.5 text-xs")}
          title="Edit tags"
        >
          🏷{compact ? "" : ` Tags${tags.length ? ` (${tags.length})` : ""}`}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-56 p-2">
        {CONTACT_TAGS.map((t) => (
          <button
            key={t}
            onClick={() => toggle(t)}
            className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-accent"
          >
            <Check
              className={`h-3.5 w-3.5 ${active.has(t) ? "opacity-100" : "opacity-0"}`}
            />
            <span className="flex-1 truncate">{TAG_LABELS[t]}</span>
          </button>
        ))}
      </PopoverContent>
    </Popover>
  );
}

/** Read-only tag chips — shared by the chat header, deck card, and list rows. */
export function TagChips({
  tags,
  max = 3,
  className,
}: {
  tags?: string[] | null;
  max?: number;
  className?: string;
}) {
  const all = tags ?? [];
  if (!all.length) return null;
  const shown = all.slice(0, max);
  return (
    <>
      {shown.map((t) => (
        <Badge key={t} className={cn(tagClass(t), className)}>
          {TAG_LABELS[t as keyof typeof TAG_LABELS] ?? t}
        </Badge>
      ))}
      {all.length > max && (
        <Badge variant="secondary" className={className}>
          +{all.length - max}
        </Badge>
      )}
    </>
  );
}
