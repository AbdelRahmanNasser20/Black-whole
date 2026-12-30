import pytest

from deals.quantity import lot_quantity, unit_price


def test_named_patterns_from_real_titles():
    assert lot_quantity("Lot of (30) Lenovo Thinkpads T460") == (30, "title")
    assert lot_quantity("Lot of 6 - Three Dell Monitors And Three Keyboards") == (6, "title")
    assert lot_quantity("One lot of 4 recliners") == (4, "title")
    assert lot_quantity("Pallet Lot of Approx 16 Flat Screen Televisions") == (16, "title")


def test_no_blind_integer_fallback():
    assert lot_quantity("2009 Ford F550 Regular Cab") == (1, "default")
    assert lot_quantity("UMF Medical 8678 Power Phlebotomy Chair") == (1, "default")
    assert lot_quantity(None) == (1, "default")


def test_description_window_is_second_source():
    assert lot_quantity("HP Servers", "Rack pull. Qty: 12 units, tested.") == (12, "description")


def test_thousands_separator():
    assert lot_quantity("Lot of 2,100 folding tables") == (2100, "title")


def test_unit_price():
    assert unit_price(300.0, 30) == 10.0
    assert unit_price(300.0, 0) == 300.0
    assert unit_price(None, 5) is None


# ── the public "biggest lots first" sort ranks on lot_quantity: the known traps ──
@pytest.mark.parametrize("title,want", [
    ("Lot of 50 Black stackable chairs", (50, "title")),
    ("(42) Double Padded Stackable Chairs", (42, "title")),
    ("(13) Metal Stacking Chairs", (13, "title")),
    ("Stackable Eggshell Sled Chairs - Lot of 15", (15, "title")),
    ("Lot of 2 Massage Chair", (2, "title")),
    ("Lot of 2", (2, "title")),
    ("table with 4 chairs", (4, "title")),
    ("100 chairs", (100, "title")),
    # a dollar amount is a price, never a count
    ("$100 Chairs", (1, "default")),
    ("$1,250 chairs", (1, "default")),
    ("$40 chairs lot", (1, "default")),
    ("$100 VINGLI 2-Pcs Chairs", (1, "default")),
    ("$100 - 2 chairs", (2, "title")),
    ("$1,200 worth of 40 chairs", (40, "title")),
    # no count stated in a shape we trust: unknown, so it sorts after the stated ones
    ("100-Pc Chair Covers", (1, "default")),
    ("Set of 6", (1, "default")),
    ("X35 UNITS", (1, "default")),
    ("100 Miniature Red Wooden Muskoka Chairs", (1, "default")),
    ("Enea Lottus Designer Chair", (1, "default")),
    ("Folding Wheelchair Ramp", (1, "default")),
    ("Chair Model 5500", (1, "default")),
])
def test_lot_quantity_on_the_search_noise_titles(title, want):
    assert lot_quantity(title) == want


# ── seating_count: the rank-only count for "N <a few words> chairs" (never shown, never a $/unit) ──
@pytest.mark.parametrize("title,want", [
    ("#4142942 - 40 Black Banquet Chairs - Lot B", 40),
    ("#4142963 - 19 Yellow Banquet Chairs - Lot F", 19),
    ("4 Folding Chairs", 4),
    ("150 Student Chairs", 150),
    ("1,250 Blue Banquet Chairs", 1250),
    ("(35) Grey Padded Stack Chairs", 35),
    # not a count
    ("$195 VINGLI Folding Chairs, 350 lb, 10-Pack, White", None),
    ("$100 VINGLI 2-Pcs Folding Adirondack Chairs Black", None),
    ("2009 Ford chairs", None),                       # 4 digits with no comma: a year or a model
    ("HON 4070 series chairs", None),
    ("Winco 653 Chair Recliner", None),               # singular: a model number
    ("Room 204 office chairs", None),
    ("Bldg 12 stack chairs", None),
    ("Lot #17 folding chairs", None),
    ('60" Round Tables and Padded Chairs', None),
    ("VEVOR Folding Chair Cover 30pc Set White Fabric", None),
    ("Enea Lottus Designer Chair", None),
    ("", None), (None, None),
])
def test_seating_count(title, want):
    from deals.quantity import seating_count
    assert seating_count(title) == want
