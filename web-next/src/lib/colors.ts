// Central semantic CRM colors. The single source of truth for tier / stage /
// status accents so every page (Badges, chips, charts) stays consistent.
// Expressed as Tailwind class strings (with dark: variants) rather than inline
// hex, so they participate in dark mode and the design system.

import type { Stage, Tier } from "../api/types";
import { STAGE_LABELS } from "../api/types";

export interface SemanticStyle {
  /** Tailwind classes for a soft badge (bg + text + ring). */
  className: string;
  /** Display label, may include an emoji accent. */
  label: string;
}

export const TIER_STYLES: Record<Tier, SemanticStyle> = {
  hot: {
    className:
      "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300",
    label: "🔥 Hot",
  },
  warm: {
    className:
      "bg-orange-100 text-orange-700 dark:bg-orange-950 dark:text-orange-300",
    label: "♨ Warm",
  },
  cold: {
    className:
      "bg-blue-100 text-blue-700 dark:bg-blue-950 dark:text-blue-300",
    label: "❄ Cold",
  },
  dead: {
    className:
      "bg-gray-200 text-gray-600 dark:bg-gray-800 dark:text-gray-400",
    label: "💀 Dead",
  },
};

const TIER_UNTIERED: SemanticStyle = {
  className: "bg-muted text-muted-foreground",
  label: "—",
};

export function tierStyle(tier: Tier | null | undefined): SemanticStyle {
  return tier ? TIER_STYLES[tier] ?? TIER_UNTIERED : TIER_UNTIERED;
}

export const STAGE_STYLES: Record<Stage, SemanticStyle> = {
  needs_reply: {
    className: "bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300",
    label: STAGE_LABELS.needs_reply,
  },
  qualifying: {
    className:
      "bg-indigo-100 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300",
    label: STAGE_LABELS.qualifying,
  },
  routing: {
    className:
      "bg-violet-100 text-violet-700 dark:bg-violet-950 dark:text-violet-300",
    label: STAGE_LABELS.routing,
  },
  closing: {
    className:
      "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
    label: STAGE_LABELS.closing,
  },
  parked: {
    className: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
    label: STAGE_LABELS.parked,
  },
  won: {
    className:
      "bg-green-100 text-green-700 dark:bg-green-950 dark:text-green-300",
    label: STAGE_LABELS.won,
  },
  lost: {
    className: "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300",
    label: STAGE_LABELS.lost,
  },
};

export function stageStyle(stage: string | null | undefined): SemanticStyle {
  const s = (stage ?? "needs_reply") as Stage;
  return STAGE_STYLES[s] ?? STAGE_STYLES.needs_reply;
}

// Editable-stage color palette (BWCRM-37). The stage editor stores one of
// these names in stage_labels.color; NULL keeps the code-default accent above
// (built-ins) or the neutral chip (custom stages).
export const STAGE_COLOR_CLASSES: Record<string, string> = {
  rose: "bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300",
  red: "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300",
  orange: "bg-orange-100 text-orange-700 dark:bg-orange-950 dark:text-orange-300",
  amber: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
  green: "bg-green-100 text-green-700 dark:bg-green-950 dark:text-green-300",
  teal: "bg-teal-100 text-teal-700 dark:bg-teal-950 dark:text-teal-300",
  blue: "bg-blue-100 text-blue-700 dark:bg-blue-950 dark:text-blue-300",
  indigo: "bg-indigo-100 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300",
  violet: "bg-violet-100 text-violet-700 dark:bg-violet-950 dark:text-violet-300",
  slate: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
};

export const STAGE_NEUTRAL_CLASS = "bg-muted text-muted-foreground";

/** Chip classes for an editable stage: named palette color, else code default
 * (built-ins), else the neutral chip (custom stages without a color). */
export function stageColorClass(
  stage: string | null | undefined,
  color: string | null | undefined
): string {
  if (color && STAGE_COLOR_CLASSES[color]) return STAGE_COLOR_CLASSES[color];
  const builtin = STAGE_STYLES[(stage ?? "") as Stage];
  return builtin ? builtin.className : STAGE_NEUTRAL_CLASS;
}

// Tag chips reuse one muted style; a few tags get a semantic accent.
export const TAG_STYLE_DEFAULT =
  "bg-muted text-muted-foreground";
export const TAG_STYLES: Record<string, string> = {
  high_volume:
    "bg-orange-100 text-orange-700 dark:bg-orange-950 dark:text-orange-300",
  bulk_export: "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300",
  repeat_buyer:
    "bg-green-100 text-green-700 dark:bg-green-950 dark:text-green-300",
  rental: "bg-gray-200 text-gray-500 dark:bg-gray-800 dark:text-gray-400",
};

export function tagClass(tag: string): string {
  return TAG_STYLES[tag] ?? TAG_STYLE_DEFAULT;
}
