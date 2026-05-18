"""
World region grid — 55 strategic regions covering all major cloud infrastructure footprints.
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
        lat=33.3, lon=44.4, is_mea=True,
        cloud_regions=["aws:me-south-1", "azure:uaenorth", "gcp:me-west1"],
        country_codes=["IQ", "KW"],
        min_risk_score=12.0,  # R2 floor — post-IS instability, Iranian influence
    ),
    RegionDefinition(
        region_id="MEA-SAU-N",
        name="Saudi Arabia (North / Riyadh)",
        lat=24.7, lon=46.7, is_mea=True,
        cloud_regions=["aws:me-south-1", "azure:uaenorth", "gcp:me-west1"],
        country_codes=["SA"],
    ),
    RegionDefinition(
        region_id="MEA-SAU-W",
        name="Saudi Arabia (West / Jeddah-Mecca)",
        lat=21.4, lon=39.8, is_mea=True,
        cloud_regions=["aws:me-south-1", "azure:uaenorth"],
        country_codes=["SA"],
    ),
    RegionDefinition(
        region_id="MEA-IRN",
        name="Iran",
        lat=35.7, lon=51.4, is_mea=True,
        cloud_regions=["aws:me-central-1", "azure:uaecentral", "gcp:me-west1"],
        country_codes=["IR"],
        min_risk_score=15.0,  # R2 floor — nuclear standoff, sanctions, proxy war sponsor
    ),
    RegionDefinition(
        region_id="MEA-YEM",
        name="Yemen / Red Sea",
        lat=15.4, lon=44.2, is_mea=True,
        cloud_regions=["aws:me-south-1", "azure:uaenorth"],
        country_codes=["YE"],
        min_risk_score=20.0,  # R2 floor — active Houthi conflict, Red Sea shipping threat
    ),
    RegionDefinition(
        region_id="MEA-SYR",
        name="Syria / Lebanon",
        lat=33.5, lon=36.3, is_mea=True,
        cloud_regions=["aws:eu-south-1", "azure:northeurope", "gcp:europe-west3"],
        country_codes=["SY", "LB"],
        min_risk_score=18.0,  # R2 floor — active Syrian conflict + Hezbollah in Lebanon
    ),
    RegionDefinition(
        region_id="MEA-PSE",
        name="Gaza / West Bank / Israel",
        lat=31.5, lon=34.5, is_mea=True,
        cloud_regions=["gcp:me-west1", "aws:eu-south-1", "azure:israelcentral"],
        country_codes=["PS", "IL"],
        min_risk_score=30.0,  # R3 floor — active war, never below R3
    ),
    RegionDefinition(
        region_id="MEA-UAE",
        name="UAE / Oman / Bahrain",
        lat=23.4, lon=54.4, is_mea=True,
        cloud_regions=["aws:me-central-1", "azure:uaecentral", "azure:uaenorth"],
        country_codes=["AE", "OM", "BH"],
    ),
    RegionDefinition(
        region_id="MEA-JOR",
        name="Jordan / West Iraq",
        lat=31.9, lon=35.9, is_mea=True,
        cloud_regions=["aws:me-south-1", "gcp:me-west1"],
        country_codes=["JO"],
    ),
    RegionDefinition(
        region_id="MEA-TUR",
        name="Turkey / Northern Syria",
        lat=39.0, lon=35.0, is_mea=True,
        cloud_regions=["aws:eu-south-1", "azure:northeurope", "gcp:europe-west3"],
        country_codes=["TR", "SY"],
    ),
    RegionDefinition(
        region_id="MEA-EGY",
        name="Egypt / Sinai / Suez",
        lat=26.8, lon=30.8, is_mea=True,
        cloud_regions=["aws:me-south-1", "aws:eu-south-1", "azure:uaenorth"],
        country_codes=["EG"],
    ),
    RegionDefinition(
        region_id="MEA-HORMUZ",
        name="Strait of Hormuz / Persian Gulf",
        lat=26.5, lon=56.3, is_mea=True,
        cloud_regions=["aws:me-central-1", "azure:uaecentral", "gcp:me-west1"],
        country_codes=["IR", "AE", "OM", "QA", "BH"],
        min_risk_score=15.0,  # R2 floor — 20% of world oil transits here, perpetual threat
    ),
    RegionDefinition(
        region_id="MEA-LBY",
        name="Libya / Tunisia",
        lat=27.0, lon=14.0, is_mea=True,
        cloud_regions=["aws:eu-south-1", "azure:northeurope"],
        country_codes=["LY", "TN"],
    ),
    RegionDefinition(
        region_id="MEA-SDN",
        name="Sudan / Horn of Africa",
        lat=12.9, lon=30.2, is_mea=True,
        cloud_regions=["aws:af-south-1"],
        country_codes=["SD", "ET", "ER"],
        min_risk_score=12.0,  # R2 floor — Sudan civil war ongoing
    ),
    RegionDefinition(
        region_id="MEA-PKI",
        name="Pakistan / Afghanistan",
        lat=30.5, lon=67.0, is_mea=True,
        cloud_regions=["aws:ap-south-1", "azure:centralindia"],
        country_codes=["PK", "AF"],
        min_risk_score=15.0,  # R2 floor — Taliban control Afghanistan, Pakistan instability
    ),

    # ── EUROPE ──────────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="EUR-UKR",
        name="Ukraine / Moldova",
        lat=49.0, lon=32.0, is_mea=False,
        cloud_regions=["aws:eu-central-1", "azure:northeurope", "gcp:europe-west3"],
        country_codes=["UA", "MD"],
        min_risk_score=25.0,  # R2 floor — active Russia-Ukraine war
    ),
    RegionDefinition(
        region_id="EUR-RUS-W",
        name="Western Russia / Belarus",
        lat=55.4, lon=37.6, is_mea=False,
        cloud_regions=["aws:eu-central-1", "azure:northeurope"],
        country_codes=["RU", "BY"],
    ),
    RegionDefinition(
        region_id="EUR-RUS-E",
        name="Eastern Russia / Siberia",
        lat=56.0, lon=60.0, is_mea=False,
        cloud_regions=["aws:ap-northeast-1", "azure:japaneast"],
        country_codes=["RU"],
    ),
    RegionDefinition(
        region_id="EUR-BAL",
        name="Baltic States / Poland",
        lat=56.0, lon=24.0, is_mea=False,
        cloud_regions=["aws:eu-north-1", "azure:northeurope", "gcp:europe-north1"],
        country_codes=["EE", "LV", "LT", "PL"],
    ),
    RegionDefinition(
        region_id="EUR-EEU",
        name="Eastern Europe (Czech / Slovakia / Hungary)",
        lat=50.1, lon=14.4, is_mea=False,
        cloud_regions=["aws:eu-central-1", "azure:polandcentral", "gcp:europe-central2"],
        country_codes=["CZ", "SK", "HU", "AT"],
    ),
    RegionDefinition(
        region_id="EUR-WEU",
        name="Western Europe (France / Germany / Benelux)",
        lat=48.8, lon=2.3, is_mea=False,
        cloud_regions=["aws:eu-west-1", "aws:eu-west-3", "gcp:europe-west1", "azure:westeurope"],
        country_codes=["FR", "DE", "BE", "NL"],
    ),
    RegionDefinition(
        region_id="EUR-IBR",
        name="Iberia (Spain / Portugal)",
        lat=40.4, lon=-3.7, is_mea=False,
        cloud_regions=["aws:eu-south-2", "aws:eu-west-1", "gcp:europe-southwest1"],
        country_codes=["ES", "PT"],
    ),
    RegionDefinition(
        region_id="EUR-ITA",
        name="Italy / Malta",
        lat=41.9, lon=12.5, is_mea=False,
        cloud_regions=["aws:eu-south-1", "azure:italynorth", "gcp:europe-west8"],
        country_codes=["IT", "MT"],
    ),
    RegionDefinition(
        region_id="EUR-SEU",
        name="Southeast Europe (Greece / Romania / Bulgaria)",
        lat=37.9, lon=23.7, is_mea=False,
        cloud_regions=["aws:eu-central-1", "azure:greecenorth", "gcp:europe-central2"],
        country_codes=["GR", "RO", "BG", "MK", "AL"],
    ),
    RegionDefinition(
        region_id="EUR-SCN",
        name="Scandinavia (Norway / Sweden / Finland / Denmark)",
        lat=59.9, lon=10.7, is_mea=False,
        cloud_regions=["aws:eu-north-1", "azure:norwayeast", "azure:swedencentral", "gcp:europe-north1"],
        country_codes=["NO", "SE", "FI", "DK"],
    ),

    # ── EAST ASIA ───────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="ASIA-KOR",
        name="Korean Peninsula",
        lat=37.0, lon=127.0, is_mea=False,
        cloud_regions=["aws:ap-northeast-2", "gcp:asia-northeast3"],
        country_codes=["KR", "KP"],
    ),
    RegionDefinition(
        region_id="ASIA-TWN",
        name="Taiwan Strait",
        lat=23.0, lon=120.0, is_mea=False,
        cloud_regions=["aws:ap-east-1", "gcp:asia-east1"],
        country_codes=["TW", "CN"],
    ),
    RegionDefinition(
        region_id="ASIA-CHN",
        name="China (Eastern Seaboard)",
        lat=31.2, lon=121.5, is_mea=False,
        cloud_regions=["aws:ap-east-1", "gcp:asia-east2"],
        country_codes=["CN"],
    ),
    RegionDefinition(
        region_id="ASIA-JPN",
        name="Japan",
        lat=35.7, lon=139.7, is_mea=False,
        cloud_regions=["aws:ap-northeast-1", "aws:ap-northeast-3", "gcp:asia-northeast1"],
        country_codes=["JP"],
    ),

    # ── SOUTH ASIA ──────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="ASIA-IND",
        name="India (North / Delhi)",
        lat=28.6, lon=77.2, is_mea=False,
        cloud_regions=["aws:ap-south-1", "azure:centralindia", "gcp:asia-south1"],
        country_codes=["IN"],
    ),
    RegionDefinition(
        region_id="ASIA-IND-S",
        name="India (South / Mumbai)",
        lat=19.1, lon=72.9, is_mea=False,
        cloud_regions=["aws:ap-south-1", "aws:ap-south-2", "gcp:asia-south1"],
        country_codes=["IN"],
    ),
    RegionDefinition(
        region_id="ASIA-BGD",
        name="Bangladesh / Myanmar",
        lat=23.7, lon=90.4, is_mea=False,
        cloud_regions=["aws:ap-south-1", "azure:centralindia"],
        country_codes=["BD", "MM"],
    ),

    # ── SOUTHEAST ASIA ──────────────────────────────────────────────────────
    RegionDefinition(
        region_id="ASIA-SGP",
        name="Singapore / Malaysia",
        lat=1.35, lon=103.8, is_mea=False,
        cloud_regions=["aws:ap-southeast-1", "azure:southeastasia", "gcp:asia-southeast1"],
        country_codes=["SG", "MY"],
    ),
    RegionDefinition(
        region_id="ASIA-THA",
        name="Thailand / Vietnam / Myanmar",
        lat=13.7, lon=100.5, is_mea=False,
        cloud_regions=["aws:ap-southeast-1", "gcp:asia-southeast1"],
        country_codes=["TH", "VN", "MM"],
    ),
    RegionDefinition(
        region_id="ASIA-PHL",
        name="Philippines / South China Sea",
        lat=14.6, lon=121.0, is_mea=False,
        cloud_regions=["aws:ap-southeast-1", "gcp:asia-southeast1"],
        country_codes=["PH"],
    ),
    RegionDefinition(
        region_id="ASIA-IDN",
        name="Indonesia (Java / Sumatra)",
        lat=-6.2, lon=106.8, is_mea=False,
        cloud_regions=["aws:ap-southeast-3", "azure:southeastasia", "gcp:asia-southeast2"],
        country_codes=["ID"],
    ),

    # ── CENTRAL ASIA & CAUCASUS ─────────────────────────────────────────────
    RegionDefinition(
        region_id="ASIA-CAS",
        name="Central Asia (Kazakhstan / Uzbekistan)",
        lat=43.0, lon=61.0, is_mea=False,
        cloud_regions=["aws:me-central-1", "azure:uaecentral"],
        country_codes=["KZ", "UZ", "TM", "KG", "TJ"],
    ),
    RegionDefinition(
        region_id="ASIA-CAU",
        name="Caucasus (Georgia / Armenia / Azerbaijan)",
        lat=41.7, lon=44.8, is_mea=False,
        cloud_regions=["aws:me-central-1", "azure:uaecentral", "gcp:europe-west3"],
        country_codes=["GE", "AM", "AZ"],
    ),

    # ── AUSTRALIA / PACIFIC ─────────────────────────────────────────────────
    RegionDefinition(
        region_id="AUS-SE",
        name="Southeast Australia (Sydney / Melbourne)",
        lat=-33.9, lon=151.2, is_mea=False,
        cloud_regions=["aws:ap-southeast-2", "azure:australiaeast", "gcp:australia-southeast1"],
        country_codes=["AU"],
    ),
    RegionDefinition(
        region_id="AUS-W",
        name="Western Australia (Perth)",
        lat=-31.9, lon=115.9, is_mea=False,
        cloud_regions=["aws:ap-southeast-2", "azure:australiasoutheast"],
        country_codes=["AU"],
    ),
    RegionDefinition(
        region_id="NZL",
        name="New Zealand",
        lat=-36.9, lon=174.8, is_mea=False,
        cloud_regions=["aws:ap-southeast-2", "azure:australiaeast"],
        country_codes=["NZ"],
    ),

    # ── AFRICA ──────────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="AFR-SAH",
        name="Sahel / West Africa (Mali / Niger / Burkina)",
        lat=12.4, lon=2.0, is_mea=False,
        cloud_regions=["aws:af-south-1"],
        country_codes=["ML", "NE", "BF", "TD"],
    ),
    RegionDefinition(
        region_id="AFR-NGA",
        name="Nigeria / Gulf of Guinea",
        lat=9.1, lon=7.4, is_mea=False,
        cloud_regions=["aws:af-south-1"],
        country_codes=["NG", "GH", "CI", "CM"],
    ),
    RegionDefinition(
        region_id="AFR-COD",
        name="DRC / Central Africa",
        lat=-4.3, lon=15.3, is_mea=False,
        cloud_regions=["aws:af-south-1"],
        country_codes=["CD", "CG", "CF", "AO"],
    ),
    RegionDefinition(
        region_id="AFR-KEN",
        name="Kenya / East Africa",
        lat=-1.3, lon=36.8, is_mea=False,
        cloud_regions=["aws:af-south-1"],
        country_codes=["KE", "UG", "TZ", "SO"],
    ),
    RegionDefinition(
        region_id="AFR-ZAF",
        name="South Africa / Southern Africa",
        lat=-26.0, lon=28.1, is_mea=False,
        cloud_regions=["aws:af-south-1", "azure:southafricanorth"],
        country_codes=["ZA", "ZW", "MZ", "ZM"],
    ),

    # ── AMERICAS ────────────────────────────────────────────────────────────
    RegionDefinition(
        region_id="AME-USE",
        name="US East Coast (New York / Boston / DC)",
        lat=40.7, lon=-74.0, is_mea=False,
        cloud_regions=["aws:us-east-1", "azure:eastus", "gcp:us-east4"],
        country_codes=["US"],
    ),
    RegionDefinition(
        region_id="AME-USW",
        name="US West Coast (Los Angeles / San Francisco)",
        lat=37.8, lon=-122.4, is_mea=False,
        cloud_regions=["aws:us-west-2", "azure:westus2", "gcp:us-west1"],
        country_codes=["US"],
    ),
    RegionDefinition(
        region_id="AME-USC",
        name="US Central (Chicago / Dallas / Denver)",
        lat=41.8, lon=-87.6, is_mea=False,
        cloud_regions=["aws:us-east-2", "azure:northcentralus", "gcp:us-central1"],
        country_codes=["US"],
    ),
    RegionDefinition(
        region_id="AME-USS",
        name="US Southeast (Miami / Atlanta / Houston)",
        lat=25.8, lon=-80.2, is_mea=False,
        cloud_regions=["aws:us-east-1", "azure:southcentralus", "gcp:us-south1"],
        country_codes=["US"],
    ),
    RegionDefinition(
        region_id="AME-MEX",
        name="Mexico / Central America",
        lat=19.4, lon=-99.1, is_mea=False,
        cloud_regions=["aws:us-east-1", "gcp:northamerica-northeast1"],
        country_codes=["MX", "GT", "HN", "SV", "NI", "CR", "PA"],
    ),
    RegionDefinition(
        region_id="AME-CAN",
        name="Canada East (Toronto / Montreal / Ottawa)",
        lat=43.7, lon=-79.4, is_mea=False,
        cloud_regions=["aws:ca-central-1", "azure:canadacentral", "gcp:northamerica-northeast1"],
        country_codes=["CA"],
    ),
    RegionDefinition(
        region_id="AME-CANW",
        name="Canada West (Vancouver / Calgary)",
        lat=49.3, lon=-123.1, is_mea=False,
        cloud_regions=["aws:ca-west-1", "azure:canadacentral", "gcp:northamerica-northeast2"],
        country_codes=["CA"],
    ),
    RegionDefinition(
        region_id="AME-BRA",
        name="Brazil (São Paulo / Rio)",
        lat=-15.8, lon=-47.9, is_mea=False,
        cloud_regions=["aws:sa-east-1", "azure:brazilsouth", "gcp:southamerica-east1"],
        country_codes=["BR"],
    ),
    RegionDefinition(
        region_id="AME-ARG",
        name="Argentina / Uruguay",
        lat=-34.6, lon=-58.4, is_mea=False,
        cloud_regions=["aws:sa-east-1", "gcp:southamerica-east1"],
        country_codes=["AR", "UY"],
    ),
    RegionDefinition(
        region_id="AME-COL",
        name="Colombia / Venezuela",
        lat=4.7, lon=-74.1, is_mea=False,
        cloud_regions=["aws:sa-east-1", "gcp:southamerica-west1"],
        country_codes=["CO", "VE"],
    ),
    RegionDefinition(
        region_id="AME-CHL",
        name="Chile / Peru / Bolivia",
        lat=-33.5, lon=-70.6, is_mea=False,
        cloud_regions=["aws:sa-east-1", "gcp:southamerica-west1"],
        country_codes=["CL", "PE", "BO", "EC"],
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
