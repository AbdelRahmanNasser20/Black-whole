import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { DraftAudit } from "@/api/types";

/** Shared draft self-audit badge (BWCRM-42): green/amber/red verdict chip with
 *  the failing/warning checks + LLM critique on expand. Renders nothing when
 *  the draft has no audit (pre-migration rows, older drafts). Used by the
 *  Ready-to-Send SequenceCard and the Sandbox result columns. */

const VERDICT_CLASSES: Record<string, string> = {
  pass: "bg-green-100 text-green-700 dark:bg-green-950 dark:text-green-300",
  warn: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
  fail: "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300",
};

const VERDICT_ICONS: Record<string, string> = {
  pass: "✓",
  warn: "⚠",
  fail: "✗",
};

export function AuditBadge({
  audit,
  className,
}: {
  audit: DraftAudit | null | undefined;
  className?: string;
}) {
  if (!audit?.verdict) return null;
  const issues = (audit.checks ?? []).filter((c) => c.level !== "pass");
  const chip = (
    <Badge
      variant="soft"
      className={cn(
        "text-[10px]",
        VERDICT_CLASSES[audit.verdict] ?? VERDICT_CLASSES.pass,
        className
      )}
    >
      {VERDICT_ICONS[audit.verdict] ?? "•"} audit {audit.verdict}
      {issues.length > 0 && ` · ${issues.length}`}
    </Badge>
  );

  if (issues.length === 0 && !audit.critique) {
    return <span title="Self-audit passed every check">{chip}</span>;
  }

  return (
    <details className="inline-block align-middle text-xs">
      <summary
        className="cursor-pointer list-none [&::-webkit-details-marker]:hidden"
        title="Show audit findings"
      >
        {chip}
      </summary>
      <ul className="mt-1 max-w-prose space-y-0.5 rounded bg-muted/50 p-2 text-left">
        {issues.map((c) => (
          <li key={c.id}>
            <span className="font-semibold">
              {c.level === "fail" ? "✗" : "⚠"} {c.id}
            </span>
            {c.detail ? ` — ${c.detail}` : ""}
          </li>
        ))}
        {audit.critique && (
          <li className="text-muted-foreground">critique: {audit.critique}</li>
        )}
      </ul>
    </details>
  );
}
