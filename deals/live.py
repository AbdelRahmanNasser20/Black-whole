"""Live closing sweep: fresh bids on every lot that closes soon, exact finals.

Two facts about GovDeals, measured 2026-12-18, shape this:

1. The search list is sorted by close time and carries the bid, the bid count
   and the end time, 500 lots per request. One request reads every lot that
   closes in the next hour, so that part costs the same for 10 lots or 500.
2. The list DROPS a lot about 10 minutes before its close, while the lot is
   still open. The last minutes (late bids, the 3-minute extensions, the final
   price) are visible only in the per-lot bidbox.

So each sweep reads the list once, then spends a fixed request budget on the
lots the list no longer shows, most urgent first: clock passed (the final),
then missing with no reason, then lots with bids in their last minutes, then
quiet lots. What does not fit waits for the next sweep.
"""
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from deals.bidders import bidbox_to_state
from deals.models import Snapshot, lot_key
from deals.store import apply_live, open_lots_between, record_outcome
from deals.tracking import LIVE_STATUS, close_outcome

HORIZON = timedelta(minutes=60)        # sweep every lot that closes this soon
LOOKBACK = timedelta(minutes=30)       # still close lots this far past the clock
BLIND = timedelta(minutes=12)          # the list drops a lot ~10 min before its close
SETTLE = timedelta(seconds=60)         # wait this long past the clock before the final read
RECHECK_BIDS = timedelta(seconds=55)   # a lot with bids, in its last minutes
RECHECK_QUIET = timedelta(minutes=5)   # a lot with no bid, or missing with no reason


def _env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class SweepReport:
    seen: int = 0; changed: int = 0; finalized: int = 0; requests: int = 0; waiting: int = 0


def _rank(r: dict, now: datetime, last: datetime | None) -> tuple | None:
    """Sort key for a lot the list does not show, or None when it is not due."""
    end = r["end_utc"]
    if end <= now:
        return (0, end) if now >= end + SETTLE else None
    if end > now + BLIND:              # should be in the list and is not
        return (1, end) if last is None or now - last >= RECHECK_QUIET else None
    wait = RECHECK_BIDS if r["bid_count"] else RECHECK_QUIET
    if last is not None and now - last < wait:
        return None
    return (2 if r["bid_count"] else 3, last or datetime.min.replace(tzinfo=now.tzinfo), end)


def sweep_once(adapter, now: datetime, *, site: str = "govdeals", horizon: timedelta = HORIZON,
               checked: dict | None = None, max_requests: int | None = None) -> SweepReport:
    """One pass. A failed list read raises before anything is written.

    `checked` maps a lot key to the time of its last bidbox read; the caller
    keeps it between sweeps so the request budget goes to the stalest lots.
    """
    rep = SweepReport()
    checked = {} if checked is None else checked
    if max_requests is None:
        max_requests = int(_env("DEALS_LIVE_MAX_REQUESTS", 40))
    gap = _env("DEALS_LIVE_REQUEST_GAP", 1.0)
    present, covered_until = adapter.closing(now + horizon)
    rows = open_lots_between(site, now - LOOKBACK, min(now + horizon, covered_until))
    changed: list[Snapshot] = []
    due = []
    for r in rows:
        key = (r["asset_id"], r["account_id"], r["auction_id"])
        k = lot_key(*key)
        if k in present:
            rep.seen += 1
            snap = present[k]              # None = the row was there but unreadable
            if snap and (snap.bid_count, snap.current_bid, snap.end_utc) != \
                    (r["bid_count"], r["current_bid"], r["end_utc"]):
                changed.append(snap)
            continue
        rank = _rank(r, now, checked.get(k))
        if rank is not None:
            due.append((rank, key, r))
    due.sort(key=lambda d: d[0])
    for _, key, r in due:
        if rep.requests >= max_requests:
            rep.waiting += 1
            continue
        if rep.requests:
            time.sleep(gap)
        rep.requests += 1
        raw = adapter.fetch_bid_state(*key)
        checked[lot_key(*key)] = now
        past_clock = r["end_utc"] <= now
        if not raw:                        # 204: purged
            if past_clock:                 # closed and gone: the last seen state stands
                outcome = "reserve_not_met" if r.get("reserve_not_met") and r["bid_count"] \
                    else close_outcome(None, r["bid_count"])
                record_outcome(key, outcome, r["current_bid"], r["bid_count"], r["end_utc"], True)
                rep.finalized += 1
            continue                       # gone before its clock: not a close we can read
        state = bidbox_to_state(raw, key, now)
        end = state.end_utc or r["end_utc"]
        if state.status == LIVE_STATUS and end > now:      # open (maybe extended)
            if (state.bid_count, state.current_bid, end) != \
                    (r["bid_count"], r["current_bid"], r["end_utc"]):
                changed.append(Snapshot(*key, now, state.bid_count, state.current_bid, end, state.status))
            continue
        if state.status == LIVE_STATUS:
            if now < end + SETTLE:
                continue                   # the clock just passed: read the final next sweep
            # The status code can stay STA for 15+ minutes after the clock. The
            # clock did not move, so the bid is final; the bidbox flag says if
            # the reserve was met.
            outcome = "reserve_not_met" if raw.get("isReserveNotMet") and state.bid_count \
                else close_outcome(None, state.bid_count)
        else:
            outcome = close_outcome(state.status, state.bid_count)
            if outcome == "reserve_not_met" and not state.bid_count:
                outcome = "no_bid"         # CNB on a lot nobody bid on is not a missed reserve
        record_outcome(key, outcome, state.current_bid, state.bid_count, end, True)
        rep.finalized += 1
    apply_live(site, changed)
    rep.changed = len(changed)
    return rep


def run(adapter, *, seconds: float, interval: float = 60.0, site: str = "govdeals") -> None:  # pragma: no cover
    """Sweep every `interval` seconds for `seconds`. A failed sweep is logged and skipped."""
    stop = time.monotonic() + seconds
    checked: dict = {}
    while True:
        started = time.monotonic()
        now = datetime.now().astimezone()
        try:
            print(now.strftime("%H:%M:%S"), sweep_once(adapter, now, site=site, checked=checked), flush=True)
        except Exception as e:
            print(f"[live] sweep failed, nothing written: {e!r}", flush=True)
        for k in [k for k, t in checked.items() if now - t > timedelta(hours=2)]:
            del checked[k]
        wait = max(interval - (time.monotonic() - started), 0)
        if time.monotonic() + wait >= stop:
            return
        time.sleep(wait)
