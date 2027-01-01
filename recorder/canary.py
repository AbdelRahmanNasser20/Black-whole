"""Scraper canary — does each source still parse its live site, and do WE still read it?

    python -m recorder.canary --out canary-out [--source NAME ...]

Runs every source's real `discover()` once (no DB, nothing stored), records
the HTTP responses it saw, and sorts each source into one of these states:

    ok       lots came back and every one is well-formed
    blocked  the site refused us (401/403/429/5xx, timeout, proxy down, a
             challenge page, or a clean empty result while half or more of
             the requests were refused) — nothing to fix in code; alert only
    broken   the site answered but the parser got nothing usable (shape
             drift, moved URL, parser crash, malformed lots, a page that
             announces lots the parser no longer reads) — a code fix
    stale    the site may be fine, but our own job has not read it inside its
             window (`paused` on the public /platform/api/sites feed) — alert
             only. With a failed live check: `blocked+stale` / `broken+stale`.

Sources = every recorder source (`recorder.cli.SOURCE_NAMES`, keys as they
are) + every enabled `deals/sites.py` site the recorder does not cover (keys
`deals-<site>`; a bounded read: see `run_deals_site`).

`report.json` + the response bodies of every non-ok source land in `--out`;
`.github/workflows/scraper-canary.yml` reads them, opens an issue per source
and starts the fix agent for `broken` ones. Exit code: 0 all ok, 1 otherwise.

A clean empty `discover()` is `ok` for most sources (mibid, mnbid and
propertyroom match 0 furniture lots on a normal day — see recorder/README.md);
only the high-volume sources in `EXPECT_LOTS` treat 0 lots as a failure.

One source that crashes, exits the process or cannot be built is ONE row; the
other sources still run and `report.json` is still written. Every text that
leaves (report, evidence, log line) goes through `clean()`: credentials out,
one line, length-capped, no live `@mention`.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests

OK, BLOCKED, BROKEN, STALE = "ok", "blocked", "broken", "stale"

# deals/ sites: report key = DEALS_PREFIX + site. A hyphen, because the key is
# also an artifact directory and part of a branch name (":" is refused by both)
# and no recorder source name has one, so `deals-publicsurplus` can never
# collide with the recorder's `public_surplus`.
DEALS_PREFIX = "deals-"
DEALS_LOTS = 5            # lots read per deals site, then the iterator is dropped
DEALS_MAX_REQUESTS = 6    # hard stop per deals site per run, whatever the adapter does
# Hard stop per recorder source per run. The largest real sweep is GovDeals
# furniture: 20 category pages + 6 terms x 10 pages = 80 at worst. A source
# that reaches the stop is `blocked` (alert only): the check did not finish.
RECORDER_MAX_REQUESTS = 100

# The public site status feed (automation/web/platform_api.py::sites). It needs
# no secret and no DB access. `paused` = not read within the site's own window.
STATUS_FEED = "site-status-feed"
STATUS_FEED_PATH = "/platform/api/sites"
DEFAULT_STATUS_BASE_URL = "https://surpluslens.com"
FEED_STATUSES = frozenset({"live", "paused", "planned"})

# Sources whose furniture sweep has never legitimately been empty. 0 lots
# from one of these = the parser silently stopped matching.
# nc_surplus: one call returns the whole state catalog (365 lots at probe time)
# and it has its own furniture category.
EXPECT_LOTS = frozenset({"govdeals", "allsurplus", "purple_wave", "municibid", "hibid", "nc_surplus"})
# deals/ sites that are ONE auction house: between sales the site lists no lot at all
# (Booker Auction, 2026-12-30 to 2027-01-08). A clean empty read is `ok` for them. A
# page that announces lots and yields none raises in the adapter, so drift is still caught.
DEALS_MAY_BE_EMPTY = frozenset({"rollerauction", "bookerauction", "jeffmartin", "michenerallen"})

# "The site refused us", as opposed to "the site answered something we can't read".
BLOCK_STATUSES = frozenset({401, 403, 407, 429})

VALID_STATUSES = frozenset({"active", "closed", "gone"})

MAX_BODIES_PER_SOURCE = 15
MAX_BODY_BYTES = 3_000_000
MAX_PROBLEMS = 10

MAX_TEXT = 500            # a reason / problem / error, after cleaning

# A 200 answer that is a bot wall, not the page. `challenge-platform` alone is
# NOT a mark: every Cloudflare-fronted page loads a script from that path.
_CHALLENGE_MARKS = (b"<title>Just a moment", b"chl_page", b"cf-chl", b"Attention Required! | Cloudflare",
                    b"Vercel Security Checkpoint", b"_Incapsula_Resource", b"captcha-delivery.com",
                    b"Pardon Our Interruption")
CHALLENGE_SCAN_BYTES = 20_000

_SECRET_WORDS = r"(?:key|token|secret|passw|pwd|sig|auth|session|credential)"
_REDACTIONS = (
    # userinfo of a URL in any scheme: socks5h://user:pass@host, https://token@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s@]+@"), r"\1REDACTED@"),
    # name=value where the name says credential: ?api_key=, &sig=, ;apikey=, "password=" in prose
    (re.compile(rf"(?i)(?<![\w-])([\w.-]*{_SECRET_WORDS}[\w.-]*=)[^&;#\s]*"), r"\1REDACTED"),
    # header values, to the end of the line
    (re.compile(r"(?i)\b((?:proxy-)?authorization|(?:set-)?cookie|x-api-key)(['\"]?\s*[:=]\s*)[^\r\n]*"),
     r"\1\2REDACTED"),
    (re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+"), "Bearer REDACTED"),
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]+")


def redact(text: str) -> str:
    """Credentials out of any text: URL userinfo, secret-named parameters
    (`?`, `&` or `;` separated), Authorization / Cookie header values."""
    text = str(text)
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


redact_url = redact   # the old name; evidence is uploaded as a workflow artifact


def clean(text, limit: int = MAX_TEXT) -> str:
    """THE exit point for text that goes to report.json, the job log, an issue
    or Telegram: redacted, ONE line (a line break could start a `::workflow
    command::` in the job log), no live GitHub `@mention` (a zero-width space
    after the `@`), length-capped."""
    return _CONTROL.sub(" ", redact(text)).replace("@", "@\u200b")[:limit]


@dataclass
class HttpEvent:
    method: str
    url: str                      # redacted
    status: int | None = None     # None = transport error, no response
    error: str | None = None
    body: bytes | None = None     # kept for the first MAX_BODIES_PER_SOURCE only
    challenge: bool = False       # a 200 answer that is a bot wall

    def __post_init__(self):
        self.url = redact(self.url)
        if self.error is not None:
            self.error = _CONTROL.sub(" ", redact(self.error))[:300]


@dataclass
class Result:
    source: str
    state: str
    reason: str
    lots: int = 0
    problems: list[str] = field(default_factory=list)
    http: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.clean()

    def clean(self) -> None:
        self.reason = clean(self.reason)
        self.problems = [clean(p) for p in self.problems][:MAX_PROBLEMS + 2]


class BudgetSpent(Exception):
    """The request budget of this check is used up. Not a finding by itself."""


class FeedUnreadable(Exception):
    """The site status feed did not answer, or answered something unexpected."""


class HttpCapture:
    """Records every `requests` call made while active (all adapters go through
    `requests`, directly or via `polite_get`/`polite_post`). With
    `max_requests`, the next request after that many raises `BudgetSpent`."""

    def __init__(self, max_requests: int | None = None):
        self.events: list[HttpEvent] = []
        self.max_requests = max_requests
        self.spent = False            # a request was refused by the budget
        self._orig = None

    def __enter__(self):
        self._orig = orig = requests.Session.send
        events, max_requests = self.events, self.max_requests

        def send(session, request, **kw):
            if max_requests is not None and len(events) >= max_requests:
                self.spent = True
                raise BudgetSpent(f"request budget ({max_requests}) spent")
            url = redact_url(request.url or "")
            try:
                resp = orig(session, request, **kw)
            except requests.exceptions.RequestException as e:
                events.append(HttpEvent(request.method, url,
                                        error=redact_url(f"{type(e).__name__}: {e}")[:300]))
                raise
            body, challenge = None, False
            if not kw.get("stream"):
                challenge = is_challenge(resp.content)
                if sum(1 for ev in events if ev.body is not None) < MAX_BODIES_PER_SOURCE:
                    body = resp.content[:MAX_BODY_BYTES]
            events.append(HttpEvent(request.method, url, status=resp.status_code, body=body, challenge=challenge))
            return resp

        requests.Session.send = send
        return self

    def __exit__(self, *exc):
        requests.Session.send = self._orig
        return False


def is_challenge(body: bytes | None) -> bool:
    head = (body or b"")[:CHALLENGE_SCAN_BYTES]
    return any(mark in head for mark in _CHALLENGE_MARKS)


def observation_problems(source: str, observations: list) -> list[str]:
    """Why these observations are not trustworthy. [] = fine."""
    problems: list[str] = []

    def add(msg: str) -> None:
        if len(problems) < MAX_PROBLEMS:
            problems.append(msg)

    for i, o in enumerate(observations):
        lot = f"lot[{i}] id={getattr(o, 'source_lot_id', None)!r}"
        if not isinstance(o.source_lot_id, str) or not o.source_lot_id.strip():
            add(f"{lot}: empty source_lot_id")
        if o.status not in VALID_STATUSES:
            add(f"{lot}: status {o.status!r} not in {sorted(VALID_STATUSES)}")
        if not isinstance(o.raw, dict) or not o.raw:
            add(f"{lot}: empty raw payload")
        if o.end_date is not None and o.end_date.tzinfo is None:
            add(f"{lot}: end_date is naive (must be tz-aware UTC)")
        if o.current_bid is not None and (not isinstance(o.current_bid, Decimal) or o.current_bid < 0):
            add(f"{lot}: current_bid {o.current_bid!r} is not a non-negative Decimal")
        if o.bid_count is not None and (not isinstance(o.bid_count, int) or o.bid_count < 0):
            add(f"{lot}: bid_count {o.bid_count!r} is not a non-negative int")
    active = [o for o in observations if o.status == "active"]
    if len(active) >= 5 and all(o.end_date is None for o in active):
        add(f"end_date missing on all {len(active)} active lots")
    return problems


def lot_problems(site: str, lots: list) -> list[str]:
    """`observation_problems` for deals/ Lots. Well-formed = the adapter
    contract every deals adapter is tested against (one definition)."""
    if not lots:
        return []
    from tests.deals.adapter_contract import check_lots
    try:
        check_lots(lots, site=site)
    except AssertionError as e:
        return [str(e) or traceback.extract_tb(e.__traceback__)[-1].line or "adapter contract failed"]
    return []


def _refusal(ev: HttpEvent) -> str | None:
    if ev.status is None:
        return f"transport error on {ev.url}: {ev.error}"
    if ev.status in BLOCK_STATUSES or ev.status >= 500:
        return f"HTTP {ev.status} on {ev.url}"
    if ev.challenge:
        return f"challenge page (HTTP {ev.status}) on {ev.url}"
    return None


def _looks_blocked(events: list[HttpEvent]) -> str | None:
    return next((r for r in map(_refusal, events) if r), None)


def _mostly_refused(events: list[HttpEvent]) -> str | None:
    """Half or more of the requests were refused: an empty result then says
    nothing about the site (Maxanet returns [] when ONE of six searches answers)."""
    refused = [r for r in map(_refusal, events) if r]
    if refused and 2 * len(refused) >= len(events):
        return f"{len(refused)} of {len(events)} requests refused — {refused[0]}"
    return None


def unread_pages(adapter, events: list[HttpEvent]) -> list[str]:
    """Pages that answered 200 and announce lots, of which the adapter's own
    parser reads none: the markup moved. Known for the Maxanet tenants (the
    search partial says "Showing 1 - 44 of 44 entries")."""
    try:
        from recorder.sources import maxanet
    except Exception:  # noqa: BLE001 — the check is extra; never the cause of a failure
        return []
    if not isinstance(adapter, maxanet.MaxanetSource):
        return []
    problems = []
    for ev in events:
        if ev.status != 200 or not ev.body or "GetGlobalSearchResults" not in ev.url:
            continue
        try:
            items, _pages, total = maxanet.parse_search(ev.body.decode("utf-8", "replace"))
        except Exception as e:  # noqa: BLE001
            problems.append(f"{ev.url}: the search page no longer parses ({type(e).__name__}: {e})")
            continue
        if total and not items:
            problems.append(f"{ev.url}: the page announces {total} entries, the parser read 0 cards")
    return problems[:MAX_PROBLEMS]


def classify(source: str, observations: list | None, error: BaseException | None,
             events: list[HttpEvent], *, check=observation_problems,
             expect_lots: bool | None = None) -> Result:
    """Pure: one source's discover() outcome + the HTTP it made -> a Result."""
    if expect_lots is None:
        expect_lots = source in EXPECT_LOTS
    http = _http(events)
    blocked = _looks_blocked(events)
    if error is not None:
        detail = f"{type(error).__name__}: {error}"
        # No HTTP at all + an exception = it never reached the site (proxy
        # unset, DNS) — not something a parser fix can cure.
        if blocked or (not events and isinstance(error, requests.exceptions.RequestException)):
            return Result(source, BLOCKED, blocked or detail, problems=[detail], http=http)
        return Result(source, BROKEN, f"discover() failed though the site answered — {detail}",
                      problems=[detail], http=http)
    observations = observations or []
    problems = check(source, observations)
    if problems:
        return Result(source, BROKEN, f"{len(problems)} malformed-lot problem(s): {problems[0]}",
                      lots=len(observations), problems=problems, http=http)
    if not observations and expect_lots:
        if blocked:
            return Result(source, BLOCKED, blocked, http=http)
        return Result(source, BROKEN, "0 lots parsed from a source that always has lots", http=http)
    refused = None if observations else _mostly_refused(events)
    if refused:
        return Result(source, BLOCKED, f"0 lots, and the site refused us: {refused}", http=http)
    return Result(source, OK, f"{len(observations)} lots", lots=len(observations), http=http)


def _http(events: list[HttpEvent]) -> list[dict]:
    return [{"method": e.method, "url": e.url, "status": e.status, "error": e.error} for e in events]


def run_source(name: str, adapter, *, max_requests: int = RECORDER_MAX_REQUESTS) -> tuple[Result, list[HttpEvent]]:
    observations, error = None, None
    with HttpCapture(max_requests) as cap:
        try:
            observations = list(adapter.discover())
        # SystemExit too: a library that calls sys.exit() must cost ONE row, not
        # the report. KeyboardInterrupt is left to main().
        except (Exception, SystemExit) as e:  # noqa: BLE001 — a parser crash IS the finding
            error = e
            traceback.print_exc(file=sys.stderr)
    events = cap.events
    if cap.spent:
        # Not a verdict on the parser: the check did not finish. Alert only.
        why = f"request ceiling ({max_requests}) reached before discover() finished — not checked"
        return Result(name, BLOCKED, why, problems=[why], http=_http(events)), events
    result = classify(name, observations, error, events)
    if result.state == OK:
        unread = unread_pages(adapter, events)
        if unread:
            result = Result(name, BROKEN, f"the site answered but its lots no longer parse — {unread[0]}",
                            lots=result.lots, problems=unread, http=result.http)
    return result, events


def deals_sites(recorder_names) -> dict[str, str]:
    """report key -> deals site, for every enabled site the recorder does not
    already check under the same name (govdeals). Read from the registry at run
    time: a newly enabled site is covered with no edit here."""
    from deals import sites
    return {DEALS_PREFIX + k: k for k in sites.enabled_sites() if k not in recorder_names}


def deals_kwargs(site: str) -> dict:
    """The site's own daily budget (`discover_kw`), with ONE list page."""
    from deals import sites
    return {**sites.discover_kwargs(site), "max_pages": 1}


def run_deals_site(key: str, site: str, adapter, kw: dict, *,
                   max_requests: int = DEALS_MAX_REQUESTS) -> tuple[Result, list[HttpEvent]]:
    """A cheap read of one deals/ site: the adapter keeps its own pace, we take
    the first DEALS_LOTS lots and drop the iterator (the adapters are lazy, so
    no further request is made), and never more than `max_requests` requests.

    Deals adapters skip a lot they cannot read (ValueError, printed) and raise
    RuntimeError when the site refuses them (403/429/challenge). So: 0 lots =
    broken, with the skip messages as the reason; a bare RuntimeError = blocked."""
    lots, error, spent = [], None, False
    log = io.StringIO()
    with HttpCapture(max_requests) as cap, contextlib.redirect_stderr(log):
        try:
            for lot in adapter.discover(**kw):
                lots.append(lot)
                if len(lots) >= DEALS_LOTS:
                    break
        except BudgetSpent:
            spent = True
        except (Exception, SystemExit) as e:  # noqa: BLE001 — a parser crash IS the finding
            error = e
            traceback.print_exc(file=log)
    sys.stderr.write(log.getvalue())
    events = cap.events
    if type(error) is RuntimeError and not _looks_blocked(events):
        detail = f"{type(error).__name__}: {error}"
        return Result(key, BLOCKED, detail, problems=[detail], http=_http(events)), events
    result = classify(key, lots, error, events, expect_lots=spent or site not in DEALS_MAY_BE_EMPTY,
                      check=lambda _key, found: lot_problems(site, found))
    if result.state == BROKEN and not lots:
        skips = [line.strip()[:300] for line in log.getvalue().splitlines()
                 if "skipping bad" in line][:MAX_PROBLEMS]
        notes = ([f"request budget ({max_requests}) spent before one lot was read"] if spent else []) + skips
        if notes:
            result.problems += notes
            result.reason += f" — {notes[0]}"
            result.clean()
    return result, events


def read_site_status(base_url: str, get=None) -> list[dict]:
    """The rows of the public site status feed. Raises FeedUnreadable."""
    url = base_url.rstrip("/") + STATUS_FEED_PATH
    try:
        resp = (get or requests.get)(url, timeout=30, headers={"User-Agent": "scraper-canary/1.0"})
        resp.raise_for_status()
        rows = resp.json()
    except (requests.exceptions.RequestException, ValueError) as e:
        raise FeedUnreadable(clean(f"{type(e).__name__}: {e}", 300)) from None
    if not isinstance(rows, list) or not rows or not all(
            isinstance(r, dict) and isinstance(r.get("key"), str) and r["key"]
            and r.get("status") in FEED_STATUSES for r in rows):
        raise FeedUnreadable(f"unexpected answer from {redact_url(url)}")
    return rows


def apply_staleness(sources: dict, rows: list[dict], report_key, only=None) -> None:
    """Mark every `paused` feed row in the report's `sources` (in place).
    `report_key(feed key)` -> the report key, or None for "use the feed key".
    `only` limits it to the sources of a `--source` run. `planned` is ignored."""
    for row in rows:
        name = report_key(row["key"]) or row["key"]
        if row["status"] != "paused" or (only is not None and name not in only):
            continue
        seen = row.get("last_seen")
        why = (f"our own job has not read it since {seen}" if seen else "our own job has never read it") \
            + " (`paused` on the site status feed)"
        entry = sources.get(name)
        if entry is not None and STALE in entry["state"]:
            continue                      # the same key twice in the feed: stale once
        if entry is None:
            sources[name] = {"state": STALE, "reason": why, "lots": 0, "problems": [], "requests": 0}
        elif entry["state"] == OK:
            entry.update(state=STALE, reason=f"{why}; the live site check is ok ({entry['reason']})")
        else:
            entry.update(state=f"{entry['state']}+{STALE}", reason=f"{entry['reason']}; also stale: {why}")


def check_status_feed(sources: dict, base_url: str, report_key, only=None, get=None) -> bool:
    """Read the feed and apply it. An unreadable feed is ONE named problem (the
    STATUS_FEED row), never a stale entry per source and never a silent pass."""
    try:
        rows = read_site_status(base_url, get)
    except FeedUnreadable as e:
        sources[STATUS_FEED] = {"state": BLOCKED, "reason": f"could not read the site status feed: {e}",
                                "lots": 0, "problems": [str(e)], "requests": 1}
        return False
    apply_staleness(sources, rows, report_key, only)
    paused = sum(1 for r in rows if r["status"] == "paused")
    sources[STATUS_FEED] = {"state": OK, "reason": f"{len(rows)} sites, {paused} paused",
                            "lots": 0, "problems": [], "requests": 1}
    return True


def write_evidence(out: Path, result: Result, events: list[HttpEvent]) -> None:
    """Response bodies for a non-ok source, plus an index naming each one."""
    d = out / result.source
    d.mkdir(parents=True, exist_ok=True)
    index = []
    for i, ev in enumerate(events):
        entry = {"n": i, "method": ev.method, "url": ev.url, "status": ev.status, "error": ev.error}
        if ev.body is not None:
            fname = f"{i:03d}_{ev.status}.body"
            (d / fname).write_bytes(ev.body)
            entry["file"] = fname
        index.append(entry)
    (d / "index.json").write_text(json.dumps(index, indent=2))


def main(argv: list[str] | None = None) -> int:
    # The furniture sweep is the canary's scope: the whole-site GovDeals sweep
    # is ~27k lots and proves nothing more about the parser.
    os.environ.setdefault("RECORDER_GOVDEALS_SCOPE", "furniture")
    from recorder import cli  # late: pulls in automation.config/.env

    ap = argparse.ArgumentParser(prog="recorder.canary", description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default="canary-out", help="directory for report.json + evidence")
    deals = deals_sites(cli.SOURCE_NAMES)
    ap.add_argument("--source", action="append", choices=[*cli.SOURCE_NAMES, *deals],
                    help="check only this source (repeatable); default = all. "
                         f"A deals/ site is `{DEALS_PREFIX}<site>`")
    ap.add_argument("--max-requests", type=int, default=DEALS_MAX_REQUESTS,
                    help="hard request limit per deals/ site (default %(default)s)")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    registry, registry_error = {}, None
    try:
        registry = cli.build_registry()
    except BaseException as e:  # noqa: BLE001 — the deals/ sites still get their check
        registry_error = e
    names = args.source or [*cli.SOURCE_NAMES, *deals]
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "sources": {}}
    interrupted = False
    for name in names:
        # ONE source may crash, exit the process (SystemExit) or fail to build:
        # that is its row. The others still run and report.json is written.
        try:
            if name in deals:
                from deals import sites
                result, events = run_deals_site(name, deals[name], sites.get_adapter(deals[name]),
                                                deals_kwargs(deals[name]), max_requests=args.max_requests)
            elif registry_error is not None:
                raise registry_error
            else:
                result, events = run_source(name, registry[name])
        except KeyboardInterrupt:
            # Ctrl-C / a cancelled job: no verdict on the parser (alert only),
            # stop here, still write the report, exit 130.
            interrupted = True
            result, events = Result(name, BLOCKED, "interrupted before the check finished (KeyboardInterrupt)"), []
        except BaseException as e:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            result, events = Result(name, BROKEN, f"the check itself failed — {type(e).__name__}: {e}"), []
        print(clean(f"CANARY source={name} state={result.state} lots={result.lots} — {result.reason}", 800),
              flush=True)
        if result.state != OK:
            write_evidence(out, result, events)
        report["sources"][name] = {"state": result.state, "reason": result.reason, "lots": result.lots,
                                   "problems": result.problems, "requests": len(result.http)}
        if interrupted:
            break
    if interrupted:
        report["feed_ok"] = False
        report["sources"][STATUS_FEED] = {"state": BLOCKED, "reason": "not read: the run was interrupted",
                                          "lots": 0, "problems": [], "requests": 0}
    else:
        report["feed_ok"] = check_status_feed(
            report["sources"], os.environ.get("CANARY_STATUS_BASE_URL") or DEFAULT_STATUS_BASE_URL,
            lambda key: DEALS_PREFIX + key if DEALS_PREFIX + key in deals else None,
            only=set(args.source) if args.source else None)
    # The feed's text (keys, last_seen) is as untrusted as a scraped page.
    for entry in report["sources"].values():
        entry["reason"] = clean(entry["reason"])
        entry["problems"] = [clean(p) for p in entry.get("problems", [])]
    feed = report["sources"][STATUS_FEED]
    print(clean(f"CANARY source={STATUS_FEED} state={feed['state']} — {feed['reason']}", 800), flush=True)
    for name, entry in report["sources"].items():
        if STALE in entry["state"]:
            print(clean(f"CANARY source={name} state={entry['state']} — {entry['reason']}", 800), flush=True)
    (out / "report.json").write_text(json.dumps(report, indent=2))
    if interrupted:
        return 130
    return 0 if all(s["state"] == OK for s in report["sources"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
