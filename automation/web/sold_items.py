"""Item types for the public sold-price pages (`/sold-prices/{item}`). Pure.

An item is a fixed regex over a lot title plus the categories it may sit in.
The category guard matters: "Dodge Charger" is a car, "charger" is a cable.
A title can match more than one item (a police Explorer is both); that is
right, each page answers its own question. No match = no item, never a guess.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

VEH = ("vehicles",)
IT = ("computers_electronics", "general_merchandise", "other")


@dataclass(frozen=True)
class Item:
    slug: str
    name: str                           # singular, as it reads mid-sentence
    plural: str
    pattern: str
    cats: tuple[str, ...] = ()          # empty = any category
    exclude: str = ""                   # parts and accessories are not the item

    def matches(self, title: str, category: str | None) -> bool:
        if self.cats and category not in self.cats:
            return False
        rx, no = _RX[self.slug]
        return bool(rx.search(title)) and not (no and no.search(title))


_PARTS = r"\b(?:parts?|tires?|wheels?|rims?|bumpers?|seats?|doors?|engine only|hoods?|tailgates?|lights?|manuals?)\b"
_IT_PARTS = r"\b(?:bags?|cases?|carts?|stands?|docks?|docking|chargers?|adapters?|batter(?:y|ies)|keyboards?|mounts?|toner|ink|cartridges?|cabinets?|lockers?)\b"

ITEMS: tuple[Item, ...] = (
    Item("ford-f-150", "Ford F-150", "Ford F-150 trucks", r"\bf-?\s?150\b", VEH, _PARTS),
    Item("ford-f-250", "Ford F-250", "Ford F-250 trucks", r"\bf-?\s?250\b", VEH, _PARTS),
    Item("ford-f-350", "Ford F-350", "Ford F-350 trucks", r"\bf-?\s?350\b", VEH, _PARTS),
    Item("ford-explorer", "Ford Explorer", "Ford Explorers", r"\bford\b.*\b(?:explorer|interceptor utility)\b", VEH, _PARTS),
    Item("ford-crown-victoria", "Ford Crown Victoria", "Ford Crown Victorias", r"\bcrown vic", VEH, _PARTS),
    Item("ford-taurus", "Ford Taurus", "Ford Taurus sedans", r"\btaurus\b", VEH, _PARTS),
    Item("ford-fusion", "Ford Fusion", "Ford Fusion sedans", r"\bford fusion\b", VEH, _PARTS),
    Item("ford-escape", "Ford Escape", "Ford Escapes", r"\bford escape\b", VEH, _PARTS),
    Item("ford-econoline-van", "Ford Econoline van", "Ford Econoline vans", r"\b(?:econoline|ford e-?\s?[1-4]50)\b", VEH, _PARTS),
    Item("ford-transit", "Ford Transit", "Ford Transit vans", r"\bford transit\b", VEH, _PARTS),
    Item("chevrolet-silverado", "Chevrolet Silverado", "Chevrolet Silverado trucks", r"\bsilverado\b", VEH, _PARTS),
    Item("chevrolet-tahoe", "Chevrolet Tahoe", "Chevrolet Tahoes", r"\btahoe\b", VEH, _PARTS),
    Item("chevrolet-express-van", "Chevrolet Express van", "Chevrolet Express vans", r"\bchev\w* express\b", VEH, _PARTS),
    Item("chevrolet-impala", "Chevrolet Impala", "Chevrolet Impalas", r"\bimpala\b", VEH, _PARTS),
    Item("dodge-charger", "Dodge Charger", "Dodge Chargers", r"\bdodge charger\b", VEH, _PARTS),
    Item("dodge-grand-caravan", "Dodge Grand Caravan", "Dodge Grand Caravans", r"\bgrand caravan\b", VEH, _PARTS),
    Item("police-car", "police car", "police cars", r"\b(?:police|interceptor|patrol)\b", VEH, _PARTS),
    Item("school-bus", "school bus", "school buses", r"\b(?:school bus|blue bird|bluebird|thomas built|passenger bus|\bbus\b)", VEH, _PARTS),
    Item("dump-truck", "dump truck", "dump trucks", r"\bdump (?:truck|bed)\b", VEH, _PARTS),
    Item("ambulance", "ambulance", "ambulances", r"\bambulance\b", VEH, _PARTS),
    Item("fire-truck", "fire truck", "fire trucks", r"\b(?:fire (?:truck|engine|apparatus)|pumper)\b", VEH, _PARTS),
    Item("trailer", "trailer", "trailers", r"\btrailers?\b", (), _PARTS + r"|\btrailer (?:hitch|jack|ball)|\b(?:with|w/|and|on) ?(?:a )?trailer\b"),
    Item("golf-cart", "golf cart", "golf carts", r"\b(?:golf cart|club car|e-?z-?go)\b", (), _PARTS),
    Item("forklift", "forklift", "forklifts", r"\b(?:fork ?lifts?|fork truck)\b", (), _PARTS + r"|\b(?:forks|attachment|battery|charger)\b"),
    Item("tractor", "tractor", "tractors", r"\btractors?\b", (), _PARTS + r"|\btractor[- ]trailer|truck tractor|\battachment|\btrailer\b"),
    Item("lawn-mower", "lawn mower", "lawn mowers", r"\bmowers?\b|\bzero[- ]turn\b", (), _PARTS + r"|\b(?:deck only|blades?|attachment)\b"),
    Item("skid-steer", "skid steer", "skid steers", r"\bskid[- ]?steer\b", (), _PARTS + r"|\battachment"),
    Item("generator", "generator", "generators", r"\bgenerators?\b", (), _PARTS),
    Item("air-compressor", "air compressor", "air compressors", r"\bair compressors?\b", (), _PARTS),
    Item("welder", "welder", "welders", r"\bwelders?\b", (), _PARTS),
    Item("laptop", "laptop", "laptops", r"\b(?:laptops?|latitude|thinkpad|elitebook|probook|chromebooks?|macbooks?)\b", IT, _IT_PARTS),
    Item("desktop-computer", "desktop computer", "desktop computers", r"\b(?:desktop (?:computers?|pcs?)|optiplex|elitedesk|prodesk|imac)\b", IT, _IT_PARTS),
    Item("ipad", "iPad", "iPads", r"\bipads?\b", IT, _IT_PARTS),
    Item("iphone", "iPhone", "iPhones", r"\biphones?\b", IT, _IT_PARTS),
    Item("computer-monitor", "computer monitor", "computer monitors", r"\bmonitors?\b", ("computers_electronics",), _IT_PARTS),
    Item("server", "server", "servers", r"\b(?:servers?|poweredge|proliant)\b", ("computers_electronics",), _IT_PARTS + r"|\brack only\b|\bmemory\b"),
    Item("printer", "printer", "printers", r"\b(?:printers?|laserjet|copiers?)\b", (), _IT_PARTS),
    Item("projector", "projector", "projectors", r"\bprojectors?\b", (), _IT_PARTS + r"|\bscreens?\b"),
    Item("camera", "camera", "cameras", r"\bcameras?\b", (), _IT_PARTS),
    Item("office-furniture", "office furniture lot", "office furniture lots", r"\b(?:office furniture|cubicles?|desks?)\b", (), r"\bdesktop\b"),
    Item("filing-cabinet", "filing cabinet", "filing cabinets", r"\b(?:fil(?:e|ing) cabinets?)\b"),
    Item("refrigerator", "refrigerator", "refrigerators", r"\b(?:refrigerators?|fridges?)\b"),
    Item("commercial-oven", "commercial oven", "commercial ovens", r"\b(?:convection ovens?|ovens?)\b", ("kitchen_restaurant",)),
    Item("ice-machine", "ice machine", "ice machines", r"\bice (?:machine|maker)s?\b"),
    Item("treadmill", "treadmill", "treadmills", r"\btreadmills?\b"),
    Item("bicycle", "bicycle", "bicycles", r"\b(?:bicycles?|bikes?)\b", (), r"\b(?:motor|dirt|pit|rack|racks|stationary|exercise|spin|recumbent|parts|upright)\b"),
    Item("knife", "knife lot", "knife lots", r"\b(?:knives|knife)\b"),
    Item("piano", "piano", "pianos", r"\bpianos?\b"),
    Item("floor-scrubber", "floor scrubber", "floor scrubbers", r"\b(?:floor )?scrubbers?\b"),
)
_RX = {i.slug: (re.compile(i.pattern, re.I), re.compile(i.exclude, re.I) if i.exclude else None) for i in ITEMS}
BY_SLUG = {i.slug: i for i in ITEMS}


def classify(title: object, category: str | None) -> list[Item]:
    text = str(title or "")
    return [i for i in ITEMS if i.matches(text, category)]
