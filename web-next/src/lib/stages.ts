// Editable pipeline stage labels (BWCRM-37) — one hook every stage-label
// consumer goes through. The FSM state keys stay immutable in code; only the
// display metadata (label, color, order, custom buckets) comes from the API,
// with the hardcoded STAGES/STAGE_LABELS as the always-available fallback.

import { useMemo } from "react";
import { STAGES, STAGE_LABELS, type Stage, type StageInfo } from "@/api/types";
import { useStages } from "@/api/hooks";
import { stageColorClass, type SemanticStyle } from "./colors";

/** Code-default stage list — what the UI shows with no DB row / API down. */
export const DEFAULT_STAGES: StageInfo[] = STAGES.map((key, i) => ({
  key,
  label: STAGE_LABELS[key],
  color: null,
  sort_order: (i + 1) * 10,
  is_custom: false,
}));

export interface StageMeta {
  /** Ordered stages (built-ins + custom buckets) for boards and pickers. */
  stages: StageInfo[];
  /** Display label for any stage key (falls back to the code default / key). */
  label: (key: string | null | undefined) => string;
  /** Badge/chip style for any stage key. */
  style: (key: string | null | undefined) => SemanticStyle;
}

export function useStageMeta(): StageMeta {
  const { data } = useStages();
  return useMemo(() => {
    const stages = data?.items?.length ? data.items : DEFAULT_STAGES;
    const byKey = new Map(stages.map((s) => [s.key as string, s]));
    const label = (key: string | null | undefined): string => {
      if (!key) return STAGE_LABELS.needs_reply;
      return byKey.get(key)?.label ?? STAGE_LABELS[key as Stage] ?? key;
    };
    const style = (key: string | null | undefined): SemanticStyle => ({
      className: stageColorClass(key, byKey.get(key ?? "")?.color),
      label: label(key),
    });
    return { stages, label, style };
  }, [data]);
}
