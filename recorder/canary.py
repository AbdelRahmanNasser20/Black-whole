"""Scraper canary — does each recorder source still parse its live site?

    python -m recorder.canary --out canary-out [--source NAME ...]

Runs every source's real `discover()` once (no DB, nothing stored), records
the HTTP responses it saw, and sorts each source into one of three states:

    ok       lots came back and every one is well-formed
    blocked  the site refused us (401/403/429/5xx, timeout, proxy down) —
             nothing to fix in code; alert only
    broken   the site answered but the parser got nothing usable (shape
             drift, moved URL, parser crash, malformed lots) — a code fix

`report.json` + the response bodies of every non-ok source land in `--out`;
`.github/workflows/scraper-canary.yml` reads them, opens an issue per source
and starts the fix agent for `broken` ones. Exit code: 0 all ok, 1 otherwise.

A clean empty `discover()` is `ok` for most sources (mibid, mnbid and
propertyroom match 0 furniture lots on a normal day — see recorder/README.md);
only the high-volume sources in `EXPECT_LOTS` treat 0 lots as a failure.
"""
from __future__ import annotations

import argparse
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

OK, BLOCKED, BROKEN = "ok", "blocked", "broken"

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


class HttpCapture:
    """Records every `requests` call made while active (all adapters go through
    `requests`, directly or via `polite_get`/`polite_post`)."""

    def __init__(self):
        self.events: list[HttpEvent] = []
        self._orig = None

    def __enter__(self):
        self._orig = orig = requests.Session.send
        events = self.events

        def send(session, request, **kw):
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


def _looks_blocked(events: list[HttpEvent]) -> str | None:
    for ev in events:
        if ev.status is None:
            return f"transport error on {ev.url}: {ev.error}"
        if ev.status in BLOCK_STATUSES or ev.status >= 500:
            return f"HTTP {ev.status} on {ev.url}"
    return None


def classify(source: str, observations: list | None, error: BaseException | None,
             events: list[HttpEvent]) -> Result:
    """Pure: one source's discover() outcome + the HTTP it made -> a Result."""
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
    problems = observation_problems(source, observations)
    if problems:
        return Result(source, BROKEN, f"{len(problems)} malformed-lot problem(s): {problems[0]}",
                      lots=len(observations), problems=problems, http=http)
    if not observations and source in EXPECT_LOTS:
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
    ap.add_argument("--source", action="append", choices=list(cli.SOURCE_NAMES),
                    help="check only this source (repeatable); default = all")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    registry = cli.build_registry()
    names = args.source or list(cli.SOURCE_NAMES)
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "sources": {}}
    for name in names:
        result, events = run_source(name, registry[name])
        print(f"CANARY source={name} state={result.state} lots={result.lots} — {result.reason}", flush=True)
        if result.state != OK:
            write_evidence(out, result, events)
        report["sources"][name] = {"state": result.state, "reason": result.reason, "lots": result.lots,
                                   "problems": result.problems, "requests": len(result.http)}
    (out / "report.json").write_text(json.dumps(report, indent=2))
    return 0 if all(s["state"] == OK for s in report["sources"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
