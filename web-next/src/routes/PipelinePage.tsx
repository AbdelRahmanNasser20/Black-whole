import { useState } from "react";
import { toast } from "sonner";
import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  TouchSensor,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from "@dnd-kit/core";

import { useContacts, usePatchContact } from "@/api/hooks";
import type { ContactFilters, LeadSummary, StageKey } from "@/api/types";
import { useStageMeta } from "@/lib/stages";
import { StageManager } from "@/components/pipeline/StageManager";
import { cn } from "@/lib/utils";
import { relativeTs } from "@/lib/format";
import { useLeadFilters } from "@/lib/useLeadFilters";
import { TierBadge } from "@/components/crm/Badges";
import { PageHeader } from "@/components/common/PageHeader";
import { PipelineToolbar } from "@/components/leads/PipelineToolbar";
import { useChatPanel } from "@/components/chat/ChatPanel";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

/** The card's visible content — shared by the column list and the DragOverlay. */
function CardBody({ lead }: { lead: LeadSummary }) {
  return (
    <>
      <div className="flex items-center gap-1 truncate text-sm font-medium">
        {lead.awaiting_reply && <span title="Awaiting your reply">🔴</span>}
        {lead.buyer_name || "(no name)"}
      </div>
      <div className="mt-1 flex items-center gap-1.5 text-xs text-muted-foreground">
        <TierBadge tier={lead.tier} />
        {lead.quantity != null && <span>· {lead.quantity} chairs</span>}
      </div>
      <div className="mt-0.5 truncate text-xs text-muted-foreground">
        {[lead.city, lead.state].filter(Boolean).join(", ") || "—"} ·{" "}
        {relativeTs(lead.last_msg_at)}
      </div>
    </>
  );
}

function LeadCard({
  lead,
  stage,
  onOpen,
}: {
  lead: LeadSummary;
  stage: StageKey;
  onOpen: () => void;
}) {
  const patch = usePatchContact();
  const { stages, label } = useStageMeta();
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: lead.id,
    data: { stage, lead },
  });

  return (
    <div
      ref={setNodeRef}
      className={cn(
        "mb-2 rounded-lg border bg-card p-2.5 shadow-sm",
        isDragging && "opacity-40"
      )}
    >
      {/* Drag handle = the info area. A plain tap (no movement) still opens the
          chat thanks to the pointer-sensor activation distance; the Select
          below stays outside the handle so the dropdown keeps working. */}
      <button
        onClick={onOpen}
        className="block w-full cursor-grab text-left active:cursor-grabbing"
        {...attributes}
        {...listeners}
      >
        <CardBody lead={lead} />
      </button>
      <Select
        value={lead.pipeline_stage}
        onValueChange={(v) =>
          patch.mutate(
            { id: lead.id, patch: { pipeline_stage: v } },
            { onSuccess: () => toast.success(`Moved to ${label(v)}`) }
          )
        }
      >
        <SelectTrigger className="mt-2 h-7 text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {stages.map((s) => (
            <SelectItem key={s.key} value={s.key}>
              {s.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

function Column({
  stage,
  title,
  filters,
  onOpen,
}: {
  stage: StageKey;
  title: string;
  filters: ContactFilters;
  onOpen: (id: string) => void;
}) {
  // The active page filters carry into each column, but the column's own stage
  // always wins (the board shows every stage regardless of any stage filter).
  const { data, isFetching } = useContacts({
    ...filters,
    stage: [stage],
    sort: "last_activity",
    limit: 100,
    offset: 0,
  });
  const items = data?.items ?? [];
  const { setNodeRef, isOver } = useDroppable({ id: stage });

  return (
    <div
      ref={setNodeRef}
      className={cn(
        // Fluid columns: each grows to share the row (no dead space right of the
        // last column on wide screens) but never shrinks below a readable min —
        // so when there are many stages the board scrolls horizontally instead.
        "flex shrink-0 grow basis-64 flex-col rounded-xl bg-muted/60 transition-colors lg:basis-72 lg:max-w-[26rem]",
        isOver && "bg-primary/15 ring-2 ring-primary/40"
      )}
    >
      <div className="flex items-center justify-between px-3 py-2 text-sm font-semibold">
        <span>{title}</span>
        <span className="rounded-full bg-background px-2 py-0.5 text-xs text-muted-foreground">
          {isFetching ? "…" : data?.total ?? 0}
        </span>
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-2 pb-2">
        {items.map((l) => (
          <LeadCard key={l.id} lead={l} stage={stage} onOpen={() => onOpen(l.id)} />
        ))}
        {items.length === 0 && !isFetching && (
          <div className="px-1 py-4 text-center text-xs text-muted-foreground">
            Empty
          </div>
        )}
      </div>
    </div>
  );
}

export function PipelinePage() {
  const { toggle: toggleChat } = useChatPanel();
  const [activeLead, setActiveLead] = useState<LeadSummary | null>(null);
  const movePatch = usePatchContact();
  const { stages, label } = useStageMeta();
  const { filters, patch, onReset } = useLeadFilters();

  const sensors = useSensors(
    // Desktop: a 6px drag distance separates a click (open) from a drag.
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    // Touch: a short long-press starts the drag, so a swipe still scrolls the
    // board / column instead of grabbing a card.
    useSensor(TouchSensor, {
      activationConstraint: { delay: 180, tolerance: 8 },
    }),
    useSensor(KeyboardSensor)
  );

  const onDragStart = (e: DragStartEvent) => {
    setActiveLead((e.active.data.current?.lead as LeadSummary) ?? null);
  };

  const onDragEnd = (e: DragEndEvent) => {
    setActiveLead(null);
    const { active, over } = e;
    if (!over) return;
    const from = active.data.current?.stage as StageKey | undefined;
    const to = over.id as StageKey;
    if (!to || from === to) return;
    movePatch.mutate(
      { id: String(active.id), patch: { pipeline_stage: to } },
      { onSuccess: () => toast.success(`Moved to ${label(to)}`) }
    );
  };

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="📊 Pipeline"
        description="Drag a card between columns — or use its dropdown — to advance the deal."
        actions={<StageManager />}
      />
      <PipelineToolbar filters={filters} onChange={patch} onReset={onReset} />
      <DndContext
        sensors={sensors}
        onDragStart={onDragStart}
        onDragEnd={onDragEnd}
        onDragCancel={() => setActiveLead(null)}
      >
        <div className="min-h-0 flex-1 overflow-x-auto p-4">
          <div className="flex h-full gap-3">
            {stages.map((s) => (
              <Column
                key={s.key}
                stage={s.key}
                title={s.label}
                filters={filters}
                onOpen={toggleChat}
              />
            ))}
          </div>
        </div>
        <DragOverlay>
          {activeLead ? (
            <div className="w-64 rotate-2 rounded-lg border bg-card p-2.5 shadow-lg lg:w-72">
              <CardBody lead={activeLead} />
            </div>
          ) : null}
        </DragOverlay>
      </DndContext>
    </div>
  );
}
