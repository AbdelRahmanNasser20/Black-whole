import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { tierStyle } from "@/lib/colors";
import { useStageMeta } from "@/lib/stages";
import type { Tier } from "@/api/types";

/** Lead-quality tier chip (hot/warm/cold/dead). */
export function TierBadge({
  tier,
  className,
}: {
  tier: Tier | null | undefined;
  className?: string;
}) {
  const s = tierStyle(tier);
  return (
    <Badge variant="soft" className={cn(s.className, className)}>
      {s.label}
    </Badge>
  );
}

/** Pipeline-stage chip (deal progression). Label/color come from the editable
 * stage_labels mapping (BWCRM-37), falling back to the code defaults. */
export function StageBadge({
  stage,
  className,
}: {
  stage: string | null | undefined;
  className?: string;
}) {
  const { style } = useStageMeta();
  const s = style(stage);
  return (
    <Badge variant="soft" className={cn(s.className, className)}>
      {s.label}
    </Badge>
  );
}

/** Source-channel chip — only renders for non-Facebook buyers (eBay today),
 *  so a Facebook-only list stays as it was. */
export function PlatformBadge({
  platform,
  className,
}: {
  platform: string | null | undefined;
  className?: string;
}) {
  if (platform !== "ebay") return null;
  return (
    <Badge
      variant="soft"
      title="eBay buyer — reply on eBay (ebay-messages skill), it syncs back here"
      className={cn(
        "border border-sky-300 bg-sky-50 text-sky-800 dark:border-sky-500/50 dark:bg-sky-950/50 dark:text-sky-200",
        className
      )}
    >
      eBay
    </Badge>
  );
}
