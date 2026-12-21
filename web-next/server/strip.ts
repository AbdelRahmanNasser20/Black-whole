/**
 * Defence in depth: `inventory.storage_note` holds gate / entry / dock codes
 * and must never reach a browser (workspace CLAUDE.md, lot address rule). The
 * CRM API should never return it; this strips any `storage_note` key at any
 * depth from JSON the /api/crm proxy forwards, in case one ever does.
 */
export const FORBIDDEN_KEYS: ReadonlySet<string> = new Set(["storage_note"]);

export function stripForbidden(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stripForbidden);
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      if (FORBIDDEN_KEYS.has(k.toLowerCase())) continue;
      out[k] = stripForbidden(v);
    }
    return out;
  }
  return value;
}
