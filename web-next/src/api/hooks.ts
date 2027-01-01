import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, qs } from "./client";
import { driveRoute, driveTable, type LatLon } from "@/lib/routing";
import { contactFilterParams } from "@/lib/contactsQuery";
import type {
  ActionResult,
  ActivityFeed,
  AlertsOptinResult,
  AltOption,
  AnalyzeResult,
  ProfileResult,
  BroadcastResult,
  BroadcastSummary,
  ContactFilters,
  DraftItem,
  FavoriteMapList,
  FlightRecorderHealth,
  Invoice,
  LeadDetail,
  LeadList,
  LeadSummary,
  ListList,
  AuctionMapList,
  ListingMapList,
  Listing,
  MessageList,
  PhotoLotList,
  PingResult,
  PollerEvent,
  PollerSettings,
  PollerStatus,
  PrepResult,
  PrepStatus,
  PromptSettings,
  PromptVariant,
  QueueView,
  RuleItem,
  SaleDetail,
  SaleList,
  SandboxDraftRequest,
  SandboxDraftResponse,
  ServiceStatus,
  StageInfo,
  StageList,
  Stats,
} from "./types";

export function useStats() {
  return useQuery({
    queryKey: ["stats"],
    queryFn: () => api.get<Stats>("/stats"),
    refetchInterval: 30_000,
  });
}

// --- Auth ---
// One login for the whole admin: the site's ADMIN_PASSWORD (+TOTP) session
// (bw_session). The Next.js /api/crm proxy checks it and calls the CRM as
// admin. No VA role in this admin.
export function useLogout() {
  return useMutation({
    mutationFn: async () => {
      await fetch("/api/auth/logout", { method: "POST", credentials: "include" });
    },
    onSuccess: () => window.location.assign("/admin/login"),
  });
}

export function useContacts(filters: ContactFilters) {
  return useQuery({
    queryKey: ["contacts", filters],
    queryFn: () =>
      api.get<LeadList>("/contacts" + qs(contactFilterParams(filters))),
    placeholderData: (prev) => prev,
  });
}

export function useContact(id: string | null) {
  return useQuery({
    queryKey: ["contact", id],
    queryFn: () => api.get<LeadDetail>(`/contacts/${id}`),
    enabled: !!id,
  });
}

export function useMessages(id: string | null) {
  return useQuery({
    queryKey: ["messages", id],
    queryFn: () => api.get<MessageList>(`/contacts/${id}/messages`),
    enabled: !!id,
  });
}

export function useInventory(sellableOnly = false) {
  return useQuery({
    queryKey: ["inventory", sellableOnly],
    queryFn: () =>
      api.get<{ items: Listing[]; status_values: string[] }>(
        "/inventory" + qs({ sellable_only: sellableOnly })
      ),
  });
}

export function usePatchListing() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ lotId, patch }: { lotId: string; patch: Record<string, unknown> }) =>
      api.patch<Listing>(`/inventory/${encodeURIComponent(lotId)}`, patch),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["inventory"] });
      // A moved lot has to jump on the map right away, not after the next poll.
      qc.invalidateQueries({ queryKey: ["inventory-map"] });
    },
  });
}

export function useSales() {
  return useQuery({ queryKey: ["sales"], queryFn: () => api.get<SaleList>("/sales") });
}

export function useSale(id: string | null) {
  return useQuery({
    queryKey: ["sale", id],
    queryFn: () => api.get<SaleDetail>(`/sales/${id}`),
    enabled: !!id,
  });
}

export function useInvoiceActions() {
  const qc = useQueryClient();
  const invalidate = (id?: string) => {
    qc.invalidateQueries({ queryKey: ["sales"] });
    if (id) qc.invalidateQueries({ queryKey: ["sale", id] });
  };
  return {
    add: useMutation({
      mutationFn: ({ id, body }: { id: string; body: Record<string, unknown> }) =>
        api.post<Invoice>(`/sales/${id}/invoices`, body),
      onSuccess: (_d, v) => invalidate(v.id),
    }),
    remove: useMutation({
      mutationFn: ({ invoiceId }: { invoiceId: string; id: string }) =>
        api.del<{ ok: boolean }>(`/sales/invoices/${invoiceId}`),
      onSuccess: (_d, v) => invalidate(v.id),
    }),
  };
}

export function useAttachmentActions(saleId: string) {
  const qc = useQueryClient();
  const invalidate = () => qc.invalidateQueries({ queryKey: ["sale", saleId] });
  return {
    upload: useMutation({
      mutationFn: async ({ invoiceId, file }: { invoiceId: string; file: File }) => {
        const form = new FormData();
        form.append("file", file);
        const res = await fetch(`/api/crm/sales/invoices/${invoiceId}/attachments`, {
          method: "POST",
          body: form,
        });
        if (!res.ok) throw new Error(`Upload failed: ${res.status}`);
        return res.json();
      },
      onSuccess: invalidate,
    }),
    remove: useMutation({
      mutationFn: (attachmentId: number) =>
        api.del<{ ok: boolean }>(`/sales/attachments/${attachmentId}`),
      onSuccess: invalidate,
    }),
  };
}

export function attachmentUrl(attachmentId: number): string {
  return `/api/crm/sales/attachments/${attachmentId}`;
}

export function useLists() {
  return useQuery({ queryKey: ["lists"], queryFn: () => api.get<ListList>("/lists") });
}

/** Members of one list / channel. The endpoint returns a bare array. */
export function useListMembers(name: string | null) {
  return useQuery({
    queryKey: ["list-members", name],
    enabled: !!name,
    queryFn: () =>
      api.get<LeadSummary[]>(`/lists/${encodeURIComponent(name!)}/members`),
  });
}

export function useListActions() {
  const qc = useQueryClient();
  const invalidate = () => qc.invalidateQueries({ queryKey: ["lists"] });
  return {
    // `kind` defaults to the classic ad-hoc list; pass "channel" to create a
    // standing subscription group that lots can be broadcast to (BWCRM-69).
    create: useMutation({
      mutationFn: ({
        name,
        kind = "list",
        description = "",
      }: {
        name: string;
        kind?: "list" | "channel";
        description?: string;
      }) => api.post<ListList>("/lists", { name, kind, description }),
      onSuccess: invalidate,
    }),
    remove: useMutation({
      mutationFn: (name: string) => api.del<{ ok: boolean }>(`/lists/${encodeURIComponent(name)}`),
      onSuccess: invalidate,
    }),
  };
}

/**
 * Broadcast a lot to a subscription channel: queues one **pending** draft per
 * member (nothing is sent — they land in Ready to Send for approval) and
 * refreshes the draft queue so the new cards show up immediately.
 */
export function useBroadcast() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      name,
      lot_id,
      resend = false,
    }: {
      name: string;
      lot_id: string;
      resend?: boolean;
    }) =>
      api.post<BroadcastResult>(
        `/lists/${encodeURIComponent(name)}/broadcast`,
        { lot_id, resend }
      ),
    onSuccess: (_d, v) => {
      qc.invalidateQueries({ queryKey: ["drafts"] });
      qc.invalidateQueries({ queryKey: ["stats"] });
      qc.invalidateQueries({ queryKey: ["broadcasts", v.name] });
    },
  });
}

export function useBroadcastHistory(name: string | null) {
  return useQuery({
    queryKey: ["broadcasts", name],
    enabled: !!name,
    queryFn: () =>
      api.get<{ items: BroadcastSummary[] }>(
        `/lists/${encodeURIComponent(name!)}/broadcasts`
      ),
  });
}

export function useListMemberActions() {
  const qc = useQueryClient();
  const invalidate = (name: string, id?: string) => {
    qc.invalidateQueries({ queryKey: ["list-members", name] });
    qc.invalidateQueries({ queryKey: ["lists"] });
    qc.invalidateQueries({ queryKey: ["contacts"] });
    // The 📋 Lists checkmarks read lead.lists off this detail query — without
    // invalidating it the popover shows stale membership until a page reload.
    if (id) qc.invalidateQueries({ queryKey: ["contact", id] });
  };
  // Optimistic: flip lead.lists in the detail cache so the checkmark toggles
  // on tap; the invalidation above reconciles with the server afterwards.
  const patchLists = (id: string | undefined, fn: (lists: string[]) => string[]) => {
    if (!id) return undefined;
    const prev = qc.getQueryData<LeadDetail>(["contact", id]);
    if (prev) qc.setQueryData(["contact", id], { ...prev, lists: fn(prev.lists ?? []) });
    return prev;
  };
  return {
    add: useMutation({
      mutationFn: ({ name, thread_url }: { name: string; thread_url: string; id?: string }) =>
        api.post<{ ok: boolean }>(`/lists/${encodeURIComponent(name)}/members`, { thread_url }),
      onMutate: ({ name, id }) => ({
        prev: patchLists(id, (ls) => (ls.includes(name) ? ls : [...ls, name])),
        id,
      }),
      onError: (_e, _v, ctx) => {
        if (ctx?.id && ctx.prev) qc.setQueryData(["contact", ctx.id], ctx.prev);
      },
      onSuccess: (_d, v) => invalidate(v.name, v.id),
    }),
    remove: useMutation({
      mutationFn: ({ name, id }: { name: string; id: string }) =>
        api.del<{ ok: boolean }>(`/lists/${encodeURIComponent(name)}/members/${id}`),
      onMutate: ({ name, id }) => ({
        prev: patchLists(id, (ls) => ls.filter((l) => l !== name)),
        id,
      }),
      onError: (_e, _v, ctx) => {
        if (ctx?.id && ctx.prev) qc.setQueryData(["contact", ctx.id], ctx.prev);
      },
      onSuccess: (_d, v) => invalidate(v.name, v.id),
    }),
  };
}

/**
 * Bulk operations for the Customers select-mode bar. Each mutation fans the
 * call out per row (the API is per-row) and invalidates once at the end.
 */
export function useBulkLeadActions() {
  const qc = useQueryClient();
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["contacts"] });
    qc.invalidateQueries({ queryKey: ["lists"] });
    qc.invalidateQueries({ queryKey: ["list-members"] });
    qc.invalidateQueries({ queryKey: ["stats"] });
  };
  return {
    addToList: useMutation({
      mutationFn: async ({
        name,
        threadUrls,
      }: {
        name: string;
        threadUrls: string[];
      }) => {
        await Promise.all(
          threadUrls.map((t) =>
            api.post<{ ok: boolean }>(
              `/lists/${encodeURIComponent(name)}/members`,
              { thread_url: t }
            )
          )
        );
      },
      onSuccess: invalidate,
    }),
    removeFromList: useMutation({
      mutationFn: async ({ name, ids }: { name: string; ids: string[] }) => {
        await Promise.all(
          ids.map((id) =>
            api.del<{ ok: boolean }>(
              `/lists/${encodeURIComponent(name)}/members/${id}`
            )
          )
        );
      },
      onSuccess: invalidate,
    }),
    patch: useMutation({
      mutationFn: async ({
        ids,
        patch,
      }: {
        ids: string[];
        patch: Record<string, unknown>;
      }) => {
        await Promise.all(
          ids.map((id) => api.patch<LeadDetail>(`/contacts/${id}`, patch))
        );
      },
      onSuccess: invalidate,
    }),
  };
}

/** Buyers for the map — ⭐ favorites by default, or the members of the given lists. */
export function useBuyersMap(lists: string[] = []) {
  return useQuery({
    queryKey: ["favorites-map", lists],
    queryFn: () => api.get<FavoriteMapList>("/favorites/map" + qs({ list: lists })),
    refetchInterval: 60_000,
  });
}

/** Our chair lots for the map — sellable ones by default, or every lot. Live: re-polls each minute. */
export function useInventoryMap(sellableOnly = true) {
  return useQuery({
    queryKey: ["inventory-map", sellableOnly],
    queryFn: () =>
      api.get<ListingMapList>(
        "/inventory/map" + qs({ sellable_only: sellableOnly ? undefined : "false" })
      ),
    refetchInterval: 60_000,
  });
}

/**
 * Driving distance + time from one origin to many points (OSRM `table`).
 * Keyed on the rounded coordinates so a re-render with the same pins costs
 * nothing; a road-network answer doesn't change, so it's cached for an hour.
 */
export function useDriveTable(origin: LatLon | null, points: LatLon[]) {
  const key = origin
    ? [origin, ...points].map((p) => `${p.lat.toFixed(4)},${p.lon.toFixed(4)}`).join(";")
    : "";
  return useQuery({
    queryKey: ["drive-table", key],
    queryFn: () => driveTable(origin!, points),
    enabled: !!origin && points.length > 0,
    staleTime: 60 * 60_000,
    gcTime: 60 * 60_000,
    retry: 1,
  });
}

/** One drawn driving route origin → dest (OSRM `route`). */
export function useDriveRoute(origin: LatLon | null, dest: LatLon | null) {
  const key = origin && dest ? `${origin.lat},${origin.lon}>${dest.lat},${dest.lon}` : "";
  return useQuery({
    queryKey: ["drive-route", key],
    queryFn: () => driveRoute(origin!, dest!),
    enabled: !!origin && !!dest,
    staleTime: 60 * 60_000,
    retry: 1,
  });
}

/** ⭐ favorite GovDeals auctions for the map — live ones by default. */
export function useAuctionsMap(includeEnded = false) {
  return useQuery({
    queryKey: ["auctions-map", includeEnded],
    queryFn: () =>
      api.get<AuctionMapList>(
        "/auctions/map" + qs({ include_ended: includeEnded ? "true" : undefined })
      ),
    refetchInterval: 60_000,
  });
}

// Scope the draft queue by when the reply was *staged* (drafts.drafted_at).
// Drafts-only, so it lives outside ContactFilters. ISO YYYY-MM-DD dates.
export type DraftedRange = { drafted_from?: string; drafted_to?: string };

export function useDrafts(
  status = "pending",
  filters?: ContactFilters,
  drafted?: DraftedRange
) {
  // The drafts endpoint accepts the same contact-filter params as /api/contacts
  // (extra keys like sort/order are ignored server-side), so Inbox / Ready to
  // Send reuse the Customers-page filter UI verbatim.
  const params = {
    status,
    ...(filters ? contactFilterParams(filters) : {}),
    ...(drafted?.drafted_from ? { drafted_from: drafted.drafted_from } : {}),
    ...(drafted?.drafted_to ? { drafted_to: drafted.drafted_to } : {}),
  } as Record<string, unknown>;
  return useQuery({
    queryKey: ["drafts", status, filters ?? null, drafted ?? null],
    queryFn: () => api.get<{ items: DraftItem[] }>(`/drafts${qs(params)}`),
    refetchInterval: 30_000,
    // Keep the current cards on screen while a filter change refetches,
    // instead of blanking the page back to the loading state.
    placeholderData: (prev) => prev,
  });
}

export function usePatchContact() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Record<string, unknown> }) =>
      api.patch<LeadDetail>(`/contacts/${id}`, patch),
    // Optimistic: flip the toggle in the cache immediately (detail pane AND
    // any visible lead lists), roll back on error. The server response then
    // reconciles in onSuccess — no full-refetch wait for a ⭐/👁 tap.
    onMutate: async ({ id, patch }) => {
      await qc.cancelQueries({ queryKey: ["contact", id] });
      const prevDetail = qc.getQueryData<LeadDetail>(["contact", id]);
      if (prevDetail) qc.setQueryData(["contact", id], { ...prevDetail, ...patch });
      const prevLists = qc.getQueriesData<LeadList>({ queryKey: ["contacts"] });
      prevLists.forEach(([key, data]) => {
        if (!data) return;
        qc.setQueryData(key, {
          ...data,
          items: data.items.map((l) => (l.id === id ? { ...l, ...patch } : l)),
        });
      });
      return { prevDetail, prevLists };
    },
    onError: (_e, { id }, ctx) => {
      if (ctx?.prevDetail) qc.setQueryData(["contact", id], ctx.prevDetail);
      ctx?.prevLists?.forEach(([key, data]) => data && qc.setQueryData(key, data));
    },
    onSuccess: (data) => {
      qc.setQueryData(["contact", data.id], data);
      qc.invalidateQueries({ queryKey: ["contacts"] });
      qc.invalidateQueries({ queryKey: ["stats"] });
    },
  });
}

export function useSend() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, text }: { id: string; text: string }) =>
      api.post<ActionResult>(`/contacts/${id}/messages/send`, { text }),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ["messages", vars.id] });
    },
  });
}

export function usePhotoLots() {
  return useQuery({
    queryKey: ["photo-lots"],
    queryFn: () => api.get<PhotoLotList>("/photo-lots"),
    staleTime: 5 * 60_000,
  });
}

export function useSendPhotos() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, lot_id, text }: { id: string; lot_id: string; text?: string }) =>
      api.post<ActionResult>(`/contacts/${id}/messages/send-photos`, { lot_id, text: text ?? "" }),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ["messages", vars.id] });
    },
  });
}

/** Composer "Add to alerts" (BWCRM-26): subscribe the buyer + queue the
 * pending opt-in confirmation draft (never auto-sent). `park` also moves the
 * lead to Parked with an await_hub/await_restock tag. */
export function useAlertsOptin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      email,
      phone,
      park,
      park_tag,
    }: {
      id: string;
      email?: string;
      phone?: string;
      park?: boolean;
      park_tag?: string;
    }) =>
      api.post<AlertsOptinResult>(`/contacts/${id}/alerts/optin`, {
        email: email || null,
        phone: phone || null,
        park: park ?? false,
        park_tag: park_tag || null,
      }),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ["contact", vars.id] });
      qc.invalidateQueries({ queryKey: ["contacts"] });
      qc.invalidateQueries({ queryKey: ["drafts"] });
    },
  });
}

export function useSuggest() {
  return useMutation({
    mutationFn: ({ id, intent_hint }: { id: string; intent_hint?: string }) =>
      api.post<{ draft: string; error: string | null }>(`/contacts/${id}/suggest`, {
        intent_hint: intent_hint || "",
      }),
  });
}

export function useRefreshThread() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      api.post<{
        ok: boolean;
        msg_count: number;
        inserted: number;
        error: string | null;
        queued?: boolean;
        detail?: string | null;
      }>(`/contacts/${id}/refresh`),
    onSuccess: (_d, id) => qc.invalidateQueries({ queryKey: ["messages", id] }),
  });
}

// Re-scrape this thread for a fresh transcript, then run the LLM analyzer and
// persist the refreshed score/tier/quantity/location/summary. Invalidates the
// contact, its messages, the list, and stats so every surface reflects it.
export function useAnalyzeThread() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.post<AnalyzeResult>(`/contacts/${id}/analyze`),
    onSuccess: (_d, id) => {
      qc.invalidateQueries({ queryKey: ["messages", id] });
      qc.invalidateQueries({ queryKey: ["contact", id] });
      qc.invalidateQueries({ queryKey: ["contacts"] });
      qc.invalidateQueries({ queryKey: ["stats"] });
    },
  });
}

// Find + save the buyer's personal Facebook profile link (read-only members-pane
// walk in the local browser; nothing is sent). Refreshes the contact so the
// header's Profile button flips from "Find profile" to open/copy.
export function useResolveProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.post<ProfileResult>(`/contacts/${id}/resolve-profile`),
    onSuccess: (_d, id) => {
      qc.invalidateQueries({ queryKey: ["contact", id] });
      qc.invalidateQueries({ queryKey: ["contacts"] });
    },
  });
}

export function useDraftAction() {
  const qc = useQueryClient();
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["drafts"] });
    qc.invalidateQueries({ queryKey: ["stats"] });
  };
  return {
    approve: useMutation({
      // `force` overrides the "you've already replied since this was written"
      // refusal (BWCRM-68 lever #1) — the operator can still insist.
      mutationFn: ({
        id,
        text,
        force,
      }: {
        id: string;
        text?: string;
        force?: boolean;
      }) => api.post<ActionResult>(`/drafts/${id}/approve`, { text, force }),
      onSuccess: invalidate,
    }),
    dismiss: useMutation({
      mutationFn: (id: string) => api.post<DraftItem>(`/drafts/${id}/dismiss`),
      onSuccess: invalidate,
    }),
    edit: useMutation({
      mutationFn: ({ id, text }: { id: string; text: string }) =>
        api.patch<DraftItem>(`/drafts/${id}`, { text }),
      onSuccess: invalidate,
    }),
  };
}

export function useRedraft() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      prompt,
      model,
      save_prompt,
    }: {
      id: string;
      prompt?: string;
      model?: string;
      save_prompt?: boolean;
    }) => api.post<DraftItem>(`/drafts/${id}/redraft`, { prompt, model, save_prompt }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["drafts"] }),
  });
}

export function useRedraftOpus() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.post<DraftItem>(`/drafts/${id}/redraft-opus`, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["drafts"] }),
  });
}

// Lots the operator can pick as the alternative chair on a draft (owned +
// incoming), each with its on-disk photo count for the 📎 badge.
export function useAltOptions() {
  return useQuery({
    queryKey: ["alt-options"],
    queryFn: () => api.get<{ items: AltOption[] }>("/drafts/alt-options"),
    staleTime: 5 * 60_000,
  });
}

// Draft a short, plain-voice "would these interest you?" message for a specific
// alternative lot, grounded in the live conversation. Returns text only — the
// operator reviews it in the composer before any photo send. Never sends.
export function useAltPhotoIntro() {
  return useMutation({
    mutationFn: ({ id, lot_id }: { id: string; lot_id: string }) =>
      api.post<{ text: string; error?: string | null }>(`/drafts/${id}/photo-intro`, { lot_id }),
  });
}

// Override the recommended lot: re-drafts the text for that lot and stashes its
// photo paths so they attach on the next send.
export function useSetAltLot() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, alt_lot_id }: { id: string; alt_lot_id: string }) =>
      api.post<DraftItem>(`/drafts/${id}/alt-lot`, { alt_lot_id }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["drafts"] }),
  });
}

// --- prep scraper ---
export function usePrepStatus(enabled = true) {
  return useQuery({
    queryKey: ["prep-status"],
    queryFn: () => api.get<PrepStatus>("/prep/status"),
    refetchInterval: (q) => (q.state.data?.running ? 2_000 : false),
    enabled,
  });
}

export function usePrep() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { mode: "recent" | "unanswered"; limit?: number; with_opus?: boolean }) =>
      api.post<PrepResult>("/prep/run", body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["drafts"] });
      qc.invalidateQueries({ queryKey: ["prep-status"] });
      qc.invalidateQueries({ queryKey: ["stats"] });
    },
  });
}

// --- prompt editor (testing) ---
export function usePrompt() {
  return useQuery({ queryKey: ["prompt"], queryFn: () => api.get<PromptSettings>("/prompt") });
}

export function usePromptActions() {
  const qc = useQueryClient();
  const invalidate = (data: PromptSettings) => qc.setQueryData(["prompt"], data);
  return {
    save: useMutation({
      mutationFn: (body: { draft_system_prompt?: string; draft_model?: string }) =>
        api.put<PromptSettings>("/prompt", body),
      onSuccess: invalidate,
    }),
    reset: useMutation({
      mutationFn: () => api.post<PromptSettings>("/prompt/reset"),
      onSuccess: invalidate,
    }),
  };
}

// --- poller control ---
export function usePollerStatus() {
  return useQuery({
    queryKey: ["poller", "status"],
    queryFn: () => api.get<PollerStatus>("/poller/status"),
    refetchInterval: 5_000,
  });
}

export function usePollerServices() {
  return useQuery({
    queryKey: ["poller", "services"],
    queryFn: () => api.get<ServiceStatus[]>("/poller/services"),
    refetchInterval: 10_000,
  });
}

/** Flight recorder health strip (BWCRM-49). Returns enabled=false when the
 *  poll_runs migration isn't applied; the UI degrades gracefully. */
export function usePollerHealth() {
  return useQuery({
    queryKey: ["poller", "health"],
    queryFn: () => api.get<FlightRecorderHealth>("/poller/health"),
    refetchInterval: 30_000,
  });
}

/** Poller event log, one page at a time (offset paging). Auto-refreshes only
 *  on page 0 so deeper pages don't shift underfoot; keeps the previous page's
 *  rows visible during a page flip. */
export function usePollerEvents(page = 0, pageSize = 50) {
  const offset = page * pageSize;
  return useQuery({
    queryKey: ["poller", "events", page, pageSize],
    queryFn: () =>
      api.get<PollerEvent[]>(`/poller/events?limit=${pageSize}&offset=${offset}`),
    placeholderData: keepPreviousData,
    refetchInterval: page === 0 ? 5_000 : false,
  });
}

/** Interactive admin-hub activity feed: type/text filters + offset paging
 *  (server returns has_more for the Next button). Auto-refreshes only on
 *  page 0; keeps the previous page visible while the next one loads. */
export function usePollerActivityFeed(
  days: number,
  types: string[],
  q: string,
  page = 0,
  pageSize = 50
) {
  const offset = page * pageSize;
  return useQuery({
    queryKey: ["poller", "activity", days, types, q, page, pageSize],
    queryFn: () =>
      api.get<ActivityFeed>(
        "/poller/activity" +
          qs({
            limit: pageSize,
            days,
            offset,
            types: types.length ? types.join(",") : undefined,
            q: q || undefined,
          })
      ),
    placeholderData: keepPreviousData,
    refetchInterval: page === 0 ? 10_000 : false,
  });
}

/** poller_commands queue + pending-draft count for the Activity page's Queue
 *  tab. Refetches on the poller-list cadence so it stays live. */
export function useQueueView() {
  return useQuery({
    queryKey: ["poller-queue"],
    queryFn: () => api.get<QueueView>("/poller/queue"),
    refetchInterval: 10_000,
  });
}

export function usePatchPollerSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: Partial<PollerSettings>) =>
      api.patch<PollerSettings>("/poller/settings", patch),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["poller"] }),
  });
}

export function useSetPaused() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (paused: boolean) =>
      api.post<PollerSettings>(paused ? "/poller/pause" : "/poller/resume"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["poller"] }),
  });
}

export function usePollerPing() {
  return useMutation({
    mutationFn: async (): Promise<PingResult> => {
      const started = await api.post<PingResult>("/poller/ping");
      // Poll for the pong up to ~10s.
      for (let i = 0; i < 20; i++) {
        const r = await api.get<PingResult>(`/poller/ping/${started.id}`);
        if (r.status === "done" || r.status === "failed") return r;
        await new Promise((res) => setTimeout(res, 500));
      }
      return started;
    },
  });
}

export function usePollerPollNow() {
  return useMutation({
    mutationFn: () => api.post<PingResult>("/poller/poll-now"),
  });
}

/** Redeploy-restart the Pi poller (BWCRM-46). Enqueues the `restart` command;
 *  the poller marks it done then exits non-zero, systemd revives it ~30s later
 *  and ExecStartPre `git pull` pulls the latest code. Returns the queued
 *  command (id + status) so the caller can surface its progress via the queue.
 *  Invalidates poller queries so the status card starts tracking the dip. */
export function useRestartPoller() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<PingResult>("/poller/restart"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["poller"] }),
  });
}

/** Poll a queued command's status (pending → running → done) via the command
 *  queue. Used to surface a restart's progress; `enabled` gates it to an id. */
export function useCommandStatus(cmdId: string | null) {
  return useQuery({
    queryKey: ["poller", "command", cmdId],
    queryFn: () => api.get<PingResult>(`/poller/commands/${cmdId}`),
    enabled: !!cmdId,
    refetchInterval: 3_000,
  });
}

// ---------------------------------------------------------------------------
// Pipeline stage labels (BWCRM-37) — display layer over the immutable FSM.

export function useStages() {
  return useQuery({
    queryKey: ["stages"],
    queryFn: () => api.get<StageList>("/stages"),
    staleTime: 60_000,
  });
}

export function useStageActions() {
  const qc = useQueryClient();
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["stages"] });
    // Stage labels render on boards/badges fed by contacts + stats caches.
    qc.invalidateQueries({ queryKey: ["contacts"] });
    qc.invalidateQueries({ queryKey: ["stats"] });
  };
  return {
    create: useMutation({
      mutationFn: (body: { label: string; color?: string | null }) =>
        api.post<StageInfo>("/stages", body),
      onSuccess: invalidate,
    }),
    update: useMutation({
      mutationFn: ({
        key,
        patch,
      }: {
        key: string;
        patch: { label?: string; color?: string | null; sort_order?: number };
      }) => api.patch<StageInfo>(`/stages/${encodeURIComponent(key)}`, patch),
      onSuccess: invalidate,
    }),
    remove: useMutation({
      mutationFn: (key: string) =>
        api.del<{ ok: boolean }>(`/stages/${encodeURIComponent(key)}`),
      onSuccess: invalidate,
    }),
    reorder: useMutation({
      mutationFn: (keys: string[]) =>
        api.post<StageList>("/stages/reorder", { keys }),
      onSuccess: invalidate,
    }),
  };
}

// ---- operator rules + prompt sandbox (BWCRM-44) ----
export function useRules() {
  return useQuery({
    queryKey: ["rules"],
    queryFn: () => api.get<{ items: RuleItem[] }>("/rules"),
  });
}

export function useCreateRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { text: string; scope: string }) =>
      api.post<RuleItem>("/rules", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["rules"] }),
  });
}

export function usePatchRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...patch }: { id: string; text?: string; scope?: string; enabled?: boolean }) =>
      api.patch<RuleItem>(`/rules/${id}`, patch),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["rules"] }),
  });
}

export function useDeleteRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.del<{ ok: boolean }>(`/rules/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["rules"] }),
  });
}

export function useSandboxDraft() {
  return useMutation({
    mutationFn: (body: SandboxDraftRequest) =>
      api.post<SandboxDraftResponse>("/sandbox/draft", body),
  });
}

export function usePromptVariants() {
  return useQuery({
    queryKey: ["sandbox-prompts"],
    queryFn: () => api.get<{ items: PromptVariant[] }>("/sandbox/prompts"),
  });
}

export function useSavePromptVariant() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: PromptVariant) => api.post<PromptVariant>("/sandbox/prompts", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sandbox-prompts"] }),
  });
}
