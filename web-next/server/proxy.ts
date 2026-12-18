/**
 * /api/crm/<path> -> CRM_API_URL/api/<path>.
 *
 * 1. Checks the site session (server/session.ts). No session -> 401, the CRM
 *    is never called. Token set but site auth OFF (or unknown) -> 503.
 * 2. Forwards method, query and body. Sends only content-type / accept from
 *    the browser: never its cookies (the site session stays on the site).
 * 3. Adds X-Internal-Token when CRM_INTERNAL_TOKEN is set (the CRM accepts it
 *    as an admin session, facebook-scraper-crm feat/internal-token-auth).
 * 4. JSON answers pass through stripForbidden (no storage_note). Other bodies
 *    (images, text) stream through. Set-Cookie from the CRM is dropped.
 *
 * Redaction and send gating stay in the CRM (Python). With CRM_CLOUD=1,
 * "Approve & Send" only queues; the laptop poller sends.
 */
import { crmApiUrl, crmInternalToken } from "./config";
import { sessionState, tokenUnsafe, UNSAFE_MESSAGE } from "./session";
import { stripForbidden } from "./strip";

export const INTERNAL_TOKEN_HEADER = "X-Internal-Token";
const PASS_REQUEST_HEADERS = ["content-type", "accept"];
const PASS_RESPONSE_HEADERS = ["content-type", "cache-control", "content-disposition", "etag", "last-modified"];
const UPSTREAM_TIMEOUT_MS = 60_000;

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "private, no-store" },
  });
}

/** Upstream URL for path segments + the incoming query. null = refused path. */
export function upstreamUrl(segments: string[], search: string): string | null {
  if (!segments.length) return null;
  for (const seg of segments) {
    if (!seg || seg === "." || seg === ".." || seg.includes("/") || seg.includes("\\")) return null;
  }
  const path = segments.map(encodeURIComponent).join("/");
  return `${crmApiUrl()}/api/${path}${search || ""}`;
}

export async function proxyToCrm(
  req: Request,
  segments: string[],
  deps: { fetch?: typeof fetch; sessionFetch?: typeof fetch } = {}
): Promise<Response> {
  const doFetch = deps.fetch ?? fetch;

  const state = await sessionState(req.headers.get("cookie"), { fetch: deps.sessionFetch ?? doFetch });
  // The token is an admin key to the CRM: never use it unless Python proves
  // its own sign-in is ON (else "authenticated" means "anyone").
  if (tokenUnsafe(state)) {
    return json(503, { detail: "site_auth_disabled", message: UNSAFE_MESSAGE });
  }
  if (!state.authed) {
    return json(401, { detail: "not_authenticated" });
  }

  const target = upstreamUrl(segments, new URL(req.url).search);
  if (!target) return json(400, { detail: "bad_path" });

  const headers = new Headers();
  for (const h of PASS_REQUEST_HEADERS) {
    const v = req.headers.get(h);
    if (v) headers.set(h, v);
  }
  const token = crmInternalToken();
  if (token) headers.set(INTERNAL_TOKEN_HEADER, token);

  const method = req.method.toUpperCase();
  const body = method === "GET" || method === "HEAD" ? undefined : await req.arrayBuffer();

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), UPSTREAM_TIMEOUT_MS);
  let upstream: Response;
  try {
    upstream = await doFetch(target, {
      method,
      headers,
      body: body && body.byteLength ? body : undefined,
      cache: "no-store",
      redirect: "manual",
      signal: ctrl.signal,
    });
  } catch {
    clearTimeout(timer);
    return json(502, { detail: "crm_unreachable" });
  }
  clearTimeout(timer);

  const outHeaders = new Headers();
  for (const h of PASS_RESPONSE_HEADERS) {
    const v = upstream.headers.get(h);
    if (v) outHeaders.set(h, v);
  }
  if (!outHeaders.has("cache-control")) outHeaders.set("cache-control", "private, no-store");

  if (upstream.status === 204 || upstream.status === 304 || method === "HEAD") {
    return new Response(null, { status: upstream.status, headers: outHeaders });
  }

  const ctype = upstream.headers.get("content-type") || "";
  if (ctype.includes("json")) {
    const text = await upstream.text();
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch {
      // Says JSON but is not: never pass unparsed text that could carry the key.
      return json(502, { detail: "crm_bad_json" });
    }
    outHeaders.set("content-type", "application/json");
    return new Response(JSON.stringify(stripForbidden(parsed)), {
      status: upstream.status,
      headers: outHeaders,
    });
  }
  return new Response(upstream.body, { status: upstream.status, headers: outHeaders });
}
