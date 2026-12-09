"""Central config: keywords, CPV codes, source toggles. Edit this file to tune what counts as relevant."""

# CPV codes relevant to MV/HV switchgear, spare parts, GIS components.
# 31000000 = electrical machinery/apparatus (root); narrower codes below are more precise.
CPV_CODES = [
    "31000000",  # Electrical machinery, apparatus, equipment (root)
    "31200000",  # Electricity distribution and control apparatus
    "31213000",  # Distribution transformers... substations
    "31214000",  # Switches
    "31216000",  # High-voltage equipment
    "31625000",  # Alarm/switchgear related
    "31681000",  # Electrical accessories
    "45232210",  # Construction works for substations (Bauleistungen Umspannwerk)
]

# Keyword sets per language. Entries are stems, matched as substrings (see filters.py docstring
# for why: German compounds and Polish inflection both attach to a stable stem). A tuple means
# "all these stems must appear somewhere in the text" (for multi-word phrases where inflection
# would break a single fixed phrase match).
# NOTE: "GIS" (Gas-Insulated Switchgear) is deliberately excluded — it's indistinguishable from
# the far more common "Geographic Information System" acronym and produced false positives in
# testing (e.g. Hungarian GIS/mapping tenders). The other terms below already cover this domain
# unambiguously (Schaltanlage, SF6, switchgear, Mittelspannung, ...).
KEYWORDS_DE = [
    "mittelspannung", "hochspannung", "schaltanlage", "ersatzteil",
    "gussteil", "umspannwerk", "sf6", "trafostation", "schaltschrank",
    "leistungsschalter", "trennschalter", "schaltfeld",
]

KEYWORDS_PL = [
    "rozdzielnic",  # rozdzielnica/-y/-ę/-ą/-ami
    ("częś", "zamien"),  # część/części zamienna/zamiennych
    ("stacj", "elektroenergetyczn"),
    ("stacj", "transformatorow"),
    "wyłącznik", "rozłącznik", "sf6",
    "transformator", "rozdzielni",  # rozdzielnia/-i/-ę/-ą
]

KEYWORDS_EN = [
    "switchgear", "spare part", "substation", "sf6", "circuit breaker",
    "disconnector", "medium voltage", "high voltage", "cast part", "casting",
]

ALL_KEYWORDS = KEYWORDS_DE + KEYWORDS_PL + KEYWORDS_EN

# --- Starlink accessories group (added 2026-11-26) ---------------------------------------------
# Separate from ALL_KEYWORDS on purpose: these must NOT leak into the switchgear matching used by
# simap/zefix. Only sources listed in STARLINK_SOURCES use this group.
# Two lists because search APIs and our own matching need different things:
#  - KEYWORDS_STARLINK: stems for filters.match_keywords (substring, lowercase). "starlink"
#    already covers every Latin-script phrase ("кабель starlink", "Satellitenkommunikation
#    Starlink", "łączność satelitarna Starlink", ...), so those aren't repeated as stems.
#  - STARLINK_SEARCH_PHRASES_*: full phrases sent to each source's own full-text search.
KEYWORDS_STARLINK = [
    "starlink", "starshield",
    "старлінк", "старлинк",                 # UA / RU transliteration
    ("супутников", "термінал"),             # UA: супутниковий термінал / супутникових терміналів
    ("спутников", "терминал"),              # RU: спутниковый терминал
    ("łączność satelitarn", "starlink"),    # PL (subsumed by "starlink", kept for readable labels)
    ("satellitenkommunikation", "starlink"),  # DE (idem)
]

# TED full-text search (FT ~ "..."). Latin-script only — TED notices are in EU languages.
STARLINK_SEARCH_PHRASES_TED = [
    "Starlink", "Starshield",
    "Satellitenkommunikation Starlink", "łączność satelitarna Starlink",
]
# TED countries for the starlink group: NO DEU/POL restriction (most Starlink tenders on TED are
# in ROU, CZE, PRT, NOR, GRC, FRA). None = all buyer countries.
STARLINK_TED_COUNTRIES = None

# Prozorro full-text search phrases (UA/RU/EN). Each phrase is paginated separately and merged
# by tenderID. "starlink" alone hits ~1000 notices (2022–2026), so the date window below matters.
STARLINK_SEARCH_PHRASES_PROZORRO = [
    "starlink", "старлінк", "старлинк", "кабель starlink", "супутниковий термінал", "starshield",
]
PROZORRO_LOOKBACK_DAYS = 30   # keep notices whose tenderID date (UA-YYYY-MM-DD-...) is this recent
PROZORRO_MAX_PAGES = 30       # per phrase, 20 results/page; must exceed total/20 — relevance
                              # ordering shuffles between calls, so a truncated tail differs every run

# Cables/accessories inside the starlink group — the actual VAD product focus. Not a filter: hits
# just get a "🔌 akcesoria" prefix in `reason` so they stand out among plain terminal/modem buys.
STARLINK_ACCESSORY_TERMS = [
    "кабел", "подовжув", "перехідник", "адаптер", "конектор", "роз'єм", "роз’єм", "кріплен",
    "щогл", "блок живлен", "кабель", "удлинит",
    "cable", "extension", "adapter", "connector", "mount", "power supply",
    "kabel", "przedłuż", "złącz", "verlängerung", "stecker", "halterung",
]

# Keyword groups -> which sources use them (see sources/ted.py, sources/prozorro.py)
KEYWORD_GROUPS = {
    "switchgear": ALL_KEYWORDS,
    "starlink": KEYWORDS_STARLINK,
}
STARLINK_SOURCES = ["ted", "prozorro"]

# PKD/NOGA/branch codes signalling relevant new companies (electrotechnical / energy distribution)
# Used loosely as substring match against a company's purpose/branch text where available.
BRANCH_HINTS = [
    "elektrotechnik", "energieversorgung", "schaltanlagenbau",
    "elektrotechnik",  # covers PL "elektrotechnika" too (substring)
    ("dystrybucj", "energi"), "energetyk",
    "electrical engineering", "power distribution", "switchgear manufactur",
]

# Stricter term set for matching free-text *company purpose* descriptions (used by sources/zefix.py).
# Swiss commercial-register purpose statements routinely include generic boilerplate like "Handel
# mit Waren und Ersatzteilen aller Art" (trade in goods and spare parts of all kinds) or reference
# "Casting" (film/talent casting agencies) — so the generic KEYWORDS_*/BRANCH_HINTS above are too
# noisy for this specific use case (confirmed by testing: "ersatzteil" and "casting" pulled in
# travel agencies, film production companies, generic trading firms). This list sticks to terms
# specific enough to the GIS/MV-HV switchgear domain that they're unlikely to be generic boilerplate.
# Split into groups on 2026-08-02 so sources/zefix.py can query each group as its own smaller
# SPARQL request instead of one combined ~500-char/35-term regex — see that module's docstring
# for why: the LINDAS/Virtuoso endpoint gives non-deterministic, incomplete results once a
# regex-scan query gets expensive enough (confirmed live: identical query, two runs, 248 vs.
# 1371 companies, a known-good match missing from both). Groups mirror ACTIVITY_CATEGORY_MAP's
# categories so no new taxonomy was invented. "gussteil" (Odlewy/komponenty) dropped entirely
# per user decision 2026-08-02 — doesn't fit the current mission-critical-components product
# categories (see memory: user-role-vad-business).
#
# "schaltschränk" added 2026-08-04: found live that "All4SPS AG" (Fertigung von
# *Schaltschränken*) was missing despite "schaltschrank" being in this list — German umlaut
# plural mutation (Schrank -> Schränke) changes the stem vowel itself (a -> ä), so it's not
# caught by simple suffix/substring matching the way regular inflection is (see filters.py
# module docstring on why substring matching was chosen generally). Worth checking other
# strong-umlaut German nouns in these lists if more gaps like this turn up.
#
# "sekundärtechnik"/"schutztechnik"/"leittechnik" added same day, inspired by Solutec
# automation AG's specialty (protection/control engineering for HV/MV switchgear "secondary
# technique") — confirmed live, all safely low-count (well under the 3000 cap). English/French
# equivalents ("protection and control", "contrôle-commande", "control technology", "protective
# relaying") were tested too but matched ~0 in both name and description — Zefix purpose text is
# essentially never in English, and these particular French phrasings didn't hit anything real —
# so they were deliberately left out rather than added for no recall.
COMPANY_MATCH_TERM_GROUPS = {
    "Rozdzielnice / Switchgear": [
        "schaltanlage", "switchgear", "switchgear manufactur", "schaltschrank", "schaltschränk",
        "sekundärtechnik", "schutztechnik", "leittechnik",
        "schaltfeld", "schaltanlagenbau", "poste électrique", "sous-station", "sottostazione",
        "substation", "umspannwerk", "trafostation", "sf6",
    ],
    "SN/WN ogólne": [
        "mittelspannung", "hochspannung", "moyenne tension", "haute tension", "alta tensione",
        "media tensione", "medium voltage", "high voltage",
    ],
    "Wyłączniki / rozłączniki": [
        "leistungsschalter", "circuit breaker", "trennschalter", "disconnector", "disjoncteur",
        "sectionneur", "interruttore",
    ],
    "Elektrotechnika / energetyka ogólna": [
        "elektrotechnik", "energieversorgung", "energetyk", "electrical engineering",
        "power distribution", ("dystrybucj", "energi"),
    ],
    "Transformatory": ["transformator"],
    # Robotics (added 2026-12-06): "robot" is a stem covering Robotik, robotique, robotica,
    # robotics, Roboter/Industrieroboter, Robotersysteme... — verified live: ~815 companies,
    # incl. some noise (lawn-mower robot retail, drone services, companies in liquidation).
    # Extended 2026-12-07 with robot-integrator terms (example target: Robotec Solutions AG, a
    # system integrator buying FANUC/Omron/Cognex/Festo/Schunk components). Counts verified live
    # (alone / with role term): automatisierungstechnik 85/53, automatisierungslösung 89/45,
    # bildverarbeitung 71/44, steuerungsbau 56/25, sondermaschinenbau 27/11, intralogistik 25/17.
    # Deliberately NOT added: automazione (359, too broad), agv (short stem), drone/drohne (photo/hobby
    # noise); steuerungstechnik (112) and antriebstechnik (127) left out as optional/too broad.
    "Robotyka / Robotics": [
        "robot", "cobot",
        "automatisierungstechnik", "automatisierungslösung", "bildverarbeitung", "steuerungsbau",
        "sondermaschinenbau", "intralogistik", "handhabungstechnik", "handlingsystem", "palettier",
        "montageautomation", "automatisation industrielle", "systèmes automatisés",
        "sistemi di automazione",
    ],
}

# Flat union of the groups above, kept for Python-side re-confirmation (filters.py's
# match_company_purpose) — same term set as before the SPARQL side was split into per-group
# queries, just restructured.
COMPANY_MATCH_TERMS = [t for terms in COMPANY_MATCH_TERM_GROUPS.values() for t in terms]

# Terms indicating a distribution / brokerage / reselling business model rather than
# manufacturing. On their own these are far too generic to filter on (a large share of all
# Swiss trading companies mention "Handel"/"distribution" in their purpose) — only meaningful
# combined with a COMPANY_MATCH_TERMS hit in the same text. Used to *classify* company matches
# (distributor/broker/reseller vs. manufacturer/operator) for the digest, not to decide inclusion.
DISTRIBUTOR_ROLE_TERMS = [
    "handel", "vertrieb", "grosshandel", "vermittlung", "handelsvertretung",
    "wiederverkauf", "distribution", "import", "export",
    "négoce", "commerce de gros", "courtage", "représentation", "revente",
    "distribuzione", "commercio all'ingrosso", "intermediazione", "rappresentanza",
    "wholesale", "brokerage", "broker", "reseller", "reselling", "trading", "agency",
    "dystrybucj", "pośrednictw", "hurt", "odsprzedaż",
]

# Separate, standalone report (see sources/zefix_distributors.py): distribution/broker/reseller
# companies (DISTRIBUTOR_ROLE_TERMS above) whose purpose ALSO mentions general industrial
# machinery/equipment or marine/ship equipment — broader than the GIS/MV-HV-specific
# COMPANY_MATCH_TERMS, but still bounded to technical/industrial branches, not "any industry".
# Confirmed live: role-terms alone match ~29,900 CH companies (unusable); role+this list
# narrows it to ~156 (2026-07-25) — a reviewable weekly size. Kept as its own list/report rather
# than folded into COMPANY_MATCH_TERMS so the original curated GIS/MV-HV digest stays untouched.
#
# TRIED AND REVERTED 2026-07-30: to catch Omni Ray SA ("Handel mit Bedarfsartikeln der Elektro-,
# Elektronik- und Computerindustrie ... sowie Übernahme von Vertretungen"), tried adding
# "vertretung" to DISTRIBUTOR_ROLE_TERMS and an "elektroindustrie"/"elektronikindustrie"/
# "computerindustrie"/etc. section here. Confirmed live that EITHER change alone (let alone both
# together) blows the report up from ~227 to ~1300 companies — "electrical/electronics/computer
# industry" and "Vertretung" both turn out to be extremely common phrasing in ordinary Swiss
# company purposes generally, unlike the machinery/marine wording below. Reverted rather than
# shipped unreviewed; catching Omni-Ray-like companies needs either a much more specific phrase
# (e.g. matching Omni Ray's actual multi-clause wording, not the bare sector name) or a manual
# add, not a broadened term list. See conversation 2026-07-30 for the full before/after counts.
INDUSTRIAL_DOMAIN_TERMS = [
    # Industrial machinery / equipment
    "maschinenbau", "industriemaschinen", "industrieanlagen", "anlagenbau", "industrieausrüstung",
    "machines industrielles", "équipement industriel", "construction de machines", "ingénierie industrielle",
    "macchine industriali", "attrezzature industriali", "impianti industriali",
    "industrial machinery", "industrial equipment", "machine building", "plant engineering",
    # Ship / marine equipment
    "schiffsausrüstung", "schiffbau", "schiffstechnik", "maritime ausrüstung",
    "équipement naval", "construction navale", "équipement de navires",
    "attrezzature navali", "cantieristica navale",
    "marine equipment", "shipbuilding", "naval equipment", "vessel equipment", "maritime equipment",
    # Industrial automation / measurement & control / industrial products — added 2026-10-03 after
    # Bachofen Ltd (Zweck: "Fabrikation von und Handel mit Industrieprodukten, insbesondere der
    # industriellen Automation und Mess- und Regeltechnik, Planung von Steuerungen und ganzen
    # Produktionsanlagen") was missed. Counts with a role term (live Zefix): industrieprodukt 197,
    # regeltechnik 125 (also covers "mess- und regeltechnik"), messtechnik 142, produktionsanlage 193,
    # industriellen/industrielle automation 20/18, produits industriels 99, prodotti industriali 58,
    # automazione industriale 27, automation industrielle 5. Bare "automation" (976), "steuerung"
    # (1163) and "fabrikation" (3970) deliberately left out as too broad.
    "industrieprodukt", "industriellen automation", "industrielle automation", "regeltechnik",
    "messtechnik", "produktionsanlage",
    "automation industrielle", "produits industriels",
    "automazione industriale", "prodotti industriali",
    # Marine equipment/spares, narrowed 2026-10-03. First version added bare "schiff", "shipping",
    # "maritim", "nautic", "marine", "offshore", "naval" etc. -> 1677 companies, ~all noise (generic
    # traders listing "Autos, Maschinen, Textilien, Schiffe, ..." in a laundry-list purpose, e-commerce
    # "shipping", shells mentioning "maritim" once). Kept only terms that name ship EQUIPMENT/PARTS/
    # chandlery. Shipping operators (Reederei, Schifffahrt, ship management) deliberately NOT here —
    # they are customers, not suppliers; add as a separate category if wanted.
    "schiffsbedarf", "schiffsersatzteil", "schiffsteile", "schiffsmotor", "bootsersatzteil",
    "ersatzteile für schiffe", "ersatzteile schiff", "pièces navales", "forniture navali",
   
    # Added 2026-10-03 at the user's request (Satomec SA: "Vertrieb von Bauteilen für die elektrische und
    # elektronische Industrie ... technische Vertretungen auf dem Gebiet der Automation und Elektronik"
    # was missed). Bare "automation" is broad (976 with a role term) — accepted because the planned
    # LLM triage stage filters noise. Narrow phrases first-hand from Satomec's wording.
    "automation", "automation und elektronik", "elektronische industrie", "bauteile für die elektr",
    # Ship supply / chandlery wording (live counts with role term): bootszubehör 55, schiffszubehör 16,
    # yachtzubehör 8, accessori nautici 6, accastillage 4, schiffsmakler 3, bootsbedarf 2.
    "schiffszubehör", "bootszubehör", "yachtzubehör", "bootsbedarf", "schiffsmakler",
    "accastillage", "accessori nautici",
]

# Toggle for the separate distributor/broker/reseller report (main.py runs it independently
# of SOURCES_ENABLED above).
DISTRIBUTOR_REPORT_ENABLED = True

# Commodity tier classification, applied on top of already-matched keywords purely for display —
# see filters.classify_commodity_tier(). Never gates inclusion; a record is already relevant by
# the time this runs. Tier 1 = the core GIS/MV-HV switchgear commodities this business deals in
# directly (the actual products). Tier 2 = supporting/adjacent commodities and broader branch
# descriptors (general industrial machinery, marine equipment, generic "electrical engineering"
# sector language) — still relevant, but one step removed from the core product.
# NOTE: entries here must match the *label* form produced by filters._label() — tuples like
# ("dystrybucj", "energi") become the space-joined string "dystrybucj energi" once matched.
COMMODITY_TIER_1_TERMS = {
    "mittelspannung", "hochspannung", "moyenne tension", "haute tension",
    "alta tensione", "media tensione",
    "schaltanlage", "switchgear", "poste électrique", "sous-station", "sottostazione",
    "substation", "umspannwerk", "trafostation",
    "leistungsschalter", "circuit breaker",
    "trennschalter", "disconnector", "disjoncteur", "sectionneur", "interruttore",
    "transformator", "sf6", "schaltschrank", "schaltfeld",
}

COMMODITY_TIER_2_TERMS = {
    "gussteil",
    "elektrotechnik", "energieversorgung", "schaltanlagenbau",
    "electrical engineering", "power distribution", "switchgear manufactur",
    "energetyk", "dystrybucj energi",
    "maschinenbau", "industriemaschinen", "industrieanlagen", "anlagenbau", "industrieausrüstung",
    "machines industrielles", "équipement industriel", "construction de machines", "ingénierie industrielle",
    "macchine industriali", "attrezzature industriali", "impianti industriali",
    "industrial machinery", "industrial equipment", "machine building", "plant engineering",
    "schiffsausrüstung", "schiffbau", "schiffstechnik", "maritime ausrüstung",
    "équipement naval", "construction navale", "équipement de navires",
    "attrezzature navali", "cantieristica navale",
    "marine equipment", "shipbuilding", "naval equipment", "vessel equipment", "maritime equipment",
    "schiffsbedarf", "schiffsersatzteil", "schiffsteile", "schiffsmotor", "bootsersatzteil", "ersatzteile für schiffe", "ersatzteile schiff", "pièces navales", "forniture navali", "industrieprodukt", "industriellen automation", "industrielle automation", "regeltechnik", "messtechnik", "produktionsanlage", "automation industrielle", "produits industriels", "automazione industriale", "prodotti industriali",
    "schiffszubehör", "bootszubehör", "yachtzubehör", "bootsbedarf", "schiffsmakler", "accastillage", "accessori nautici", "automation", "automation und elektronik", "elektronische industrie", "bauteile für die elektr",
}

# Human-readable activity-category grouping, derived purely from which keyword actually matched
# (see filters.classify_activity_category()) — a finer-grained sibling to the Tier 1/Tier 2 split
# above, for grouping companies on the dashboard by what they concretely deal in. Same caveat as
# commodity tier: this reflects the matched text, not the company's true specialty (a company
# could easily do more than what its one matched keyword suggests).
ACTIVITY_CATEGORY_MAP = {
    # Rozdzielnice / Switchgear (incl. SF6 gas-insulated switchgear)
    "schaltanlage": "Rozdzielnice / Switchgear", "switchgear": "Rozdzielnice / Switchgear",
    "switchgear manufactur": "Rozdzielnice / Switchgear",
    "schaltschrank": "Rozdzielnice / Switchgear", "schaltfeld": "Rozdzielnice / Switchgear",
    "schaltanlagenbau": "Rozdzielnice / Switchgear", "poste électrique": "Rozdzielnice / Switchgear",
    "sous-station": "Rozdzielnice / Switchgear", "sottostazione": "Rozdzielnice / Switchgear",
    "substation": "Rozdzielnice / Switchgear", "umspannwerk": "Rozdzielnice / Switchgear",
    "trafostation": "Rozdzielnice / Switchgear", "sf6": "Rozdzielnice / Switchgear",
    # Transformatory
    "transformator": "Transformatory",
    # Robotyka / Robotics
    "robot": "Robotyka / Robotics", "cobot": "Robotyka / Robotics",
    "automatisierungstechnik": "Robotyka / Robotics", "automatisierungslösung": "Robotyka / Robotics",
    "bildverarbeitung": "Robotyka / Robotics", "steuerungsbau": "Robotyka / Robotics",
    "sondermaschinenbau": "Robotyka / Robotics", "intralogistik": "Robotyka / Robotics",
    "handhabungstechnik": "Robotyka / Robotics", "handlingsystem": "Robotyka / Robotics",
    "palettier": "Robotyka / Robotics", "montageautomation": "Robotyka / Robotics",
    "systèmes automatisés": "Robotyka / Robotics", "sistemi di automazione": "Robotyka / Robotics",
    # Wyłączniki / rozłączniki
    "leistungsschalter": "Wyłączniki / rozłączniki", "circuit breaker": "Wyłączniki / rozłączniki",
    "trennschalter": "Wyłączniki / rozłączniki", "disconnector": "Wyłączniki / rozłączniki",
    "disjoncteur": "Wyłączniki / rozłączniki", "sectionneur": "Wyłączniki / rozłączniki",
    "interruttore": "Wyłączniki / rozłączniki",
    # SN/WN ogólne
    "mittelspannung": "SN/WN ogólne", "hochspannung": "SN/WN ogólne",
    "moyenne tension": "SN/WN ogólne", "haute tension": "SN/WN ogólne",
    "alta tensione": "SN/WN ogólne", "media tensione": "SN/WN ogólne",
    "medium voltage": "SN/WN ogólne", "high voltage": "SN/WN ogólne",
    # Odlewy / komponenty
    "gussteil": "Odlewy / komponenty",
    # Wyposażenie morskie / stoczniowe
    "schiffsausrüstung": "Wyposażenie morskie / stoczniowe", "schiffbau": "Wyposażenie morskie / stoczniowe",
    "schiffstechnik": "Wyposażenie morskie / stoczniowe", "maritime ausrüstung": "Wyposażenie morskie / stoczniowe",
    "équipement naval": "Wyposażenie morskie / stoczniowe", "construction navale": "Wyposażenie morskie / stoczniowe",
    "équipement de navires": "Wyposażenie morskie / stoczniowe", "attrezzature navali": "Wyposażenie morskie / stoczniowe",
    "cantieristica navale": "Wyposażenie morskie / stoczniowe", "marine equipment": "Wyposażenie morskie / stoczniowe",
    "shipbuilding": "Wyposażenie morskie / stoczniowe", "naval equipment": "Wyposażenie morskie / stoczniowe",
    "vessel equipment": "Wyposażenie morskie / stoczniowe", "maritime equipment": "Wyposażenie morskie / stoczniowe",
    # Maszyny przemysłowe
    "maschinenbau": "Maszyny przemysłowe", "industriemaschinen": "Maszyny przemysłowe",
    "industrieanlagen": "Maszyny przemysłowe", "anlagenbau": "Maszyny przemysłowe",
    "industrieausrüstung": "Maszyny przemysłowe", "machines industrielles": "Maszyny przemysłowe",
    "équipement industriel": "Maszyny przemysłowe", "construction de machines": "Maszyny przemysłowe",
    "ingénierie industrielle": "Maszyny przemysłowe", "macchine industriali": "Maszyny przemysłowe",
    "attrezzature industriali": "Maszyny przemysłowe", "impianti industriali": "Maszyny przemysłowe",
    "industrial machinery": "Maszyny przemysłowe", "industrial equipment": "Maszyny przemysłowe",
    "machine building": "Maszyny przemysłowe", "plant engineering": "Maszyny przemysłowe",
    # Dodane 2026-10-03 (marine/shipping + automatyka/pomiary)
    "schiffszubehör": "Wyposażenie morskie / stoczniowe",
    "bootszubehör": "Wyposażenie morskie / stoczniowe",
    "yachtzubehör": "Wyposażenie morskie / stoczniowe",
    "bootsbedarf": "Wyposażenie morskie / stoczniowe",
    "schiffsmakler": "Wyposażenie morskie / stoczniowe",
    "accastillage": "Wyposażenie morskie / stoczniowe",
    "accessori nautici": "Wyposażenie morskie / stoczniowe",
    "automation": "Elektronika / automatyka",
    "automation und elektronik": "Elektronika / automatyka",
    "elektronische industrie": "Elektronika / automatyka",
    "bauteile für die elektr": "Elektronika / automatyka",
    "schiffsbedarf": "Wyposażenie morskie / stoczniowe",
    "schiffsersatzteil": "Wyposażenie morskie / stoczniowe",
    "schiffsteile": "Wyposażenie morskie / stoczniowe",
    "schiffsmotor": "Wyposażenie morskie / stoczniowe",
    "bootsersatzteil": "Wyposażenie morskie / stoczniowe",
    "ersatzteile für schiffe": "Wyposażenie morskie / stoczniowe",
    "ersatzteile schiff": "Wyposażenie morskie / stoczniowe",
    "pièces navales": "Wyposażenie morskie / stoczniowe",
    "forniture navali": "Wyposażenie morskie / stoczniowe",
    "industrieprodukt": "Maszyny przemysłowe",
    "industriellen automation": "Maszyny przemysłowe",
    "industrielle automation": "Maszyny przemysłowe",
    "regeltechnik": "Maszyny przemysłowe",
    "messtechnik": "Maszyny przemysłowe",
    "produktionsanlage": "Maszyny przemysłowe",
    "automation industrielle": "Maszyny przemysłowe",
    "produits industriels": "Maszyny przemysłowe",
    "automazione industriale": "Maszyny przemysłowe",
    "prodotti industriali": "Maszyny przemysłowe",
    # Elektrotechnika / energetyka ogólna — najbardziej ogólna, traktowana jako fallback
    "elektrotechnik": "Elektrotechnika / energetyka ogólna",
    "energieversorgung": "Elektrotechnika / energetyka ogólna",
    "energetyk": "Elektrotechnika / energetyka ogólna",
    "electrical engineering": "Elektrotechnika / energetyka ogólna",
    "power distribution": "Elektrotechnika / energetyka ogólna",
    "dystrybucj energi": "Elektrotechnika / energetyka ogólna",
    # Obróbka mechaniczna / produkcja precyzyjna
    "feinmechanik": "Obróbka mechaniczna / produkcja precyzyjna",
    "präzisionsmechanik": "Obróbka mechaniczna / produkcja precyzyjna",
    "décolletage": "Obróbka mechaniczna / produkcja precyzyjna",
    "mechanische bearbeitung": "Obróbka mechaniczna / produkcja precyzyjna",
    "zerspanung": "Obróbka mechaniczna / produkcja precyzyjna",
    "metallbearbeitung": "Obróbka mechaniczna / produkcja precyzyjna",
    "cnc-bearbeitung": "Obróbka mechaniczna / produkcja precyzyjna",
    "cnc bearbeitung": "Obróbka mechaniczna / produkcja precyzyjna",
    "fräsen": "Obróbka mechaniczna / produkcja precyzyjna",
    "drehen": "Obróbka mechaniczna / produkcja precyzyjna",
    "schweisserei": "Obróbka mechaniczna / produkcja precyzyjna",
    "usinage": "Obróbka mechaniczna / produkcja precyzyjna",
    "mécanique de précision": "Obróbka mechaniczna / produkcja precyzyjna",
    "lavorazione meccanica": "Obróbka mechaniczna / produkcja precyzyjna",
    "meccanica di precisione": "Obróbka mechaniczna / produkcja precyzyjna",
    "cnc machining": "Obróbka mechaniczna / produkcja precyzyjna",
    "precision machining": "Obróbka mechaniczna / produkcja precyzyjna",
    "metalworking": "Obróbka mechaniczna / produkcja precyzyjna",
}

# Terms indicating real mechanical machining / precision manufacturing capability (as opposed
# to distribution/trading). Found via a data spot-check (2026-07-27): companies like
# "hr-Feinmechanik SA" (Feinmechanik = precision mechanics, literally in the name) and
# "Precisteel Sàrl" (purpose text: "Décolletage, Metall im Allgemeinen, Schweisserei" — precision
# turning, metalwork, welding) were labelled "dystrybucja/handel" in the digest because their
# purpose text also contains generic "Handel"/"Import/Export" boilerplate (extremely common
# Swiss legal-purpose language covering the sale of one's own manufactured goods) — the reason
# text picked the generic distributor-role label over their actual, more specific trade. These
# terms take priority over DISTRIBUTOR_ROLE_TERMS when building the digest reason/activity
# category (see sources/zefix.py, sources/zefix_distributors.py) so a real machining shop reads
# as "producent/obróbka mechaniczna", not "dystrybucja/handel".
MANUFACTURING_TERMS = [
    "feinmechanik", "präzisionsmechanik", "décolletage", "mechanische bearbeitung", "zerspanung",
    "metallbearbeitung", "cnc-bearbeitung", "cnc bearbeitung", "fräsen", "drehen", "schweisserei",
    "usinage", "mécanique de précision", "lavorazione meccanica", "meccanica di precisione",
    "cnc machining", "precision machining", "metalworking",
]

# Priority order when a record matched keywords from more than one category — most specific
# first, most generic last, so e.g. a record matching both "schaltanlage" and "elektrotechnik"
# is grouped under "Rozdzielnice / Switchgear", not the generic fallback. Manufacturing/machining
# ranks above the generic industrial-machinery/electrotechnical buckets since it's a much more
# specific, concrete signal of what the company actually does.
ACTIVITY_CATEGORY_PRIORITY = [
    "Rozdzielnice / Switchgear", "Transformatory", "Wyłączniki / rozłączniki", "SN/WN ogólne",
    "Robotyka / Robotics",
    "Obróbka mechaniczna / produkcja precyzyjna",
    "Odlewy / komponenty", "Wyposażenie morskie / stoczniowe", "Maszyny przemysłowe",
    "Elektronika / automatyka",
    "Elektrotechnika / energetyka ogólna",
]

# Display-time category override (see filters.classify_activity_category_display, used by
# generate.py): once a company has an LLM classification (llm_classify.py product_tags), that's
# a far richer/more accurate signal than the keyword-derived ACTIVITY_CATEGORY_MAP above — e.g.
# it split what used to be one "Elektrotechnika / energetyka ogólna" bucket covering 57% of the
# main digest into real categories (confirmed live 2026-07-30: 38/67 -> 12/67 in that fallback
# bucket, 343/363 -> 125/363 for the distributor report). Maps llm_classify.PRODUCT_TAGS values
# to the SAME category label already used above where the concept is identical (e.g. "rozdzielnice
# SN/WN" -> "Rozdzielnice / Switchgear"), so the two systems don't produce parallel/duplicate
# category names on the dashboard. Order is priority (most specific first), same spirit as
# ACTIVITY_CATEGORY_PRIORITY -- picks the first matching tag if a company has several.
LLM_TAG_TO_ACTIVITY_CATEGORY = {
    "rozdzielnice SN/WN": "Rozdzielnice / Switchgear",
    "transformatory": "Transformatory",
    "wyłączniki/rozłączniki": "Wyłączniki / rozłączniki",
    "obróbka mechaniczna/CNC": "Obróbka mechaniczna / produkcja precyzyjna",
    "odlewy/odlewnictwo": "Odlewy / komponenty",
    "łożyska": "Łożyska",
    "hydraulika/pneumatyka": "Hydraulika / pneumatyka",
    "uszczelnienia": "Uszczelnienia",
    "kable/przewody": "Kable / przewody",
    "elektronika/automatyka": "Elektronika / automatyka",
    "dystrybucja komponentów elektrycznych": "Dystrybucja komponentów elektrycznych",
    "wyposażenie morskie": "Wyposażenie morskie / stoczniowe",
    "inżynieria/projektowanie": "Inżynieria / projektowanie",
    "maszyny przemysłowe (ogólne)": "Maszyny przemysłowe",
    # "inne" deliberately unmapped -- falls through to the keyword-derived category below
}
LLM_TAG_PRIORITY = list(LLM_TAG_TO_ACTIVITY_CATEGORY.keys())

# One keyword-only split kept as a fallback for companies without an LLM classification yet
# (e.g. brand new finds from this week's fetch, before the next classification batch runs):
# "energieversorgung"-matched companies are literally power utilities/cooperatives, not
# switchgear-parts companies, and were previously lumped into the generic fallback category.
ENERGY_UTILITY_KEYWORD = "energieversorgung"
ENERGY_UTILITY_CATEGORY = "Zakład energetyczny / dostawca energii"

# Countries in scope
COUNTRIES = ["DE", "CH", "PL"]

# Relevance thresholds per category (see sources/*.py for how these are applied)
CATEGORY_THRESHOLDS = {
    "tender": "high",       # 🔴 hard keyword + branch match required
    "company": "medium",    # 🟡 new/changed company in relevant branch
    "news": "low",          # ⚪ headline + link only, no full analysis
}

# Which source modules are enabled. Toggle here as credentials/access become available.
SOURCES_ENABLED = {
    "zefix": True,
    "simap": True,
    "ted": True,
    "ezamowienia": False,  # enable once NoticeType enum values are confirmed from integration docs
    "prozorro": True,      # UA public procurement — starlink keyword group only (2026-11-26)
}


# Target NOGA (2008 numbering, as shown by registry aggregators) classes for the customer search
# (ship supply / chandlers, shipowners and operators, repairers, equipment traders). Chosen
# 2026-10-07 from the KUBB hierarchy (kubb-tool.bfs.admin.ch). Per-company NOGA is NOT available in
# bulk (LINDAS/UID public service don't return it), so target_fit.py asks the LLM to assign the most
# probable class from this list, the way BFS derives a provisional code from the purpose text.
# Tier A = core; tier B = supporting (service/repair, components, producers) — prune if too noisy.
# Deliberately excluded: food/animal/textile wholesale (462x-464x), 3012 pleasure boats, 4690.
NOGA_TARGET_CLASSES = {
    "5010": ("Sea and coastal passenger water transport", "A"),
    "5020": ("Sea and coastal freight water transport", "A"),
    "5030": ("Inland passenger water transport", "A"),
    "5040": ("Inland freight water transport", "A"),
    "5222": ("Service activities incidental to water transportation", "A"),
    "4614": ("Agents involved in the sale of machinery, industrial equipment, ships and aircraft", "A"),
    "4669": ("Wholesale of other machinery and equipment", "A"),
    "3315": ("Repair and maintenance of ships and boats", "A"),
    "3011": ("Building of ships and floating structures", "A"),
    "4671": ("Wholesale of solid, liquid and gaseous fuels and related products", "A"),
    "4674": ("Wholesale of hardware, plumbing and heating equipment and supplies", "A"),
    "4676": ("Wholesale of other intermediate products", "A"),
    "4618": ("Agents specialised in the sale of other particular products", "A"),
    "4652": ("Wholesale of electronic and telecommunications equipment and parts", "B"),
    "4662": ("Wholesale of machine tools", "B"),
    "4663": ("Wholesale of mining, construction and civil engineering machinery", "B"),
    "4666": ("Wholesale of other office machinery and equipment", "B"),
    "3312": ("Repair of machinery", "B"),
    "3314": ("Repair of electrical equipment", "B"),
    "3320": ("Installation of industrial machinery and equipment", "B"),
    "2712": ("Manufacture of electricity distribution and control apparatus", "B"),
}
