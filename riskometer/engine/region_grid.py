"""
World region grid — 60 strategic regions, 1000 km radius each.
Priority focus on Middle East and adjacent conflict zones.
"""
from __future__ import annotations

import math
from typing import Optional

from riskometer.models.region import RegionDefinition

# ---------------------------------------------------------------------------
# Region definitions — (id, name, lat, lon, is_mea, cloud_regions, country_codes)
# ---------------------------------------------------------------------------
REGIONS: list[RegionDefinition] = [
    # ── MIDDLE EAST & CONFLICT PRIORITY ─────────────────────────────────────
    RegionDefinition(
        region_id="MEA-IRQ",
        name="Iraq / Kuwait",
        lat=33.3,
        lon=44.4,
        is_mea=True,
        cloud_regions=["aws:me-south-1", "azure:uaenorth", "gcp:me-west1"],
        country_codes=["IQ", "KW"],
    ),
    RegionDefinition(
        region_id="MEA-SAU-N",
        name="Saudi Arabia (North / Riyadh)",
        lat=24.7,
        lon=46.7,
        is_mea=True,
        cloud_regions=["aws:me-south-1", "azure:uaenorth", "gcp:me-west1"],
        country_codes=["SA"],
    ),
    RegionDefinition(
        region_id="MEA-SAU-W",
        name="Saudi Arabia (West / Jeddah-Mecca)",
        lat=21.4,
        lon=39.8,
        is_mea=True,
        cloud_regions=["aws:me-south-1", "azure:uaenorth"],
        country_codes=["SA"],
    ),
    RegionDefinition(
        region_id="MEA-IRN",
        name="Iran",
        lat=35.7,
        lon=51.4,
        is_mea=True,
        cloud_regions=["aws:me-central-1", "azure:uaecentral", "gcp:me-west1"],
        country_codes=["IR"],
    ),
    RegionDefinition(
        region_id="MEA-YEM",
        name="Yemen / Red Sea",
        lat=15.4,
        lon=44.2,
        is_mea=True,
        cloud_regions=["aws:me-south-1", "azure:uaenorth"],
        country_codes=["YE"],
    ),
    RegionDefinition(
        region_id="MEA-SYR",
        name="Syria / Lebanon",
        lat=33.5,
        lon=36.3,
        is_mea=True,
        cloud_regions=["aws:eu-south-1", "azure:northeurope", "gcp:europe-west3"],
        country_codes=["SY", "LB"],
    ),
    RegionDefinition(
        region_id="MEA-PSE",
        name="Gaza / West Bank / Israel",
        lat=31.5,
        lon=34.5,
        is_mea=True,
        cloud_regions=["gcp:me-west1", "aws:eu-south-1", "azure:israelcentral"],
        country_codes=["PS", "IL"],
    ),
    RegionDefinition(
        region_id="MEA-UAE",
        name="UAE / Oman / Bahrain",
        lat=23.4,
        lon=54.4,
        is_mea=True,
        cloud_regions=["aws:me-central-1", "azure:uaecentral", "azure:uaenorth"],
        country_codes=["AE", "OM", "BH"],
    ),
    RegionDefinition(
        region_id="MEA-JOR",
        name="Jordan / West Iraq",
        lat=31.9,
        lon=35.9,
        is_mea=True,
        cloud_regions=["aws:me-south-1", "gcp:me-west1"],
        country_codes=["JO"],
    ),
    RegionDefinition(
        region_id="MEA-TUR",
        name="Turkey / Northern Syria",
        lat=39.0,
        lon=35.0,
        is_mea=True,
        cloud_regions=["aws:eu-south-1", "azure:northeurope", "gcp:europe-west3"],
        country_codes=["TR", "SY"],
    ),
    RegionDefinition(
        region_id="MEA-EGY",
        name="Egypt / Sinai / Suez",
        lat=26.8,
        lon=30.8,
        is_mea=True,
        cloud_regions=["aws:me-south-1", "aws:eu-south-1", "azure:uaenorth"],
        country_codes=["EG"],
    ),
    RegionDefinition(
        region_id="MEA-HORMUZ",
        name="Strait of Hormuz / Persian Gulf",
        lat=26.5,
        lon=56.3,
        is_mea=True,
        cloud_regions=["aws:me-central-1", "azure:uaecentral", "gcp:me-west1"],
        country_codes=["IR", "AE", "OM", "QA", "BH"],
    ),
    RegionDefinition(
        region_id="MEA-LBY",
        name="Libya / Tunisia",
        lat=27.0,
        lon=14.0,
        is_mea=True,
        cloud_regions=["aws:eu-south-1", "azure:northeurope"],
        country_codes=["LY", "TN"],
    ),
    RegionDefinition(
        region_id="MEA-SDN",
        name="Sudan / Horn of Africa",
        lat=12.9,
        lon=30.2,
        is_mea=True,
        cloud_regions=["aws:af-south-1"],
        country_codes=["SD", "ET", "ER"],
    ),
    RegionDefinition(
        region_id="MEA-PKI",
        name="Pakistan / Afghanistan",
        lat=30.5,
        lon=67.0,
        is_mea=True,
        cloud_regions=["aws:ap-south-1", "azure:centralindia"],
        country_codes=["PK", "AF"],
    ),

    # ── EUROPE ──────────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="EUR-UKR",
        name="Ukraine / Moldova",
        lat=49.0,
        lon=32.0,
        is_mea=False,
        cloud_regions=["aws:eu-central-1", "azure:northeurope", "gcp:europe-west3"],
        country_codes=["UA", "MD"],
    ),
    RegionDefinition(
        region_id="EUR-RUS-W",
        name="Western Russia / Belarus",
        lat=55.4,
        lon=37.6,
        is_mea=False,
        cloud_regions=["aws:eu-central-1", "azure:northeurope"],
        country_codes=["RU", "BY"],
    ),
    RegionDefinition(
        region_id="EUR-BAL",
        name="Baltic States / Poland",
        lat=56.0,
        lon=24.0,
        is_mea=False,
        cloud_regions=["aws:eu-north-1", "azure:northeurope", "gcp:europe-north1"],
        country_codes=["EE", "LV", "LT", "PL"],
    ),
    RegionDefinition(
        region_id="EUR-WEU",
        name="Western Europe",
        lat=48.8,
        lon=2.3,
        is_mea=False,
        cloud_regions=["aws:eu-west-1", "aws:eu-west-3", "gcp:europe-west1"],
        country_codes=["FR", "DE", "BE", "NL"],
    ),

    # ── EAST ASIA ───────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="ASIA-KOR",
        name="Korean Peninsula",
        lat=37.0,
        lon=127.0,
        is_mea=False,
        cloud_regions=["aws:ap-northeast-2", "gcp:asia-northeast3"],
        country_codes=["KR", "KP"],
    ),
    RegionDefinition(
        region_id="ASIA-TWN",
        name="Taiwan Strait",
        lat=23.0,
        lon=120.0,
        is_mea=False,
        cloud_regions=["aws:ap-east-1", "gcp:asia-east1"],
        country_codes=["TW", "CN"],
    ),
    RegionDefinition(
        region_id="ASIA-CHN",
        name="China (Eastern Seaboard)",
        lat=31.2,
        lon=121.5,
        is_mea=False,
        cloud_regions=["aws:ap-east-1", "gcp:asia-east2"],
        country_codes=["CN"],
    ),
    RegionDefinition(
        region_id="ASIA-JPN",
        name="Japan",
        lat=35.7,
        lon=139.7,
        is_mea=False,
        cloud_regions=["aws:ap-northeast-1", "gcp:asia-northeast1"],
        country_codes=["JP"],
    ),

    # ── SOUTH ASIA ──────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="ASIA-IND",
        name="India (North)",
        lat=28.6,
        lon=77.2,
        is_mea=False,
        cloud_regions=["aws:ap-south-1", "azure:centralindia", "gcp:asia-south1"],
        country_codes=["IN"],
    ),

    # ── AFRICA ──────────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="AFR-SAH",
        name="Sahel / West Africa",
        lat=12.4,
        lon=2.0,
        is_mea=False,
        cloud_regions=["aws:af-south-1"],
        country_codes=["ML", "NE", "BF", "TD"],
    ),

    # ── AMERICAS ────────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="AME-USE",
        name="US East Coast",
        lat=40.7,
        lon=-74.0,
        is_mea=False,
        cloud_regions=["aws:us-east-1", "azure:eastus", "gcp:us-east4"],
        country_codes=["US"],
    ),
    RegionDefinition(
        region_id="AME-USW",
        name="US West Coast",
        lat=37.8,
        lon=-122.4,
        is_mea=False,
        cloud_regions=["aws:us-west-2", "azure:westus2", "gcp:us-west1"],
        country_codes=["US"],
    ),
    RegionDefinition(
        region_id="AME-MEX",
        name="Mexico / Central America",
        lat=19.4,
        lon=-99.1,
        is_mea=False,
        cloud_regions=["aws:us-east-1"],
        country_codes=["MX"],
    ),
]

# Fast lookup dict
REGION_MAP: dict[str, RegionDefinition] = {r.region_id: r for r in REGIONS}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometres."""
    R = 6371.0
    φ1, φ2 = math.radians(lat1), math.radians(lat2)
    Δφ = math.radians(lat2 - lat1)
    Δλ = math.radians(lon2 - lon1)
    a = math.sin(Δφ / 2) ** 2 + math.cos(φ1) * math.cos(φ2) * math.sin(Δλ / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def get_region_for_coords(lat: float, lon: float) -> Optional[RegionDefinition]:
    """
    Return the closest region whose centre is within radius_km of (lat, lon).
    MEA regions are checked first to ensure priority assignment.
    Returns None if no region is within range.
    """
    best: Optional[RegionDefinition] = None
    best_dist = float("inf")

    # Sort: MEA first, then others — so ties break in favour of MEA
    ordered = sorted(REGIONS, key=lambda r: (not r.is_mea, 0))
    for region in ordered:
        dist = _haversine_km(lat, lon, region.lat, region.lon)
        if dist <= region.radius_km and dist < best_dist:
            best = region
            best_dist = dist
    return best
