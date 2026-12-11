// Types mirror the FastAPI pydantic models (api/schemas/*).

export type Tier = "hot" | "warm" | "cold" | "dead";

// v3 (BWCRM-24): the lifecycle FSM from docs/pipeline-state-machine.md.
export type Stage =
  | "needs_reply"
  | "qualifying"
  | "routing"
  | "closing"
  | "parked"
  | "won"
  | "lost";

export const STAGES: Stage[] = [
  "needs_reply",
  "qualifying",
  "routing",
  "closing",
  "parked",
  "won",
  "lost",
];

// Code-default display names. The live labels come from GET /api/stages
// (stage_labels table, BWCRM-37) via useStageMeta(); this map is the fallback
// when the API/DB has no override (or is unreachable).
export const STAGE_LABELS: Record<Stage, string> = {
  needs_reply: "Needs Reply",
  qualifying: "Qualifying",
  routing: "Routing",
  closing: "Closing",
  parked: "Parked",
  won: "Won",
  lost: "Lost",
};

// A pipeline_stage value: a built-in FSM key or a custom display-only bucket
// (`custom_<slug>`). FSM keys/transitions stay immutable in code — customs
// are manual buckets automation never targets.
export type StageKey = Stage | (string & {});

/** One row of GET /api/stages — display metadata for a pipeline stage. */
export interface StageInfo {
  key: StageKey;
  label: string;
  color: string | null;
  sort_order: number;
  is_custom: boolean;
}

export interface StageList {
  items: StageInfo[];
}

// Closed tag vocabulary (who the buyer is — enduring, powers re-engagement).
export type ContactTag =
  | "high_volume"
  | "bulk_export"
  | "repeat_buyer"
  | "local_small_order"
  | "out_of_area"
  | "await_hub"
  | "await_restock"
  | "future_maybe"
  | "referral"
  | "donation_seeker"
  | "rental";

export const CONTACT_TAGS: ContactTag[] = [
  "high_volume",
  "bulk_export",
  "repeat_buyer",
  "local_small_order",
  "out_of_area",
  "await_hub",
  "await_restock",
  "future_maybe",
  "referral",
  "donation_seeker",
  "rental",
];

export const TAG_LABELS: Record<ContactTag, string> = {
  high_volume: "High volume",
  bulk_export: "Bulk export",
  repeat_buyer: "Repeat buyer",
  local_small_order: "Local small order",
  out_of_area: "Out of area",
  await_hub: "Await hub",
  await_restock: "Await restock",
  future_maybe: "Future maybe",
  referral: "Referral",
  donation_seeker: "Donation seeker",
  rental: "Rental",
};

export interface LeadSummary {
  id: string;
  thread_url: string;
  buyer_name: string | null;
  buyer_handle: string | null;
  platform: string | null;
  tier: Tier | null;
  score: number | null;
  quantity: number | null;
  city: string | null;
  state: string | null;
  zip: string | null;
  last_msg_at: string | null;
  is_favorite: boolean;
  is_watchlist: boolean;
  is_hidden: boolean;
  is_sold_to: boolean;
  is_unserious: boolean;
  pipeline_stage: StageKey;
  tags: string[];
  lost_reason: string | null;
  quote_owed: boolean;
  awaiting_reply: boolean;
  has_pending_draft: boolean;
  summary: string | null;
  listing_lot_id: string | null;
  listing_title: string | null;
  listing_photo: string | null;
  listing_url: string | null;
  lists: string[];
  /** BWCRM-69 personal-account outreach (023_contacts_personal_outreach.sql). */
  personal_thread_url?: string | null;
  last_outreach_at?: string | null;
  outreach_channel?: "marketplace" | "personal" | null;
  /** BWCRM-69 buyer's personal Facebook profile link (024_contacts_fb_profile_url.sql). */
  fb_profile_url?: string | null;
  fb_profile_checked_at?: string | null;
}

/** POST /contacts/{id}/resolve-profile */
export interface ProfileResult {
  ok: boolean;
  profile_url?: string | null;
  buyer_name?: string | null;
  error?: string | null;
  detail?: string | null;
}

/** black-whole.com alerts-list status for a contact (BWCRM-26). */
export interface AlertsStatus {
  registered: boolean;
  subscriber_id: number | null;
  source: string | null;
  status: string | null;
  chair_type: string | null;
  quantity_wanted: number | null;
  created_at: string | null;
  last_blast_at: string | null;
  last_blast_lot_id: string | null;
  last_blast_status: string | null;
}

export interface AlertsOptinResult {
  ok: boolean;
  created: boolean;
  subscriber_id: number | null;
  draft_status: string | null;
  needs_seller: boolean;
  parked: boolean;
  error: string | null;
}

export interface LeadDetail extends LeadSummary {
  lat: number | null;
  lon: number | null;
  red_flags: unknown;
  notes: string | null;
  phone: string | null;
  email: string | null;
  enrichment_status: string | null;
  first_seen_at: string | null;
  message_count: number;
  alerts: AlertsStatus | null;
}

export interface LeadList {
  items: LeadSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface Message {
  id: number;
  thread_url: string;
  ts: string | null;
  sender: "buyer" | "seller" | "bot" | string;
  body: string;
}

export interface MessageList {
  items: Message[];
  has_more: boolean;
}

export interface RoutingInfo {
  reason: string | null;
  buyer_state: string | null;
  alt_lot_id: string | null;
  availability: "in_stock" | "incoming" | string | null;
  miles: number | null;
  model_used: string | null;
}

export type AuditVerdict = "pass" | "warn" | "fail";

/** One deterministic or LLM check from the draft self-audit (BWCRM-42). */
export interface AuditCheck {
  id: string;
  level: AuditVerdict;
  detail: string;
}

/** The draft self-audit result surfaced at review time. */
export interface DraftAudit {
  verdict: AuditVerdict;
  checks: AuditCheck[];
  critique: string | null;
  audited_at: string | null;
}

/** The structured "why" the bot wrote/sent what it did. `audit` is the
 *  BWCRM-42 self-audit; the rest predate it. */
export interface DraftDecision {
  source?: "canned_rule" | "llm";
  rule_id?: string;
  explanation?: string;
  auto_send?: boolean;
  blocked_by?: string[];
  audit?: DraftAudit;
}

export interface DraftItem {
  id: string;
  thread_url: string;
  draft: string;
  drafted_at: string | null;
  trigger: string | null;
  rule_id: string | null;
  status: string;
  needs_seller: boolean;
  last_buyer_msg_ts: string | null;
  redact_dropped: unknown;
  sent_at: string | null;
  opus_draft: string | null;
  opus_drafted_at: string | null;
  // BWCRM-42 draft observability (all nullable — null until migration 012 +
  // staged SQL are applied to the DB).
  llm_reasoning: string | null;
  decision: DraftDecision | null;
  opus_reasoning: string | null;
  opus_audit: DraftAudit | null;
  buyer_name: string | null;
  summary: string | null;
  tier: Tier | null;
  score: number | null;
  listing_title: string | null;
  listing_photo: string | null;
  // Sequencing extras
  ladder_step: string | null;
  awaiting_reply: boolean;
  // Attached alternative chair + persisted route
  alt_listing_lot_id: string | null;
  alt_listing_title: string | null;
  alt_listing_photo: string | null;
  alt_city: string | null;
  alt_state: string | null;
  alt_units: number | null;
  alt_url: string | null;
  route: RoutingInfo | null;
  // How many of the alt lot's photos attach on send (0 = none).
  alt_photo_count: number;
}

export interface AltOption {
  lot_id: string;
  title: string | null;
  city: string | null;
  state: string | null;
  units_left: number | null;
  availability: "in_stock" | "incoming" | string;
  photo_count: number;
}

export interface PhotoLot {
  lot_id: string;
  title: string;
  label: string;
  photo_count: number;
}

export interface PhotoLotList {
  items: PhotoLot[];
}

export interface ListingMapItem {
  lot_id: string;
  title: string;
  city: string | null;
  state: string | null;
  zip: string | null;
  quantity: number | null;
  status: string | null;
  lat: number | null;
  lon: number | null;
  precision: string | null;
}

/** A ⭐ favorite GovDeals lot (a lot we might BUY) plotted on the map. */
export interface AuctionMapItem {
  asset_id: string;
  title: string;
  link: string | null;
  quantity: number | null;
  location: string | null;
  city: string | null;
  state: string | null;
  zip: string | null;
  lat: number | null;
  lon: number | null;
  precision: string | null;
  image_url: string | null;
  ends_at: string | null;
  hours_left: number | null;
  ended: boolean;
  current_bid: number | null;
  bid_count: number | null;
  deal_status: string | null;
  category: string | null;
  seller: string | null;
  starred_at: string | null;
  notes: string | null;
}

export interface AuctionMapList {
  items: AuctionMapItem[];
  total: number;
  mapped: number;
  active: number;
  ended: number;
  total_quantity: number;
}

export interface ListingMapList {
  items: ListingMapItem[];
  total: number;
  mapped: number;
}

export interface AnalyzeResult {
  ok: boolean;
  stage: string | null;
  error: string | null;
  msg_count: number;
  inserted: number;
  tier: Tier | "Hot" | "Warm" | "Cold" | "Dead" | null;
  score: number | null;
  quantity: number | null;
  state: string | null;
  summary: string | null;
  refresh: unknown;
  // Set when the cloud handed the action to the laptop poller (no browser there).
  queued?: boolean;
  command_id?: string | null;
  detail?: string | null;
}

export interface PrepStatus {
  mode: string | null;
  total: number | null;
  processed: number;
  queued: number;
  errors: number;
  started_at: string | null;
  finished_at: string | null;
  running: boolean;
  error: string | null;
}

export interface PrepResult {
  ok: boolean;
  error: string | null;
  status: PrepStatus | null;
}

export interface PromptSettings {
  draft_system_prompt: string;
  default_draft_system_prompt: string;
  draft_model: string;
  default_draft_model: string;
  models: string[];
}

export interface Listing {
  lot_id: string;
  title: string | null;
  sku: string | null;
  chair_type: string | null;
  city: string | null;
  state: string | null;
  zip: string | null;
  quantity_remaining: number | null;
  quantity_original: number | null;
  price_per_chair: number | null;
  hero_image: string | null;
  status: string | null;
  facebook_url: string | null;
  ebay_url: string | null;
  description: string | null;
  /** "local" (come-see allowed) | "dropship" (ship-only) | null (unknown). */
  fulfillment: string | null;
  /**
   * Display-only sold-out override (migration 016 / BWCRM-43). When true the
   * lot stays listed but renders a SOLD OUT sticker on its hero photo and is
   * treated as UNAVAILABLE (never recommended; buyers get the sold-out flow).
   */
  fake_sold_out: boolean;
  /**
   * CRM offer gate (migration 019 / BWCRM-69). False = the bot never
   * recommends this lot and it's absent from the chair picker. Use it for
   * broker/catalog rows the storefront sells but that aren't stock we control.
   * Independent of storefront visibility (that's status / fake_sold_out).
   */
  crm_offerable: boolean;
}

export interface SaleSummary {
  id: string;
  thread_url: string;
  buyer_name: string | null;
  listing_lot_id: string | null;
  listing_title: string | null;
  lot_title: string | null;
  tier: Tier | null;
  city: string | null;
  state: string | null;
  sold_at: string | null;
  revenue: number;
  units: number;
  invoices: number;
}

export interface Attachment {
  id: number;
  invoice_id: string;
  filename: string;
}

export interface Invoice {
  invoice_id: string;
  thread_url: string;
  custom_id: string | null;
  amount: number | null;
  quantity: number | null;
  unit_price: number | null;
  date: string | null;
  notes: string | null;
  attachment_count: number;
  attachments: Attachment[];
}

export interface SaleDetail {
  id: string;
  thread_url: string;
  buyer_name: string | null;
  listing_title: string | null;
  sold_at: string | null;
  invoices: Invoice[];
}

export interface SaleList {
  items: SaleSummary[];
  customers: number;
  revenue: number;
  units: number;
  total_invoices: number;
}

export interface ListInfo {
  name: string;
  member_count: number;
  created_at: string | null;
  /**
   * "list" = ad-hoc review set (every pre-BWCRM-69 list). "channel" = standing
   * subscription group the operator broadcasts newly-available lots to.
   */
  kind: "list" | "channel" | string;
  description: string | null;
}

export interface ListList {
  items: ListInfo[];
  /** False until migration 019 is applied — broadcasting is unavailable. */
  channels_ready: boolean;
}

/** One member's outcome in a channel broadcast. */
export interface BroadcastMember {
  thread_url: string;
  buyer_name: string | null;
  status: "queued" | "skipped" | "failed" | string;
  detail: string;
}

export interface BroadcastResult {
  queued: number;
  skipped: number;
  failed: number;
  total_members: number;
  details: BroadcastMember[];
}

/** A lot this channel has already been told about. */
export interface BroadcastSummary {
  lot_id: string;
  lot_title: string;
  city: string | null;
  state: string | null;
  queued: number;
  skipped: number;
  failed: number;
  last_at: string | null;
}

export interface FavoriteMapItem {
  id: string;
  thread_url: string;
  buyer_name: string | null;
  quantity: number | null;
  tier: Tier | null;
  city: string | null;
  state: string | null;
  zip: string | null;
  lat: number | null;
  lon: number | null;
  precision: "exact" | "zip" | "state" | null;
  summary: string | null;
  listing_title: string | null;
  awaiting_reply: boolean;
}

export interface FavoriteMapList {
  items: FavoriteMapItem[];
  total: number;
  mapped: number;
  unmapped: number;
  total_quantity: number;
}

export interface Stats {
  total: number;
  hot: number;
  warm: number;
  cold: number;
  dead: number;
  untiered: number;
  favorites: number;
  watchlist: number;
  unserious: number;
  pending_drafts: number;
  awaiting_reply: number;
  stage_needs_reply: number;
  stage_qualifying: number;
  stage_routing: number;
  stage_closing: number;
  stage_parked: number;
  stage_won: number;
  stage_lost: number;
  quote_owed: number;
}

export interface ActionResult {
  ok: boolean;
  error: string | null;
  detail?: unknown;
}

export interface ContactFilters {
  tier: Tier[];
  min_score?: number;
  max_score?: number;
  loc?: string;
  state?: string[];
  min_qty?: number;
  max_qty?: number;
  has_phone?: boolean;
  has_email?: boolean;
  has_red_flags?: boolean;
  has_pending_draft?: boolean;
  favorites?: boolean;
  watchlist?: boolean;
  include_hidden?: boolean;
  unserious?: boolean;
  include_unserious?: boolean;
  stage?: StageKey[];
  tag?: string[];
  quote_owed?: boolean;
  lists?: string[];
  awaiting_reply?: boolean;
  listing?: string;
  platform?: string;
  owner?: string;
  activity_from?: string;
  activity_to?: string;
  search?: string;
  sort?: string;
  order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export interface PollerSettings {
  paused: boolean;
  cadence_min: number;
  quiet_hours: string;
  no_send: boolean;
  auto_send_first_reply: boolean;
  max_sends_per_day: number;
  min_seconds_between_sends: number;
  watchlist_radius_mi: number;
}

export interface Heartbeat {
  host: string;
  pid: number | null;
  last_beat_at: string | null;
  phase: string | null;
  sends_today: number | null;
  in_quiet_hours: boolean | null;
  paused: boolean | null;
  last_poll_at: string | null;
  last_error: string | null;
  /** Settings pinned in the DB that disagree with the poller host's .env (BWCRM-30). */
  env_mismatch: Record<string, { env: unknown; db: unknown }> | null;
  version: string | null;
  freshness: "alive" | "stale";
}

export interface PollerStatus {
  settings: PollerSettings;
  heartbeats: Heartbeat[];
  multiple_hosts_warning: string | null;
}

export interface PollerEvent {
  id: number;
  ts: string | null;
  kind: string;
  level: "success" | "error" | "muted" | "info";
  thread_url: string | null;
  buyer_name: string | null;
  detail: Record<string, unknown> | null;
}

export interface ServiceStatus {
  name: string;
  where: string;
  up: boolean;
  detail: string | null;
}

/** One row of the merged poller activity timeline (# BUILD). */
export interface ActivityItem {
  type: "received" | "drafted" | "sent";
  ts: string | null;
  thread_url: string;
  buyer_name: string | null;
  listing_title: string | null;
  body: string | null;
  rule_id: string | null;
  trigger: string | null;
  status: string | null;
  method: "auto_send" | "operator_approved" | null;
  llm_reasoning: string | null;
  decision: {
    source?: "canned_rule" | "llm";
    rule_id?: string;
    explanation?: string;
    auto_send?: boolean;
    blocked_by?: string[];
  } | null;
  received_at: string | null;
  latency_s: number | null;
}

export interface ActivitySummary {
  days: number;
  received: number;
  auto_sent: number;
  approved_sent: number;
  median_latency_s: number | null;
  avg_latency_s: number | null;
}

export interface ActivityFeed {
  items: ActivityItem[];
  summary: ActivitySummary | null;
  has_more: boolean;
}

export interface PingResult {
  id: string;
  status: string;
  round_trip_ms: number | null;
}

/** Flight recorder health strip (BWCRM-49). `enabled` is false when the
 *  poll_runs migration (018) hasn't been applied. */
export interface FlightRecorderHealth {
  enabled: boolean;
  uptime_pct: number | null;
  runs_24h: number | null;
  active_hours_24h: number | null;
  errors_24h: number | null;
  last_run_at: string | null;
  first_touch_median_s: number | null;
  first_touch_p90_s: number | null;
  leads_no_reply: number | null;
}

// ---- poller queue (BWCRM-45) ----
export interface QueueCommand {
  id: string;
  kind: string;
  status: "pending" | "running" | "done" | "failed" | string;
  thread_url: string | null;
  buyer_name: string | null;
  listing_title: string | null;
  requested_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  detail: Record<string, unknown> | null;
}

export interface QueueDraft {
  thread_url: string;
  buyer_name: string | null;
  listing_title: string | null;
  trigger: string | null;
  rule_id: string | null;
  drafted_at: string | null;
  needs_seller: boolean;
  draft_preview: string;
}

export interface QueueView {
  items: QueueCommand[];
  pending_drafts: number;
  drafts: QueueDraft[];
}

// --- Auth / roles (BWCRM-33) ---
export type Role = "admin" | "va";

export interface AuthStatus {
  auth_enabled: boolean;
  authenticated: boolean;
  role: Role;
}

// ---- operator rules + prompt sandbox (BWCRM-44) ----
export interface RuleItem {
  id: string;
  text: string;
  scope: string; // "global" | `lot:${lotId}`
  enabled: boolean;
  created_at: string | null;
}

export interface SandboxModelSpec {
  key: string; // "opus" | "gpt-oss" | "llama"
  temperature?: number;
  reasoning_effort?: string;
  max_tokens?: number;
}

/** An inline scratch-transcript turn (what-if editing). Mirrors the DB message
 *  shape but with `text` in place of `body`; `ts` is stamped server-side when
 *  absent. Sent only when the operator has edited the scratch copy. */
export interface SandboxMessage {
  sender: string;
  text: string;
  ts?: string | null;
}

export interface SandboxDraftRequest {
  thread_url: string;
  cutoff_index?: number | null;
  extra_buyer_message?: string | null;
  prompt?: string | null;
  apply_rules: boolean;
  force_llm: boolean;
  models: SandboxModelSpec[];
  // When present, replaces the DB transcript (cutoff/extra apply to it). Omitted
  // when the scratch copy is clean, so behavior is exactly as before.
  messages?: SandboxMessage[] | null;
}

export interface SandboxModelResult {
  model_key: string;
  model_used: string | null;
  draft: string;
  raw_draft: string;
  dropped: string[];
  needs_seller: boolean;
  reasoning: string | null;
  audit: DraftAudit | null;
  error: string | null;
}

export interface SandboxDraftResponse {
  results: SandboxModelResult[];
  facts_block: string;
  rules_block: string;
  would_fire_rule_id: string | null;
  would_fire_draft: string | null;
  truncated_transcript: string;
}

export interface PromptVariant {
  name: string;
  text: string;
}
