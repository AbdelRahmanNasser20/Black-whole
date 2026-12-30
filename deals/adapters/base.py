from typing import Protocol, Iterator, runtime_checkable
from datetime import datetime, timezone as _tz
from deals.models import Lot, Snapshot

@runtime_checkable
class SiteAdapter(Protocol):
    site: str
    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None) -> Iterator[Lot]: ...
    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]: ...
    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]: ...


# ── shared by the adapter bases (auctionmethod, auctioneersoftware, gcsurplus) ──
#
# Exception vocabulary of those three bases (deals.cli and recorder/canary.py read it):
#   * RuntimeError, the exact type = BLOCKED. The site refused us: 401/403/429, a
#     redirect we do not follow, a 200 challenge or login page. The run stops at that
#     request; nothing more is asked of the host. Never a subclass: the canary tests
#     `type(error) is RuntimeError`, and a block must not start the fix agent.
#   * ValueError out of discover() / a page parser = CHANGED. The site answered but
#     the document is not the shape we read (no listing markup, "N lots" with none
#     readable, a cut-off page, every lot garbled). The CLI exits non-zero.
#   * ValueError out of the record → Lot conversion = ONE GARBLED LOT. It never
#     leaves the adapter: discover() prints "skipping bad <site> lot" and goes on.
#   * requests.RequestException = transport (timeout, reset, 404/5xx). Not retried.
import math as _math
import re as _re

_US_AMOUNT_RE = _re.compile(r"\$?\s?((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)")
_CHALLENGE_RE = _re.compile(
    r"/cdn-cgi/challenge-platform/|<title>\s*Just a moment|challenge-error-text"
    r"|errors\.edgesuite\.net|_Incapsula_Resource", _re.I)
_PASSWORD_INPUT_RE = _re.compile(r"<input\b[^>]*\btype=[\"']?password", _re.I)


def us_amount(v) -> float:
    """A US-format amount → float: 5, 5.5, "5.00", "$1,250.00". ValueError for
    anything else: a bool, a negative, NaN/Infinity, a decimal comma ("120,00 $"),
    "1e3", "1_000", a currency word, digits that are not ASCII."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"not an amount: {v!r}")
    if isinstance(v, str):
        m = _US_AMOUNT_RE.fullmatch(v.strip())
        if not m:
            raise ValueError(f"not a US amount: {v!r}")
        v = m.group(1).replace(",", "")
    try:
        f = float(v)
    except OverflowError:
        raise ValueError(f"amount out of range: {v!r}") from None
    if not _math.isfinite(f) or f < 0:
        raise ValueError(f"negative or non-finite amount: {v!r}")
    return f


def refusal_page(html) -> str | None:
    """Why a 200 answer is a refusal, or None. Conservative: a CDN challenge marker
    (Cloudflare, Akamai, Imperva) or a password field. The caller asks only for a
    page that does NOT hold the markup it expected, so a real listing never matches."""
    text = html if isinstance(html, str) else ""
    if _CHALLENGE_RE.search(text):
        return "challenge page"
    if _PASSWORD_INPUT_RE.search(text):
        return "login page"
    return None


def existing_wall_time(naive: datetime, zone) -> datetime:
    """``naive`` read in ``zone``, aware. ValueError for a wall time that does not
    exist there (02:30 on the day the clocks go forward): a site that prints one is
    not in the zone we assume. A repeated hour (clocks go back) reads as its first pass."""
    aware = naive.replace(tzinfo=zone)
    back = aware.astimezone(_tz.utc).astimezone(zone).replace(tzinfo=None)
    if back != naive:
        raise ValueError(f"wall time {naive.isoformat()} does not exist in {zone.key}")
    return aware
