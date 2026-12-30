"""Scraper canary — does each source still parse its live site, and do WE still read it?

    python -m recorder.canary --out canary-out [--source NAME ...]

Runs every source's real `discover()` once (no DB, nothing stored), records
the HTTP responses it saw, and sorts each source into one of these states:

    ok       lots came back and every one is well-formed
    blocked  the site refused us (401/403/429/5xx, timeout, proxy down) —
             nothing to fix in code; alert only
    broken   the site answered but the parser got nothing usable (shape
             drift, moved URL, parser crash, malformed lots) — a code fix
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

# The public site status feed (automation/web/platform_api.py::sites). It needs
# no secret and no DB access. `paused` = not read within the site's own window.
STATUS_FEED = "site-status-feed"
STATUS_FEED_PATH = "/platform/api/sites"
DEFAULT_STATUS_BASE_URL = "https://surpluslens.com"
FEED_STATUSES = frozenset({"live", "paused", "planned"})

# Sources whose furniture sweep has never legitimately been empty. 0 lots
# from one of these = the parser silently stopped matching.
EXPECT_LOTS = frozenset({"govdeals", "allsurplus", "purple_wave", "municibid", "hibid"})

# "The site refused us", as opposed to "the site answered something we can't read".
BLOCK_STATUSES = frozenset({401, 403, 407, 429})

VALID_STATUSES = frozenset({"active", "closed", "gone"})

MAX_BODIES_PER_SOURCE = 15
MAX_BODY_BYTES = 3_000_000
MAX_PROBLEMS = 10

_SECRET_PARAM = re.compile(r"(?i)([?&][^=&]*(?:key|token|secret)[^=&]*=)[^&#]*")


def redact_url(url: str) -> str:
    """Evidence is uploaded as a workflow artifact — never with an API key in it."""
    return _SECRET_PARAM.sub(r"\1REDACTED", url)


@dataclass
class HttpEvent:
    method: str
    url: str                      # redacted
    status: int | None = None     # None = transport error, no response
    error: str | None = None
    body: bytes | None = None     # kept for the first MAX_BODIES_PER_SOURCE only


@dataclass
class Result:
    source: str
    state: str
    reason: str
    lots: int = 0
    problems: list[str] = field(default_factory=list)
    http: list[dict] = field(default_factory=list)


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
        self._orig = None

    def __enter__(self):
        self._orig = orig = requests.Session.send
        events, max_requests = self.events, self.max_requests

        def send(session, request, **kw):
            if max_requests is not None and len(events) >= max_requests:
                raise BudgetSpent(f"request budget ({max_requests}) spent")
            url = redact_url(request.url or "")
            try:
                resp = orig(session, request, **kw)
            except requests.exceptions.RequestException as e:
                events.append(HttpEvent(request.method, url,
                                        error=redact_url(f"{type(e).__name__}: {e}")[:300]))
                raise
            body = None
            if not kw.get("stream") and sum(1 for ev in events if ev.body is not None) < MAX_BODIES_PER_SOURCE:
                body = resp.content[:MAX_BODY_BYTES]
            events.append(HttpEvent(request.method, url, status=resp.status_code, body=body))
            return resp

        requests.Session.send = send
        return self

    def __exit__(self, *exc):
        requests.Session.send = self._orig
        return False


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


def _looks_blocked(events: list[HttpEvent]) -> str | None:
    for ev in events:
        if ev.status is None:
            return f"transport error on {ev.url}: {ev.error}"
        if ev.status in BLOCK_STATUSES or ev.status >= 500:
            return f"HTTP {ev.status} on {ev.url}"
    return None


def classify(source: str, observations: list | None, error: BaseException | None,
             events: list[HttpEvent], *, check=observation_problems,
             expect_lots: bool | None = None) -> Result:
    """Pure: one source's discover() outcome + the HTTP it made -> a Result."""
    if expect_lots is None:
        expect_lots = source in EXPECT_LOTS
    http = [{"method": e.method, "url": e.url, "status": e.status, "error": e.error} for e in events]
    blocked = _looks_blocked(events)
    if error is not None:
        detail = f"{type(error).__name__}: {error}"[:500]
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
    return Result(source, OK, f"{len(observations)} lots", lots=len(observations), http=http)


def run_source(name: str, adapter) -> tuple[Result, list[HttpEvent]]:
    observations, error = None, None
    with HttpCapture() as cap:
        try:
            observations = list(adapter.discover())
        except Exception as e:  # noqa: BLE001 — a parser crash IS the finding
            error = e
            traceback.print_exc(file=sys.stderr)
    return classify(name, observations, error, cap.events), cap.events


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
        except Exception as e:  # noqa: BLE001 — a parser crash IS the finding
            error = e
            traceback.print_exc(file=log)
    sys.stderr.write(log.getvalue())
    events = cap.events
    if type(error) is RuntimeError and not _looks_blocked(events):
        detail = redact_url(f"{type(error).__name__}: {error}")[:500]
        http = [{"method": e.method, "url": e.url, "status": e.status, "error": e.error} for e in events]
        return Result(key, BLOCKED, detail, problems=[detail], http=http), events
    result = classify(key, lots, error, events, expect_lots=True,
                      check=lambda _key, found: lot_problems(site, found))
    if result.state == BROKEN and not lots:
        skips = [redact_url(line.strip())[:300] for line in log.getvalue().splitlines()
                 if "skipping bad" in line][:MAX_PROBLEMS]
        notes = ([f"request budget ({max_requests}) spent before one lot was read"] if spent else []) + skips
        if notes:
            result.problems += notes
            result.reason += f" — {notes[0]}"
    return result, events


def read_site_status(base_url: str, get=None) -> list[dict]:
    """The rows of the public site status feed. Raises FeedUnreadable."""
    url = base_url.rstrip("/") + STATUS_FEED_PATH
    try:
        resp = (get or requests.get)(url, timeout=30, headers={"User-Agent": "scraper-canary/1.0"})
        resp.raise_for_status()
        rows = resp.json()
    except (requests.exceptions.RequestException, ValueError) as e:
        raise FeedUnreadable(redact_url(f"{type(e).__name__}: {e}")[:300]) from None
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
    registry = cli.build_registry()
    names = args.source or [*cli.SOURCE_NAMES, *deals]
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "sources": {}}
    for name in names:
        if name in deals:
            from deals import sites
            result, events = run_deals_site(name, deals[name], sites.get_adapter(deals[name]),
                                            deals_kwargs(deals[name]), max_requests=args.max_requests)
        else:
            result, events = run_source(name, registry[name])
        print(f"CANARY source={name} state={result.state} lots={result.lots} — {result.reason}", flush=True)
        if result.state != OK:
            write_evidence(out, result, events)
        report["sources"][name] = {"state": result.state, "reason": result.reason, "lots": result.lots,
                                   "problems": result.problems, "requests": len(result.http)}
    report["feed_ok"] = check_status_feed(
        report["sources"], os.environ.get("CANARY_STATUS_BASE_URL") or DEFAULT_STATUS_BASE_URL,
        lambda key: DEALS_PREFIX + key if DEALS_PREFIX + key in deals else None,
        only=set(args.source) if args.source else None)
    feed = report["sources"][STATUS_FEED]
    print(f"CANARY source={STATUS_FEED} state={feed['state']} — {feed['reason']}", flush=True)
    for name, entry in report["sources"].items():
        if STALE in entry["state"]:
            print(f"CANARY source={name} state={entry['state']} — {entry['reason']}", flush=True)
    (out / "report.json").write_text(json.dumps(report, indent=2))
    return 0 if all(s["state"] == OK for s in report["sources"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
