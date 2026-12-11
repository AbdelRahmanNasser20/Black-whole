import { useEffect, useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight, StickyNote } from "lucide-react";
import { toast } from "sonner";

import { useContact, usePatchContact } from "@/api/hooks";
import type { Stage } from "@/api/types";
import { STAGES, STAGE_LABELS } from "@/api/types";
import { stageStyle } from "@/lib/colors";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { TagChips, TagsEditor } from "./TagsEditor";

/**
 * Compact contact context strip — the one bar every chat surface mounts so
 * tags, pipeline stage, and notes are editable from ANY conversation view
 * (chat overlay, Ready-to-Send card, contact panel) without stealing space
 * from the transcript.
 *
 * Collapsed (default): a single slim row — tag chips, stage badge, a 📝
 * indicator when the lead has notes — so the message area keeps its height.
 * Click to expand into the editor drawer: `TagsEditor` (shared, #66), the
 * same stage `<select>` pattern as `LeadDetailPane`, and a notes textarea
 * saving to `contacts.notes` through the existing contact PATCH.
 *
 * `expandedContent` swaps the built-in editor for a richer pane (the
 * ContactDetailPanel passes the full `LeadDetailPane`) while keeping the
 * identical collapsed bar everywhere.
 */
export function ContactContextStrip({
  id,
  expandedContent,
  className,
}: {
  id: string;
  /** Replace the built-in tags/stage/notes editor with a custom pane. */
  expandedContent?: ReactNode;
  className?: string;
}) {
  const { data: lead } = useContact(id);
  const patch = usePatchContact();
  const [open, setOpen] = useState(false);

  if (!lead) return null;

  const stage = stageStyle(lead.pipeline_stage as Stage);
  const hasNotes = !!(lead.notes && lead.notes.trim());

  return (
    <div className={cn("shrink-0 border-b bg-card", className)}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex min-h-9 w-full items-center gap-1.5 px-3 py-1.5 text-left hover:bg-accent/50"
        title={open ? "Collapse contact details" : "Edit tags, stage & notes"}
        aria-expanded={open}
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        )}
        <Badge className={cn("px-1.5 py-0 text-[10px]", stage.className)}>
          {stage.label}
        </Badge>
        <TagChips tags={lead.tags} max={3} className="px-1.5 py-0 text-[10px]" />
        {hasNotes && (
          <span
            className="inline-flex items-center gap-0.5 text-[10px] text-muted-foreground"
            title={lead.notes ?? undefined}
          >
            <StickyNote className="h-3 w-3" /> notes
          </span>
        )}
        <span className="ml-auto text-[10px] text-muted-foreground">
          {open ? "hide" : "tags · stage · notes"}
        </span>
      </button>

      {open &&
        (expandedContent ?? (
          // Expansion is capped to the viewport so the transcript stays
          // visible on phones.
          <div className="max-h-[min(45vh,20rem)] space-y-2 overflow-auto border-t px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <TagsEditor lead={lead} />
              <Select
                value={lead.pipeline_stage}
                onValueChange={(v) =>
                  patch.mutate({
                    id: lead.id,
                    patch: { pipeline_stage: v as Stage },
                  })
                }
              >
                <SelectTrigger className="h-8 w-40">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {STAGES.map((s) => (
                    <SelectItem key={s} value={s}>
                      {STAGE_LABELS[s]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <NotesEditor id={lead.id} notes={lead.notes} />
          </div>
        ))}
    </div>
  );
}

/** Notes textarea bound to `contacts.notes` — save on blur (same behavior as
 *  LeadDetailPane) plus an explicit Save button when dirty. */
function NotesEditor({ id, notes }: { id: string; notes: string | null }) {
  const patch = usePatchContact();
  const [value, setValue] = useState(notes ?? "");

  useEffect(() => {
    setValue(notes ?? "");
  }, [id, notes]);

  const dirty = value !== (notes ?? "");
  const save = () => {
    if (!dirty) return;
    patch.mutate(
      { id, patch: { notes: value } },
      { onSuccess: () => toast.success("Notes saved") }
    );
  };

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <Label className="text-[11px] uppercase tracking-wide text-muted-foreground">
          My notes
        </Label>
        {dirty && (
          <Button
            size="sm"
            className="h-6 px-2 text-[11px]"
            onClick={save}
            disabled={patch.isPending}
          >
            Save
          </Button>
        )}
      </div>
      <Textarea
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onBlur={save}
        rows={3}
        placeholder="Notes about this lead…"
        className="text-sm"
      />
    </div>
  );
}
