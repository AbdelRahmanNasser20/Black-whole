"""Real estate: the category's native codes, the sub-category rules (titles are
real GovDeals titles read on 2026-12-10), the SQL twin, and the no-score rule."""
import re
from pathlib import Path

import pytest

from deals import auction_comps, real_estate
from deals.categories import canonical_category

MIGRATION = Path(__file__).resolve().parents[2] / "scripts" / "sql" / "039_real_estate_category.sql"


# ── the category ─────────────────────────────────────────────────────────────

def test_real_estate_codes_are_their_own_category_not_vehicles():
    for code in ("84", "956", "958", "959", "95A", "95B", "95C", "95E", "95F", "95G", "95H"):
        assert canonical_category(code) == "real_estate", code
    assert canonical_category(" 95f ") == "real_estate"          # the same clean-up as every other code


def test_the_95_neighbours_keep_their_category():
    assert canonical_category("95") == "tools_shop"             # Welding
    assert canonical_category("95N") == "vehicles"              # School Bus
    assert canonical_category("95R") == "vehicles"              # Transit Bus
    assert canonical_category("957") != "real_estate"           # "Buildings" = sheds and carports (goods)
    assert canonical_category("980") != "real_estate"           # Portable buildings


def test_a_title_alone_never_makes_a_lot_real_estate():
    # General Merchandise rows seen in prod: "Insect Killer for 1 Acre", "Real Estate Sign Posts".
    assert canonical_category("266") == "general_merchandise"
    assert not real_estate.is_code("266") and not real_estate.is_code(None) and not real_estate.is_code("")


def test_the_migration_backfills_exactly_the_code_set():
    sql = MIGRATION.read_text()
    listed = re.search(r"native_category_id\)\) IN \(([^)]*)\)", sql).group(1)
    assert {c.strip().strip("'") for c in listed.split(",")} == set(real_estate.CODES)
    assert "CREATE" not in sql and "ALTER" not in sql            # data only: the sub-category is not stored


# ── the sub-category ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("title,code,want", [
    # land
    ("306 Wellington St Bessemer, AL 35020 / .15 Acres Vacant Land", "84", "land"),
    ("1711 50th Street, Birmingham AL, 35208 / Vacant Lot", "84", "land"),
    ("Finance This 0.25 Acre Lot In The Scenic Community Of Fairfield Bay AR", "84", "land"),
    ("Near Los Lunas- 0.50acre lot near new Facebook data center", "95C", "land"),
    ("Huge 80ac  of Unrestricted Land in Chaves County NM. Seller Financing! No Credit Check!!", "956", "land"),
    ("(0.22 Ac) City Lot in Belleville, IL", "95F", "land"),
    ("TAX DEED: TITLE: 1029 S 10th St, Terre Haute, IN 47807 – Vacant Residential Lot – As-Is", "95A", "land"),
    ("2.89ac undeveloped Commercial lot with highway frontage - 14350 Yemassee Hwy", "958", "land"),
    ("OWNER-FINANCED: California City, CA - Prime Home Site w/ Only $250 Down!", "956", "land"),
    ("Finance 2 Commercial lots near Marina Island AR", "84", "land"),
    # the "Vacant Land" code wins over a title that talks about homes
    ("Build Your Dream Home or Vacation Rental in a Lake Community - Poconos - Priced to sell", "95F", "land"),
    ("Homosassa, Florida - Res Lot - Mobile Homes Allowed - Near Homosassa Springs!", "95F", "land"),
    ("0.26 Acre Multi-Family Zoned Lot in California City, CA – APN 205-272-29", "95F", "land"),
    # sellers file vacant lots under the house codes: the title wins there
    ("Vacant land in Edmonds, Washington", "959", "land"),
    ("Large 50 X 100 Sq ft (0.11 Ac) Lot in Carmi, IL", "95B", "land"),
    # house
    ("51 X 174 Sq ft (0.20 Ac) Single Family House in Carmi, IL", "95B", "house"),
    ("Rental or Flip: 2 Bed, 1 Bath Front-Porch Home Near Shawnee National Forest | Harrisburg, IL", "95B", "house"),
    ("5426 N. Otto Lane, Spokane, Washington - 3 Bed, 2 Bath House", "95G", "house"),
    ("1 Parcel - 5 Dwellings - Sold As a Package - 30 00 12 3 033 009.000", "95A", "house"),
    ("Attention Investors:  2-Bed Fixer on Corner Lot in Harrisburg IL – Great Rental or Flip", "95B", "house"),
    ("Investor Special — 4BR Single Family Home - Flint, Michigan", "95B", "house"),
    ("4505 Example St. Anytown, IL 62000", "95B", "house"),              # no title words: the code says house
    # commercial
    ("7 Railroad Ave N, Yemassee, SC - Commercial Lot w/ Building", "958", "commercial"),
    ("Commercial Property with 2 Upstairs Apartments in Crockett, California", "958", "commercial"),
    ("3,612sqft Commercial Space in Tonopah, Nevada", "958", "commercial"),
    ("Former State Patrol Building in Fond du lac, WI on 4.292 Acres", "84", "commercial"),
    ("Church Building in Central Illinois", "95B", "commercial"),
    ("Historic Jailhouse - 32 Railroad Ave S, Yemassee, South Carolina", "958", "commercial"),   # code, not "house"
    # other: nothing says what it is
    ("Tax Lien Certificate Sale - 508 NW 15TH AVE., FORT LAUDERDALE, FL  33311", "95H", "other"),
    ("Tax Lien Certificate for 1226 Harbour Vista Ct., Punta Gorda 33983", "95H", "other"),
    ("TAX DEED: 2027 Ash St, Terre Haute, IN 47805 – Real Property – As-Is", "95A", "other"),
    ("1140 Wood St Jackson, MS 39203", "95A", "other"),
    ("517 Xavier St Birmingham, AL", "84", "other"),
    ("", "84", "other"),
    (None, None, "other"),
])
def test_subcategory_rules(title, code, want):
    assert real_estate.subcategory(title, code) == want


def test_subcategory_is_always_on_the_closed_list():
    assert real_estate.SUBCATEGORIES == ("land", "house", "commercial", "other")
    for title in ("x", "House", "LAND", "Warehouse", "tax lien", "🏡"):
        for code in (None, "", "95F", "958", "ZZZ"):
            assert real_estate.subcategory(title, code) in real_estate.SUBCATEGORIES


def test_sql_twin_has_the_same_rules_in_the_same_order():
    expr, args = real_estate.subcategory_sql()
    assert expr.startswith("CASE WHEN ") and expr.endswith("ELSE 'other' END")
    assert expr.count("%s") == len(args) == len(real_estate._RULES)
    whens = re.findall(r"WHEN (.+?) THEN '(\w+)'", expr)
    assert [sub for _cond, sub in whens] == [sub for _kind, sub, _arg in real_estate._RULES]
    for (cond, _sub), (kind, _s, rule), arg in zip(whens, real_estate._RULES, args):
        if kind == "title":
            assert "title" in cond and "~*" in cond
            # Postgres reads `\b` as backspace: the SQL form must use `\y`, and nothing else differs.
            assert "\\b" not in arg and arg.replace("\\y", "\\b") == rule
        else:
            assert "native_category_id" in cond and arg == sorted(rule)
    assert all(code in real_estate.CODES for kind, _s, rule in real_estate._RULES if kind == "code" for code in rule)


def test_sql_twin_takes_other_column_names():
    expr, _ = real_estate.subcategory_sql("d.title", "d.native_category_id")
    assert "COALESCE(d.title, '')" in expr and "d.native_category_id" in expr


# ── no Flip Score for real estate ────────────────────────────────────────────

def _sales(matcher, title, category, n=12, price=3000.0):
    for i in range(n):
        matcher.add_sale(title=title, category=category, price=price + i, age_days=5 + i)


def test_real_estate_never_gets_a_score_even_with_perfect_comps():
    title = "0.25 Acre Lot Near The Ozarks In Cherokee Village Arkansas"
    m = auction_comps.Matcher()
    m.add_lot("land", title=title, category="real_estate", bid=100.0)
    m.add_lot("truck", title="2015 Ford F-150 XL Pickup Truck", category="vehicles", bid=100.0)
    _sales(m, title, "real_estate")
    _sales(m, "2015 Ford F-150 XL Pickup Truck", "vehicles")
    out = m.results()
    assert "land" not in out and "truck" in out
    assert "real_estate" in auction_comps.NO_SCORE_CATEGORIES


def test_comps_never_cross_categories():
    # The same words in another category are not a comp: land is never priced from goods.
    m = auction_comps.Matcher()
    m.add_lot("goods", title="Dynatrap Insect Killer 1 Acre Outdoor Trap", category="general_merchandise", bid=5.0)
    _sales(m, "Dynatrap Insect Killer 1 Acre Outdoor Trap", "vehicles")
    assert m.results() == {}
