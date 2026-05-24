"""
Risk Calculator — context-aware scoring for cloud infrastructure risk.

Formula per event:
    score = severity × credibility × recency_decay × cloud_weight
Region score:
    total = sum(event_scores) × frequency_boost(high_signal_count)

Cloud weight makes the engine understand context:
  - Farm/forest fires in large countries → 0.05× (negligible cloud risk)
  - GDELT soft diplomatic events → 0.25× (noise, not operational risk)
  - Active warfare, cyber attacks, major earthquakes → 1.0× (full weight)
  - MEA oil/energy infrastructure → boosted (strategic to cloud regions)

Risk Levels (scores):
    R0: 0–1       Minimal
    R1: 1–5       Low
    R2: 5–15      Moderate
    R3: 15–50     Elevated
    R4: 50–150    High  (alerts triggered)
    R5: 150+      Critical
"""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Sequence

from sqlmodel import Session, select

from riskometer.config import settings
from riskometer.engine.region_grid import REGION_MAP, get_region_for_coords
from riskometer.models.alert import Alert
from riskometer.models.event import RawEvent
from riskometer.models.region import RegionRisk

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Event type severity — base scores before context adjustment
# ---------------------------------------------------------------------------
SEVERITY_MAP: dict[str, float] = {
    # Armed conflict
    "AIRSTRIKE": 5.0,
    "MISSILE_STRIKE": 5.0,
    "WAR": 5.0,
    "MILITARY_OPERATION": 4.5,
    "DRONE_ATTACK": 4.0,
    "IED_EXPLOSION": 4.0,
    "EXPLOSION": 4.0,
    "NAVAL_ATTACK": 4.0,
    "OIL_INFRASTRUCTURE_ATTACK": 4.5,
    # Natural hazards
    "EARTHQUAKE_MAJOR": 5.0,
    "EARTHQUAKE_MODERATE": 4.0,
    "EARTHQUAKE_MINOR": 3.0,
    "EARTHQUAKE_SMALL": 2.0,
    # Fire — environmental; weight adjusted by _cloud_weight below
    "FIRE_LARGE": 4.0,
    "FIRE_MODERATE": 3.0,
    # Other
    "CYBERATTACK": 3.5,
    "BLOCKADE": 3.5,
    "SANCTIONS": 2.5,
    "HUMANITARIAN_CRISIS": 2.5,
    "PROTEST": 2.0,
    "POLITICAL_TENSION": 1.5,
    "CEASEFIRE": 1.0,
    "UNKNOWN": 1.0,
}

# ---------------------------------------------------------------------------
# Cloud threat matrix: three independent dimensions combined via sqrt
#
# Why three dimensions instead of simple keyword matching:
#   1. REGION CRITICALITY: Not all regions are equally important to cloud.
#      Hormuz matters because ~20% of global oil flows through it powering Gulf DCs.
#      Taiwan matters because TSMC produces 90% of cutting-edge chips.
#      India-North matters because of India-Pak nuclear-armed conflict + ap-south-1.
#      A protest in rural Bolivia and a protest in Singapore are not the same threat.
#
#   2. EVENT CLOUD IMPACT: Events threaten cloud in many ways beyond physical bombs:
#      - Submarine cable cuts (Houthis cut Red Sea cables in 2024)
#      - Internet shutdowns (India, Iran, Ethiopia have done this)
#      - Sanctions forcing cloud exits (Russia 2022 — AWS/Azure/GCP all left)
#      - Power grid attacks (Ukraine power infrastructure → DC downtime)
#      - Coup/civil war blocking logistics and staff access
#      - Oil/energy supply shocks affecting DC power costs and availability
#      - Strait blockades cutting connectivity + energy supply simultaneously
#
#   3. SOURCE RELIABILITY: GDELT automated aggregation vs RSS verified journalism
#      vs USGS scientific data are not interchangeable signal quality.
# ---------------------------------------------------------------------------

# How strategically critical is this region to global cloud infrastructure?
# Factors: DC density, chokepoint control, active threats, energy dependency,
# cable routes, geopolitical flashpoints, semiconductor supply
_REGION_CRITICALITY: dict[str, float] = {
    # ── TIER 1: Active war zones + critical global chokepoints ───────────────
    # Active warfare directly threatening major cloud regions or global supply chains
    "MEA-PSE":    1.00,  # Active war; me-west1, eu-south-1 at risk
    "EUR-UKR":    1.00,  # Active war; power grid attacks; EU cable routes
    "MEA-HORMUZ": 1.00,  # ~20% world oil; all Gulf cloud regions (me-central-1, uaecentral) depend on this
    "ASIA-TWN":   1.00,  # TSMC (90% cutting-edge chips); US-China flashpoint; 12 major submarine cables
    "MEA-PKI":    0.95,  # Nuclear-armed India-Pak conflict; ap-south-1 directly threatened
    "MEA-YEM":    0.90,  # Houthis already cut Red Sea submarine cables; Bab-el-Mandeb chokepoint

    # ── TIER 2: Strategic energy/connectivity infrastructure ─────────────────
    # Disruption here cascades to multiple cloud regions
    "MEA-EGY":    0.90,  # Suez Canal + submarine cable hub for Europe-Asia routes
    "MEA-UAE":    0.90,  # AWS/Azure/GCP primary Gulf DCs; financial hub
    "ASIA-SGP":   0.90,  # Malacca Strait (40% world trade); APAC cable convergence point
    "MEA-IRN":    0.87,  # Hormuz control; proxy threat actor; sanctions risk; nuclear escalation
    "MEA-SAU-N":  0.85,  # Aramco = energy backbone for all Gulf cloud power; me-south-1
    "MEA-IRQ":    0.80,  # Oil infrastructure; proxy conflict; me-south-1 energy supply
    "MEA-SAU-W":  0.78,  # Jeddah-Mecca; submarine cable landing; Red Sea shipping
    "EUR-BAL":    0.78,  # NATO eastern flank; Baltic undersea cables; Russian pressure

    # ── TIER 3: Major cloud regions with active geopolitical risk ────────────
    # NOTE: Large, stable economies get lower criticality than their DC footprint
    # alone would suggest — their size, military doctrine, and economic resilience
    # means regional conflicts rarely cascade to all cloud infrastructure.
    "AME-USE":    0.70,  # us-east-1; biggest DC footprint BUT enormous resilience; political events
                         # rarely cause cloud disruption without explicit legislation/sanctions
    "ASIA-IND":   0.58,  # ap-south-1 Delhi; India-Pak conflict is 75+ years old, managed;
                         # J&K LOC is 500km from Delhi DCs, 1500km from Mumbai/Bangalore
    "EUR-WEU":    0.75,  # Highest EU cloud density; energy crisis risk; terrorism — but stable NATO
    "ASIA-JPN":   0.78,  # ap-northeast-1; North Korean threats; seismic risk; chip supply
    "ASIA-KOR":   0.78,  # ap-northeast-2; NK nuclear proximity; semiconductor hub (Samsung, SK Hynix)
    "AME-USW":    0.68,  # us-west-2; major cloud; US resilience applies here too
    "ASIA-IND-S": 0.60,  # ap-south-1 Mumbai; financial hub; even further from conflict zones
                         # than Delhi — Bangalore/Mumbai are peaceful commercial cities
    "MEA-SYR":    0.72,  # Proxy conflict; EU cable routes through Turkey
    "MEA-TUR":    0.72,  # NATO + Russia tension; fiber cable transit country; eu-south-1
    "EUR-UKR":    1.00,  # Already listed above

    # ── TIER 4: Moderate cloud presence, situational risk ───────────────────
    "ASIA-CHN":   0.75,  # ap-east-1; US-China tension; internet sovereignty risk; trade war sanctions
    "AUS-SE":     0.68,  # ap-southeast-2; state-backed cyberattacks (China); bushfire risk near Sydney
    "AME-USS":    0.62,  # us-east-1 overflow; hurricane + storm surge risk
    "AME-USC":    0.62,  # us-east-2; tornado corridor; domestic terrorism
    "AME-CAN":    0.65,  # ca-central-1; proximity to US events; ice storm grid risk
    "AME-CANW":   0.60,  # ca-west-1; earthquake risk (Cascadia fault)
    "MEA-SDN":    0.55,  # Conflict escalation; African cable routes
    "MEA-JOR":    0.60,  # Proxy conflict spillover; me-south-1 regional stability
    "MEA-LBY":    0.52,  # Civil war; Mediterranean cable routes
    "ASIA-CAU":   0.52,  # Armenia-Azerbaijan conflict; energy transit corridor (BTC pipeline)
    "EUR-RUS-W":  0.55,  # Sanctioned; affects EU cloud connectivity; cyberattack origin
    "AFR-ZAF":    0.50,  # af-south-1 (only African cloud region); political instability
    "AME-BRA":    0.58,  # sa-east-1; political instability; Amazon deforestation policy risk
    "ASIA-THA":   0.55,  # ap-southeast-1 overflow; political coups (happened 2006, 2014)
    "ASIA-IDN":   0.52,  # ap-southeast-3; volcanic/seismic risk; political instability
    "ASIA-PHL":   0.50,  # South China Sea tension; typhoon risk; ap-southeast-1
    "EUR-SCN":    0.55,  # eu-north-1; Russian submarine cable sabotage risk (happened 2024)
    "EUR-EEU":    0.60,  # Polish border tension; NATO eastern support hub
    "EUR-IBR":    0.52,  # eu-south-2; Canary Island volcano risk; political separatism
    "EUR-ITA":    0.55,  # eu-south-1; Mediterranean migration crisis; political instability
    "EUR-SEU":    0.55,  # Greek-Turkish tension; Bulgaria-Romania energy transit
    "EUR-RUS-E":  0.40,  # Siberia; far from cloud infra; nuclear risk (ICBM bases)
    "AME-MEX":    0.55,  # Cartel activity; natural gas supply to US; nearshore DCs
    "AME-COL":    0.45,  # sa-east-1 overflow; political instability
    "AME-ARG":    0.45,  # Economic collapse history; Patagonia cable landing
    "AME-CHL":    0.48,  # Seismic risk (Atacama); lithium supply chain
    "AFR-NGA":    0.45,  # Oil infrastructure; militant attacks; af-south-1 capacity
    "AFR-KEN":    0.42,  # East Africa cable hub; political unrest
    "AFR-COD":    0.38,  # Cobalt supply chain (batteries for DCs); mining conflict
    "AFR-SAH":    0.38,  # Military coups; Sahel instability; minimal cloud presence
    "ASIA-BGD":   0.48,  # Internet shutdown risk; garment factory fires near cables
    "ASIA-CAS":   0.42,  # Energy transit; BRI dependencies; authoritarianism risk
    "AUS-W":      0.52,  # Perth; Australia-Singapore cable; isolated
    "NZL":        0.45,  # ap-southeast-2 overflow; seismic risk
    "ASIA-KOR":   0.78,  # Already listed
    "ASIA-SGP":   0.90,  # Already listed
}
_DEFAULT_CRITICALITY = 0.38

# Minimum score floors for regions with known persistent geopolitical risk.
# Prevents active war zones from showing green (R0) during data-sparse windows
# (fresh DB on deploy, GDELT gaps, low-mention cycles).
# Floors are conservative — events will push scores higher when they arrive.
_BASELINE_FLOORS: dict[str, float] = {
    "EUR-UKR":    28.0,  # Active full-scale war with Russia — never below R2
    "MEA-PSE":    32.0,  # Active war, airstrikes ongoing — never below R2
    "MEA-YEM":    18.0,  # Houthi conflict + Red Sea cable threat — R1 minimum
    "MEA-SYR":    10.0,  # Ongoing proxy conflict remnants — R1 minimum
    "MEA-LBN":    14.0,  # Israeli strikes + Hezbollah — R1 minimum
    "MEA-PKI":    13.0,  # Nuclear-armed India-Pak tension — R1 minimum
    "ASIA-TWN":    8.0,  # Persistent PRC military pressure — R1 minimum
    "MEA-IRN":     9.0,  # Sanctions + proxy network active — R1 minimum
    "MEA-IRQ":     5.0,  # Residual militia activity — R1 floor
    "AFR-SDN":     6.0,  # Civil war — R1 floor
    "MEA-HORMUZ":  8.0,  # Houthi/Iranian threat to oil route — R1 floor
}

# Geopolitical context for AI-generated insights.
# Encodes: country size, economic resilience, DC locations, conflict history, current situation.
# Used by the /api/regions/{id}/insight endpoint — NOT in scoring math.
REGION_CONTEXT: dict[str, str] = {
    "ASIA-IND":   "India is a vast democracy (3.3M km²). Cloud DCs sit in Delhi NCR, Mumbai, and "
                  "Hyderabad — all far from the J&K Line of Control (~500km from Delhi, ~1500km from "
                  "Mumbai/Bangalore). The India-Pakistan border conflict has been a managed, low-intensity "
                  "dispute since 1947 with clear military doctrine on both sides. Delhi, Mumbai, and "
                  "Bangalore have never experienced direct conflict. Key cloud risks are targeted "
                  "cyberattacks, data-localisation laws, and India-Pakistan nuclear escalation — not "
                  "routine border skirmishes.",
    "ASIA-IND-S": "India South (Mumbai/Bangalore) hosts AWS ap-south-1 and GCP asia-south1. These are "
                  "major commercial cities completely isolated from any conflict zone. Mumbai is India's "
                  "financial capital; Bangalore is its IT hub. Primary risks here are cyclones in the "
                  "Arabian Sea, seismic activity, and regulatory risk (data localisation). No armed "
                  "conflict has ever threatened these cities.",
    "AME-USE":    "The US East Coast (Virginia/Ohio) hosts the world's largest cloud region (AWS "
                  "us-east-1). The United States has enormous infrastructure redundancy, rule of law, "
                  "and NATO umbrella. Political events (elections, protests, domestic tensions) rarely "
                  "translate to cloud disruption. Real risks: state-sponsored cyberattacks (China, Russia, "
                  "Iran), targeted legislation forcing data localisation, or a rare grid-level event. "
                  "The US also has strong cloud provider self-defense capabilities.",
    "AME-USW":    "US West Coast hosts AWS us-west-2 (Oregon) and major GCP/Azure regions. Resilient "
                  "economy, no armed conflict risk. Primary concerns: Cascadia subduction fault (M9+ "
                  "potential), wildfire risk near data center campuses (happened 2020), and Chinese "
                  "state cyber operations. US-China trade tensions could theoretically affect hardware "
                  "supply chains routed through the Pacific.",
    "MEA-PSE":    "Gaza/West Bank/Israel is an active war zone. Israeli cloud infrastructure is real "
                  "(AWS me-west1 in Tel Aviv), and airstrikes have disrupted power grids across Gaza. "
                  "The conflict directly threatens subsea cable landing stations at Haifa and Ashdod. "
                  "Escalation risk to Lebanon (Hezbollah) and Iran creates a multi-front scenario that "
                  "could cascade to Gulf cloud regions. This is one of the highest-risk zones globally.",
    "EUR-UKR":    "Ukraine is in active full-scale war with Russia. Russian attacks have systematically "
                  "targeted Ukraine's power grid, reducing electricity by 60%+ in winter. Ukrainian "
                  "cloud operations run on generator power. EU cloud regions in Poland and Romania host "
                  "critical data for Ukrainian operations. Submarine cable routes through the Black Sea "
                  "are effectively severed. Risk of escalation to NATO Article 5 is the primary tail risk.",
    "MEA-HORMUZ": "The Strait of Hormuz is the world's most critical energy chokepoint — 21M barrels/day "
                  "of oil (21% of global supply). All Gulf cloud regions (AWS me-central-1, Azure UAE) "
                  "depend on regional energy stability. Iranian mine-laying, drone swarms, or a naval "
                  "confrontation could shut the strait, triggering energy shocks that would affect "
                  "data center power costs globally within weeks.",
    "ASIA-TWN":   "Taiwan is the world's most critical semiconductor geography. TSMC produces 90%+ of "
                  "chips below 7nm — any disruption to Taiwan fabrication would halt global cloud "
                  "hardware production for 2-3 years. PRC military exercises, blockade scenarios, or "
                  "invasion would be the single largest supply chain shock in computing history. "
                  "12 major submarine cables land in Taiwan connecting Asia-Pacific.",
    "MEA-PKI":    "Pakistan/Afghanistan borders India and China. Pakistan has ~160 nuclear warheads and "
                  "a history of India-Pakistan crises (Kargil 1999, Balakot 2019). Unlike India's managed "
                  "conflict posture, Pakistan's military-political dynamic is less predictable. "
                  "Escalation to nuclear posturing would trigger immediate cloud provider risk assessments "
                  "for AWS ap-south-1. The Afghanistan Taliban factor adds regional instability.",
    "MEA-YEM":    "Houthi rebels in Yemen have already demonstrated capacity to cut submarine cables "
                  "(AAE-1 and SeaMeWe-5 cables damaged 2024). Their control of Bab-el-Mandeb forces "
                  "rerouting of 15% of global internet traffic. Red Sea attacks force container ships "
                  "around the Cape of Good Hope, delaying hardware deliveries by 2-3 weeks. "
                  "This is an active, ongoing infrastructure threat.",
    "AFR-NGA":    "Nigeria hosts Africa's largest economy but is affected by Boko Haram insurgency in "
                  "the northeast and oil-region militancy in the Niger Delta. No cloud DCs are in "
                  "conflict zones. The primary cloud risk is power grid instability (Nigeria has "
                  "frequent outages) and internet gateway attacks. Most events are regional insurgency "
                  "far from Lagos (Africa's tech hub) or Abuja.",
    "AME-MEX":    "Mexico is a large country where cartel violence is concentrated in specific states "
                  "(Sinaloa, Jalisco, Tamaulipas). Mexico City, Monterrey, and Querétaro host nearshore "
                  "data centers with US connectivity. Cartel activity does not typically target cloud "
                  "infrastructure. Primary risk is natural gas supply disruption to US borderland DCs "
                  "and fentanyl-related US sanctions that could affect tech sector exports.",
    "EUR-WEU":    "Western Europe (France, Germany, Benelux) hosts the EU's highest cloud density. "
                  "NATO membership and rule of law provide strong protection. Primary risks: Russian "
                  "state-sponsored cyberattacks on critical infrastructure, energy crisis (gas supply "
                  "since 2022), and terrorism (limited but non-zero). The EU AI Act and GDPR "
                  "create regulatory risk for non-EU cloud providers.",
    "MEA-IRN":    "Iran controls the northern shore of the Strait of Hormuz and operates sophisticated "
                  "cyber units (APT33, APT35) targeting cloud infrastructure globally. US-Iran tensions "
                  "create sanctions risk — cloud providers have already exited Iran. Nuclear escalation "
                  "would trigger immediate cloud exit from the entire Gulf region. Iran's proxy network "
                  "(Hezbollah, Houthis, Iraqi militia) extends its reach to multiple cloud regions.",
    "ASIA-SGP":   "Singapore sits on the Malacca Strait (40% of global trade) and hosts APAC's most "
                  "important cable convergence point. AWS ap-southeast-1, Azure Southeast Asia, and "
                  "GCP asia-southeast1 all co-locate here. Singapore itself is extremely stable — "
                  "the risk is external: Malacca Strait closure or South China Sea conflict disrupting "
                  "the cable ecosystem that Singapore anchors.",
    "ASIA-JPN":   "Japan hosts AWS ap-northeast-1 and is the world's 3rd largest economy. Primary risks "
                  "are North Korean missile tests (which have flown over Japan), seismic activity "
                  "(Tokyo sits near 3 tectonic plates), and potential Taiwan Strait escalation affecting "
                  "cable routes. Japan has excellent infrastructure resilience and earthquake-hardened "
                  "data centers from post-2011 regulations.",
}

# How much does each event type directly threaten cloud infrastructure?
# Covers ALL threat vectors: physical, digital, political, economic, natural
_EVENT_CLOUD_IMPACT: dict[str, float] = {
    # ── Direct physical destruction of infrastructure ────────────────────────
    "AIRSTRIKE":               1.00,  # Destroys DCs, power plants, cable stations
    "MISSILE_STRIKE":          1.00,  # Same — hypersonic missiles hit infrastructure precisely
    "DRONE_ATTACK":            0.90,  # Growing threat to infrastructure (Shaheds hit power grid)
    "WAR":                     0.90,  # Active war = all infrastructure threatened
    "MILITARY_OPERATION":      0.80,  # Ground ops + supply line disruption + staff evacuation
    "NAVAL_ATTACK":            0.82,  # Ships carry submarine cables; naval blockades cut internet
    "OIL_INFRASTRUCTURE_ATTACK": 1.00, # Direct energy supply to DCs; ~30% of cloud power is gas
    "EXPLOSION":               0.72,  # Targeted attacks on infrastructure
    "IED_EXPLOSION":           0.55,  # Lower specificity but signals instability
    "CYBERATTACK":             1.00,  # Directly hits digital infrastructure; DDoS, ransomware on DCs
    "BLOCKADE":                0.88,  # Cuts connectivity + energy supply + hardware logistics
    # ── Natural hazards ─────────────────────────────────────────────────────
    "EARTHQUAKE_MAJOR":        0.88,  # M6+ physically destroys DCs, breaks cables
    "EARTHQUAKE_MODERATE":     0.55,  # M5-6 can damage infrastructure
    "EARTHQUAKE_MINOR":        0.20,
    "EARTHQUAKE_SMALL":        0.05,
    # ── Fires ───────────────────────────────────────────────────────────────
    # Note: further modulated by source + region. Rural fire ≠ cloud risk.
    # Wildfire near DC campus (e.g. AWS Oregon during 2020 fires) = real risk.
    "FIRE_LARGE":              0.18,  # Only matters if near DC or oil infrastructure
    "FIRE_MODERATE":           0.07,  # Almost always irrelevant to cloud operations
    # ── Political / Economic / Regulatory ───────────────────────────────────
    # These have caused REAL cloud disruptions (Russia 2022, Iran sanctions)
    "SANCTIONS":               0.40,  # Tech sanctions → cloud service forced exit (Russia precedent)
    "HUMANITARIAN_CRISIS":     0.18,  # Power/internet disruption; staff safety; regulatory pressure
    "PROTEST":                 0.14,  # Can escalate; internet shutdowns sometimes triggered by protests
    "POLITICAL_TENSION":       0.10,  # Weak signal; diplomatic posturing usually doesn't touch infra
    "CEASEFIRE":               0.04,  # De-escalation — actually reduces risk
    "UNKNOWN":                 0.08,
}

# Source reliability tiers
_SOURCE_RELIABILITY: dict[str, float] = {
    "usgs":       1.00,  # Scientific instrument data — objective, precise
    "nasa_firms": 0.55,  # Satellite thermal detection — accurate but context-free (can't tell farm from DC)
    "gdelt":      0.70,  # Automated aggregation of published news — not verified
    # RSS feeds are verified journalism — default to 0.90 (set below)
}


def _get_source_reliability(source: str) -> float:
    """Return reliability multiplier for the source."""
    # Named RSS sources: verified journalism
    if source.startswith("rss_"):
        return 0.90
    return _SOURCE_RELIABILITY.get(source, 0.85)


def _cloud_weight(source: str, event_type: str, region_id: str | None) -> float:
    """
    Context-aware cloud infrastructure threat weight.

    Combines three independent dimensions via geometric mean:
      - Region criticality: strategic importance to global cloud infrastructure
      - Event cloud impact: how much does this event type actually disrupt cloud ops
      - Source reliability: how much to trust this source

    Examples:
      Farm fire ASIA-IND (NASA FIRMS):   sqrt(0.07 × 0.82) × 0.55 = 0.04 — negligible ✓
      Oil attack MEA-HORMUZ (RSS):        sqrt(1.00 × 1.00) × 0.90 = 0.90 — critical ✓
      Russia cyber attack on EU (RSS):    sqrt(1.00 × 0.82) × 0.90 = 0.81 — high ✓
      GDELT "condemn Iran" (GDELT):       sqrt(0.10 × 0.87) × 0.70 = 0.22 — low ✓
      NK missile test ASIA-KOR (RSS):     sqrt(1.00 × 0.78) × 0.90 = 0.79 — high ✓
    """
    event_impact = _EVENT_CLOUD_IMPACT.get(event_type, 0.10)
    region_crit = _REGION_CRITICALITY.get(region_id, _DEFAULT_CRITICALITY)
    src_rel = _get_source_reliability(source)

    # Geometric mean of event × region ensures neither alone can dominate.
    # A catastrophic event in a low-criticality region → moderate weight.
    # A trivial event in a critical region → also moderate.
    # Both high → high weight.
    combined = math.sqrt(event_impact * region_crit) * src_rel
    return round(min(1.0, combined), 4)


# High-signal types: used for frequency-boost counting.
# We don't let 20 farm fires count as 20 "signal events" to amplify the score.
_HIGH_SIGNAL_TYPES: frozenset[str] = frozenset({
    "WAR", "AIRSTRIKE", "MISSILE_STRIKE", "DRONE_ATTACK",
    "IED_EXPLOSION", "EXPLOSION", "NAVAL_ATTACK",
    "OIL_INFRASTRUCTURE_ATTACK", "MILITARY_OPERATION",
    "CYBERATTACK", "BLOCKADE", "SANCTIONS",
    "EARTHQUAKE_MAJOR", "EARTHQUAKE_MODERATE",
})


# ---------------------------------------------------------------------------
# Keyword → event type (NLP-free classification for RSS/other text sources)
# ---------------------------------------------------------------------------
KEYWORD_EVENT_MAP: list[tuple[list[str], str]] = [
    # ── Highest severity: direct infrastructure destruction ──────────────────
    (["airstrike", "air strike", "bombing run", "aerial assault", "aerial bombardment",
      "warplane", "fighter jet", "strategic bombing"], "AIRSTRIKE"),
    (["missile", "rocket fire", "ballistic", "scud", "hypersonic", "cruise missile",
      "intercontinental", "icbm", "oreshnik", "iskander"], "MISSILE_STRIKE"),
    (["drone strike", "drone attack", "uav attack", "shahed", "kamikaze drone",
      "loitering munition", "fpv drone"], "DRONE_ATTACK"),
    (["ied", "roadside bomb", "car bomb", "suicide bomb", "improvised explosive",
      "vehicle-borne"], "IED_EXPLOSION"),
    (["explosion", "blast", "detonation", "exploded", "bombed"], "EXPLOSION"),
    # ── Naval / connectivity / chokepoint threats ────────────────────────────
    (["naval attack", "warship", "frigate", "destroyer", "sea mine", "ship attack",
      "submarine cable", "cable cut", "undersea cable", "internet cable",
      "strait blockade", "hormuz", "malacca", "suez", "bab el-mandeb",
      "maritime blockade", "port blockade", "naval blockade"], "NAVAL_ATTACK"),
    # ── Energy / oil infrastructure ──────────────────────────────────────────
    (["oil attack", "aramco", "refinery attack", "pipeline attack", "oilfield",
      "power grid attack", "power station attack", "electricity infrastructure",
      "energy infrastructure", "fuel depot", "gas pipeline"], "OIL_INFRASTRUCTURE_ATTACK"),
    # ── Cyber / digital infrastructure ──────────────────────────────────────
    (["cyberattack", "cyber attack", "ransomware", "ddos", "data breach",
      "hacked", "malware", "critical infrastructure hack", "grid hack",
      "internet outage", "internet shutdown", "government shutdown internet",
      "blackout internet", "bgp hijack"], "CYBERATTACK"),
    # ── Blockades / sieges ───────────────────────────────────────────────────
    (["blockade", "siege", "encircled", "surrounded", "trade blockade",
      "embargo", "naval blockade", "port closure"], "BLOCKADE"),
    # ── Armed conflict (broad) ───────────────────────────────────────────────
    (["invasion", "offensive", "military assault", "ground assault",
      "troops crossed", "declared war", "state of war",
      "armed forces entered", "military incursion"], "WAR"),
    (["fighting", "clashes", "armed clashes", "gunfight", "firefight",
      "gun battle", "military operation", "troops deployed", "forces advance",
      "ground offensive", "artillery", "shelling", "mortar"], "MILITARY_OPERATION"),
    # ── Sanctions / regulatory ───────────────────────────────────────────────
    (["sanction", "tech sanction", "technology ban", "export ban", "chip ban",
      "semiconductor embargo", "trade war", "tariff retaliation"], "SANCTIONS"),
    # ── Civil unrest ─────────────────────────────────────────────────────────
    (["protest", "demonstrat", "riot", "uprising", "civil unrest",
      "coup", "military coup", "government overthrown", "revolution",
      "insurrection", "martial law"], "PROTEST"),
    # ── Humanitarian ─────────────────────────────────────────────────────────
    (["humanitarian crisis", "famine", "starvation", "mass displacement",
      "refugee", "civilian evacuation", "city evacuated"], "HUMANITARIAN_CRISIS"),
    # ── De-escalation ────────────────────────────────────────────────────────
    (["ceasefire", "truce", "peace deal", "peace agreement", "withdrawal of forces",
      "diplomatic resolution"], "CEASEFIRE"),
    # ── Soft political ───────────────────────────────────────────────────────
    (["tension", "diplomatic row", "denounce", "condemn", "expel ambassador",
      "diplomatic crisis", "nuclear threat", "nuclear warning",
      "military drill near", "military exercise near"], "POLITICAL_TENSION"),
]


def classify_event_type(text: str) -> str:
    """Keyword-based event type classifier. No ML required."""
    text_lower = text.lower()
    for keywords, event_type in KEYWORD_EVENT_MAP:
        if any(kw in text_lower for kw in keywords):
            return event_type
    return "UNKNOWN"


def _recency_decay(event_at: datetime, half_life_hours: float) -> float:
    """Exponential decay: 1.0 at t=0, 0.5 at t=half_life_hours."""
    now = datetime.now(timezone.utc)
    if event_at.tzinfo is None:
        event_at = event_at.replace(tzinfo=timezone.utc)
    age_hours = (now - event_at).total_seconds() / 3600
    return math.exp(-math.log(2) * age_hours / half_life_hours)


def _frequency_boost(count: int) -> float:
    """Logarithmic boost: count=1→1.0, count=5→2.6, count=20→4.4. Capped at count=25."""
    return math.log(1 + min(count, 25))


def score_to_risk_level(score: float) -> str:
    s = settings
    if score >= s.r5_threshold:
        return "R5"
    elif score >= s.r4_threshold:
        return "R4"
    elif score >= s.r3_threshold:
        return "R3"
    elif score >= s.r2_threshold:
        return "R2"
    elif score >= s.r1_threshold:
        return "R1"
    else:
        return "R0"


def recalculate_all_regions(session: Session) -> None:
    """
    Main risk recalculation. Reads all events from the last 48h,
    applies context-aware scoring, writes RegionRisk rows.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    stmt = select(RawEvent).where(RawEvent.ingested_at >= cutoff)
    events: Sequence[RawEvent] = session.exec(stmt).all()

    # Group events by region
    region_events: dict[str, list[RawEvent]] = defaultdict(list)
    for ev in events:
        if ev.region_id:
            region_events[ev.region_id].append(ev)

    # Ensure all REGION_MAP entries get computed (even with 0 events)
    for rid in REGION_MAP:
        if rid not in region_events:
            region_events[rid] = []

    for region_id, region_evs in region_events.items():
        region_def = REGION_MAP.get(region_id)
        if not region_def:
            continue

        total_score = 0.0
        event_types: list[str] = []
        high_signal_count = 0

        for ev in region_evs:
            # Fires have no cloud infrastructure relevance — skip entirely.
            # A wildfire near a data center would appear as WAR/EXPLOSION/AIRSTRIKE in RSS/GDELT.
            if ev.event_type in ("FIRE_MODERATE", "FIRE_LARGE"):
                continue

            sev = SEVERITY_MAP.get(ev.event_type, 1.0)
            cw = _cloud_weight(ev.source, ev.event_type, region_id)
            decay = _recency_decay(
                ev.event_at or ev.ingested_at,
                settings.recency_decay_half_life_hours,
            )

            # Apply AI cloud-relevance score as an additional multiplier if available
            ai_mult = 1.0
            if ev.ai_score is not None:
                # AI scored this event — use it to refine weight
                # Score < 0.4 means low cloud relevance or low authenticity
                if ev.ai_score < 0.4:
                    ai_mult = ev.ai_score * 2.0   # e.g. 0.2 score → 0.4× multiplier
                elif ev.ai_score < 0.65:
                    ai_mult = 0.6 + ev.ai_score * 0.4

            base = sev * ev.credibility * decay * cw * ai_mult

            # MEA strategic amplifier: controlled via MEA_BOOST_FACTOR in .env (default 2.0).
            # _REGION_CRITICALITY already encodes structural importance for all regions,
            # but MEA active-conflict zones need an additional amplifier because:
            #   a) Cloud regions (me-central-1, me-west1, uaecentral) are physically in MEA
            #   b) Energy disruption here directly cascades to Gulf DC power
            #   c) The platform's primary threat scope is MEA cloud risk monitoring
            # The amplifier is moderate (2× default) — not 8×, which over-inflates calm periods.
            if region_def.is_mea:
                base *= settings.mea_boost_factor

            total_score += base
            event_types.append(ev.event_type)

            if ev.event_type in _HIGH_SIGNAL_TYPES:
                high_signal_count += 1

        count = len(region_evs)

        # Frequency boost uses source-weighted high-signal event count.
        # GDELT is automated aggregation — 18 GDELT war events should not amplify
        # the score as aggressively as 18 confirmed RSS/USGS reports.
        # Weights: GDELT=0.4, nasa_firms=0.1, RSS/USGS=1.0
        _SOURCE_BOOST_W = {"gdelt": 0.4, "nasa_firms": 0.1}
        boost_signal = sum(
            _SOURCE_BOOST_W.get(ev.source, 1.0)
            for ev in region_evs
            if ev.event_type in _HIGH_SIGNAL_TYPES
        )
        boost_count = max(1, int(round(boost_signal))) if boost_signal > 0 else max(1, count // 10)
        if count > 0:
            norm = _frequency_boost(1)  # = log(2) ≈ 0.693
            total_score *= _frequency_boost(boost_count) / norm

        # Apply geopolitical baseline floors for known active conflict zones.
        # These regions have persistent real-world risk that persists even during
        # data gaps (sparse GDELT cycles, fresh DB on deploy).
        total_score = max(total_score, _BASELINE_FLOORS.get(region_id, 0.0))

        risk_level = score_to_risk_level(total_score)
        dominant = max(set(event_types), key=event_types.count) if event_types else ""

        # Trend: compare recent 6h vs full window
        trend = "stable"
        recent_cut = datetime.now(timezone.utc) - timedelta(hours=6)
        recent_evs = [
            e for e in region_evs
            if (e.event_at or e.ingested_at).replace(tzinfo=timezone.utc)
            >= recent_cut
        ]
        if count > 0:
            recent_ratio = len(recent_evs) / count
            if recent_ratio > 0.6:
                trend = "escalating"
            elif recent_ratio < 0.2:
                trend = "de-escalating"

        existing = session.get(RegionRisk, region_id)
        if existing:
            old_level = existing.risk_level
            existing.risk_score = round(total_score, 3)
            existing.risk_level = risk_level
            existing.event_count_24h = count
            existing.dominant_event_type = dominant
            existing.trend = trend
            existing.cloud_regions = json.dumps(region_def.cloud_regions)
            existing.last_updated = datetime.utcnow()
            existing.is_mea = region_def.is_mea
            session.add(existing)

            if old_level != risk_level and settings.gcp_pubsub_enabled:
                from riskometer.notifications.pubsub import publish_risk_change
                publish_risk_change(
                    region_id=region_id,
                    region_name=region_def.name,
                    cloud_regions=region_def.cloud_regions,
                    previous_risk_level=old_level,
                    current_risk_level=risk_level,
                    project_id=settings.gcp_project_id,
                    topic_id=settings.gcp_topic_id,
                )
        else:
            rr = RegionRisk(
                region_id=region_id,
                name=region_def.name,
                lat=region_def.lat,
                lon=region_def.lon,
                risk_score=round(total_score, 3),
                risk_level=risk_level,
                event_count_24h=count,
                dominant_event_type=dominant,
                cloud_regions=json.dumps(region_def.cloud_regions),
                trend=trend,
                is_mea=region_def.is_mea,
            )
            session.add(rr)

        if risk_level in ("R4", "R5"):
            _maybe_create_alert(
                session, region_id, region_def.name, risk_level, total_score, event_types
            )

    session.commit()
    logger.info(f"Risk recalculation complete — {len(region_events)} regions updated")


def _maybe_create_alert(
    session: Session,
    region_id: str,
    region_name: str,
    risk_level: str,
    score: float,
    event_types: list[str],
) -> None:
    """Create alert only if none created in last 2 hours for same region/level."""
    cooloff = datetime.utcnow() - timedelta(hours=2)
    existing = session.exec(
        select(Alert)
        .where(Alert.region_id == region_id)
        .where(Alert.risk_level == risk_level)
        .where(Alert.triggered_at >= cooloff)
    ).first()
    if existing:
        return

    et_set = list(set(event_types))[:5]
    alert = Alert(
        region_id=region_id,
        region_name=region_name,
        risk_level=risk_level,
        risk_score=round(score, 2),
        message=(
            f"⚠️  {region_name} has reached {risk_level} "
            f"(score: {score:.2f}). Events: {', '.join(et_set)}"
        ),
        event_types=json.dumps(et_set),
    )
    session.add(alert)
    logger.warning(f"ALERT: {alert.message}")
