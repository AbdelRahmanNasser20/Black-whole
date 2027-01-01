// Pipeline stage editor (BWCRM-37). Rename / recolor / reorder any stage and
// add/remove display-only custom stages. The FSM keys + automation are
// untouchable by design: built-ins can't be deleted and keys never change —
// only the display layer (stage_labels table) is edited here.

import { useState } from "react";
import { toast } from "sonner";
import { ArrowDown, ArrowUp, Lock, Plus, Settings2, Trash2 } from "lucide-react";

import type { StageInfo } from "@/api/types";
import { useStageActions } from "@/api/hooks";
import { useStageMeta } from "@/lib/stages";
import { STAGE_COLOR_CLASSES, stageColorClass } from "@/lib/colors";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

const COLOR_NONE = "__default__";

function ColorPicker({
  value,
  onChange,
  disabled,
}: {
  value: string | null;
  onChange: (color: string | null) => void;
  disabled?: boolean;
}) {
  return (
    <Select
      value={value ?? COLOR_NONE}
      onValueChange={(v) => onChange(v === COLOR_NONE ? null : v)}
      disabled={disabled}
    >
      <SelectTrigger className="h-8 w-[4.5rem] text-xs sm:w-24">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={COLOR_NONE} className="text-xs">
          Default
        </SelectItem>
        {Object.keys(STAGE_COLOR_CLASSES).map((c) => (
          <SelectItem key={c} value={c} className="text-xs">
            <span className={cn("mr-1 inline-block h-2.5 w-2.5 rounded-full", STAGE_COLOR_CLASSES[c])} />
            {c}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function StageRow({
  stage,
  isFirst,
  isLast,
  onMove,
}: {
  stage: StageInfo;
  isFirst: boolean;
  isLast: boolean;
  onMove: (key: string, dir: -1 | 1) => void;
}) {
  const { update, remove } = useStageActions();
  const [label, setLabel] = useState(stage.label);

  const commitLabel = () => {
    const next = label.trim();
    if (!next || next === stage.label) {
      setLabel(stage.label);
      return;
    }
    update.mutate(
      { key: stage.key, patch: { label: next } },
      {
        onSuccess: () => toast.success(`Renamed to “${next}”`),
        onError: (e) => {
          setLabel(stage.label);
          toast.error(e.message);
        },
      }
    );
  };

  return (
    <div className="flex items-center gap-2 rounded-lg border bg-card px-2 py-1.5">
      <div className="flex flex-col">
        <Button
          variant="ghost"
          size="icon"
          className="h-6 w-7"
          disabled={isFirst}
          onClick={() => onMove(stage.key, -1)}
          title="Move up"
        >
          <ArrowUp className="h-3.5 w-3.5" />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          className="h-6 w-7"
          disabled={isLast}
          onClick={() => onMove(stage.key, 1)}
          title="Move down"
        >
          <ArrowDown className="h-3.5 w-3.5" />
        </Button>
      </div>

      {/* Colored preview chip is redundant with the input text — hide it on
          phones so the rename input keeps a usable width. */}
      <Badge
        variant="soft"
        className={cn("hidden shrink-0 sm:inline-flex", stageColorClass(stage.key, stage.color))}
      >
        {stage.label}
      </Badge>

      <Input
        value={label}
        onChange={(e) => setLabel(e.target.value)}
        onBlur={commitLabel}
        onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
        className="h-8 flex-1 text-sm"
        aria-label={`Rename stage ${stage.label}`}
      />

      <ColorPicker
        value={stage.color}
        onChange={(color) =>
          update.mutate(
            { key: stage.key, patch: { color } },
            { onError: (e) => toast.error(e.message) }
          )
        }
      />

      {stage.is_custom ? (
        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8 text-destructive"
          title="Delete custom stage (only when empty)"
          onClick={() =>
            remove.mutate(stage.key, {
              onSuccess: () => toast.success(`Deleted “${stage.label}”`),
              // 409 carries the guard message: N contact(s) still in the stage.
              onError: (e) => toast.error(e.message.replace(/^\d+:\s*/, "")),
            })
          }
        >
          <Trash2 className="h-4 w-4" />
        </Button>
      ) : (
        <span
          className="flex h-8 w-8 items-center justify-center text-muted-foreground"
          title="Built-in FSM stage — rename/reorder only, never deletable"
        >
          <Lock className="h-3.5 w-3.5" />
        </span>
      )}
    </div>
  );
}

export function StageManager() {
  const { stages } = useStageMeta();
  const { create, reorder } = useStageActions();
  const [newLabel, setNewLabel] = useState("");

  const move = (key: string, dir: -1 | 1) => {
    const keys = stages.map((s) => s.key as string);
    const i = keys.indexOf(key);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= keys.length) return;
    [keys[i], keys[j]] = [keys[j], keys[i]];
    reorder.mutate(keys, { onError: (e) => toast.error(e.message) });
  };

  const addStage = () => {
    const label = newLabel.trim();
    if (!label) return;
    create.mutate(
      { label },
      {
        onSuccess: (s) => {
          setNewLabel("");
          toast.success(`Added stage “${s.label}”`);
        },
        onError: (e) => toast.error(e.message.replace(/^\d+:\s*/, "")),
      }
    );
  };

  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" className="gap-1.5">
          <Settings2 className="h-4 w-4" />
          Manage stages
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Pipeline stages</DialogTitle>
          <DialogDescription>
            Rename, recolor, or reorder any stage. Built-in stages (🔒) drive the
            automation and can’t be deleted — their labels are display-only.
            Custom stages are manual buckets: drag contacts into them freely; the
            bot never moves anyone there, and a custom stage can only be deleted
            once it’s empty.
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-1.5">
          {stages.map((s, i) => (
            <StageRow
              key={s.key}
              stage={s}
              isFirst={i === 0}
              isLast={i === stages.length - 1}
              onMove={move}
            />
          ))}
        </div>

        <div className="mt-2 flex items-center gap-2">
          <Input
            value={newLabel}
            onChange={(e) => setNewLabel(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && addStage()}
            placeholder="New custom stage label…"
            className="h-9 flex-1"
          />
          <Button onClick={addStage} disabled={!newLabel.trim() || create.isPending} className="gap-1">
            <Plus className="h-4 w-4" />
            Add stage
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
