"""Self-contained geo helpers for the alert matcher (BLACKWHOLE-10).

The CRM resolves a zip/state to lat-lon with `pgeocode` and measures distance
with a haversine (`geo_utils.zip_to_latlon` / `haversine_miles`). That code is
NOT vendored into this repo, so this module reimplements the small slice the
blast needs:

  - `haversine_miles(...)` — great-circle distance, pure Python.
  - `resolve_latlon(zip_code, state)` — best-effort coordinates + a *precision*
    tag (`'zip' | 'state' | None`).
  - `resolve_place(city, state, zip_code)` — the coarser ladder the public map
    pins use (`'city' | 'zip' | 'state' | None`), city first so a pin is never
    more precise than a city. `city_latlon` and `parse_place` back it.

`pgeocode` supplies the city and zip coordinates. It is a declared dependency,
but every call stays guarded: if it is missing we fall back to a built-in state
centroid table, so matching still works at state precision. The matcher degrades
honestly when precision is coarse (see `matcher.match_lot`).

Nothing here touches the network at import time. `pgeocode` is NOT bundled with
its data: constructing `Nominatim("us")` downloads the GeoNames US dataset into
`~/.cache/pgeocode` on first use (one network fetch per container/machine), then
reads it offline forever after. That first call is why the web app pre-warms
`_pgeocode_us()` on startup instead of paying for it inside a request.
"""
from __future__ import annotations

import logging
import math
import re
import time
from functools import lru_cache

log = logging.getLogger(__name__)

# ── state centroids (approx geographic center, WGS84) ───────────────────────
# Enough for a state-precision fallback when a zip can't be resolved. Values are
# rounded; state-precision matching is intentionally coarse (±200 mi noise, per
# the PRD) and we never present these as exact.
STATE_CENTROIDS: dict[str, tuple[float, float]] = {
    "AL": (32.806, -86.791), "AK": (61.370, -152.404), "AZ": (33.729, -111.431),
    "AR": (34.970, -92.373), "CA": (36.116, -119.682), "CO": (39.059, -105.311),
    "CT": (41.598, -72.755), "DE": (39.319, -75.507), "DC": (38.897, -77.026),
    "FL": (27.766, -81.687), "GA": (33.040, -83.643), "HI": (21.094, -157.498),
    "ID": (44.240, -114.478), "IL": (40.349, -88.986), "IN": (39.849, -86.258),
    "IA": (42.011, -93.210), "KS": (38.526, -96.726), "KY": (37.668, -84.670),
    "LA": (31.169, -91.867), "ME": (44.693, -69.381), "MD": (39.064, -76.802),
    "MA": (42.230, -71.530), "MI": (43.326, -84.536), "MN": (45.694, -93.900),
    "MS": (32.741, -89.678), "MO": (38.456, -92.288), "MT": (46.921, -110.454),
    "NE": (41.125, -98.268), "NV": (38.313, -117.055), "NH": (43.452, -71.564),
    "NJ": (40.298, -74.521), "NM": (34.841, -106.248), "NY": (42.166, -74.948),
    "NC": (35.630, -79.806), "ND": (47.528, -99.784), "OH": (40.389, -82.764),
    "OK": (35.565, -96.929), "OR": (44.572, -122.071), "PA": (40.590, -77.209),
    "RI": (41.680, -71.512), "SC": (33.856, -80.945), "SD": (44.299, -99.438),
    "TN": (35.747, -86.692), "TX": (31.055, -97.563), "UT": (40.150, -111.862),
    "VT": (44.045, -72.710), "VA": (37.769, -78.170), "WA": (47.400, -121.490),
    "WV": (38.491, -80.954), "WI": (44.268, -89.616), "WY": (42.756, -107.302),
}

EARTH_RADIUS_MILES = 3958.7613


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in miles between two lat-lon points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


_STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA",
    "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
    "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC",
}


def _norm_state(state: str | None) -> str | None:
    """Normalize a state to its 2-letter code, or None if it isn't one.

    Accepts both spellings because `inventory.state` is inconsistent: some rows
    carry "ID", others "Idaho". Case and repeated whitespace don't matter.
    """
    s = " ".join((state or "").split())
    code = s.upper()
    if code not in STATE_CENTROIDS:
        code = _STATE_NAMES.get(s.lower(), "")
    return code if code in STATE_CENTROIDS else None


# Only a *successful* Nominatim is cached. `lru_cache` used to memoise the None
# too, so one flaky first call (the GeoNames download failing on a cold Render
# boot) pinned every pin in the process to a state centroid until a redeploy.
_NOMI = None
_NOMI_FAILED_AT: float = 0.0
_NOMI_RETRY_SEC = 60.0


def _pgeocode_us():
    """Return the cached pgeocode US nominatim, or None if it is unavailable.

    Import + construction are lazy and guarded: the package is optional and its
    dataset download can fail. A failure is NOT memoised — it is retried, at
    most once every `_NOMI_RETRY_SEC`, so a transient outage costs coarse pins
    for a minute rather than for the life of the process.
    """
    global _NOMI, _NOMI_FAILED_AT
    if _NOMI is not None:
        return _NOMI
    if _NOMI_FAILED_AT and (time.monotonic() - _NOMI_FAILED_AT) < _NOMI_RETRY_SEC:
        return None
    try:
        import pgeocode  # type: ignore
        _NOMI = pgeocode.Nominatim("us")
    except Exception as e:  # noqa: BLE001 — absent package or a failed download
        _NOMI_FAILED_AT = time.monotonic()
        log.warning("pgeocode unavailable: %r — pins fall back to state centroids", e)
        return None
    _NOMI_FAILED_AT = 0.0
    return _NOMI


def _zip_latlon(zip_code: str | None) -> tuple[float, float] | None:
    z = (zip_code or "").strip()[:5]
    if len(z) != 5 or not z.isdigit():
        return None
    nomi = _pgeocode_us()
    if nomi is None:
        return None
    try:
        rec = nomi.query_postal_code(z)
        lat, lon = float(rec["latitude"]), float(rec["longitude"])
    except Exception:
        return None
    if math.isnan(lat) or math.isnan(lon):
        return None
    return (lat, lon)


def zip_city_state(zip_code: str | None) -> tuple[str | None, str | None]:
    """5-digit ZIP -> (city, 2-letter state) from the same offline GeoNames table.
    (None, None) when the ZIP is unknown or pgeocode is unavailable. Never raises."""
    z = re.sub(r"\D", "", zip_code or "")[:5]
    nomi = _pgeocode_us() if len(z) == 5 else None
    if nomi is None:
        return (None, None)
    try:
        rec = nomi.query_postal_code(z)
        city, state = rec["place_name"], rec["state_code"]
    except Exception:  # noqa: BLE001
        return (None, None)
    city = city.strip() if isinstance(city, str) and city.strip() else None
    return (city, _norm_state(state) if isinstance(state, str) else None)


def resolve_latlon(
    zip_code: str | None, state: str | None
) -> tuple[float | None, float | None, str | None]:
    """Best-effort coordinates for a zip/state pair.

    Returns ``(lat, lon, precision)`` where precision is:
      - ``'zip'``   — resolved from the 5-digit zip (needs `pgeocode`),
      - ``'state'`` — fell back to the state centroid,
      - ``None``    — nothing resolvable (no coords).

    Mirrors the CRM's `record_latlon` ladder (zip → state centroid → none).
    """
    hit = _zip_latlon(zip_code)
    if hit is not None:
        return (hit[0], hit[1], "zip")
    st = _norm_state(state)
    if st is not None:
        lat, lon = STATE_CENTROIDS[st]
        return (lat, lon, "state")
    return (None, None, None)



@lru_cache(maxsize=2048)
def city_latlon(city: str | None, state: str | None) -> tuple[float, float] | None:
    """City centroid from pgeocode's offline GeoNames (median of the city's zip rows).

    The match must be exact on both the 2-letter state and the (case-insensitive)
    place name. `query_location` is fuzzy, so a near-miss like "Meridian, ID" can
    come back as rows for *Boise*; pinning those would put a lot in the wrong
    city under a `'city'` precision label. Anything short of an exact match is
    None, and `resolve_place` drops to the zip/state rung instead.
    """
    st = _norm_state(state)
    name = (city or "").strip()
    if not name or st is None:
        return None
    nomi = _pgeocode_us()
    if nomi is None:
        return None
    try:
        # top_k is a hard cap on candidates, ranked by pgeocode's fuzzy score.
        # A name shared across many states ("Charleston", "Springfield") can push
        # the state we want past a small cap, costing the pin; 200 is wide enough
        # and costs nothing — the exact state+name filter below does the real work.
        df = nomi.query_location(name, top_k=200)
    except Exception as e:  # noqa: BLE001 — pgeocode raises on odd input; treat as miss
        log.debug("pgeocode query_location(%r) failed: %r", name, e)
        return None
    if df is None or df.empty:
        return None
    hit = df[(df["state_code"] == st) & (df["place_name"].str.lower() == name.lower())]
    if hit.empty:
        return None
    return (float(hit["latitude"].median()), float(hit["longitude"].median()))


def resolve_place(
    city: str | None, state: str | None, zip_code: str | None
) -> tuple[float | None, float | None, str | None]:
    """Public-map ladder: city centroid → zip centroid → state centroid → none.

    City first on purpose: pins must never be more precise than a city.
    """
    hit = city_latlon(city, state)
    if hit is not None:
        return (hit[0], hit[1], "city")
    lat, lon, prec = resolve_latlon(zip_code, state)
    return (lat, lon, prec)


_ZIP_RE = re.compile(r"\b(\d{5})\b")


def parse_place(text: str | None) -> tuple[str | None, str | None, str | None]:
    """Free text ("Boise, ID", "83702", "Boise ID 83702") → (city, state, zip)."""
    s = (text or "").strip()
    if not s:
        return (None, None, None)
    zip_code = None
    m = _ZIP_RE.search(s)
    if m:
        zip_code = m.group(1)
        s = (s[:m.start()] + s[m.end():]).strip(" ,")
    parts = [p.strip() for p in re.split(r"[,\s]+", s) if p.strip()]
    state = None
    city_parts = parts
    # Two words before one: the tail of "West Virginia" is itself a state name,
    # so a greedy one-word match would read it as Virginia.
    for n in (2, 1):
        if len(parts) < n:
            continue
        cand = _norm_state(" ".join(parts[-n:]))
        if cand:
            state, city_parts = cand, parts[:-n]
            break
    city = " ".join(city_parts).strip() or None
    return (city, state, zip_code)
