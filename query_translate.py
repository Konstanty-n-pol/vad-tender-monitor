"""Turn an English search phrase into register search terms in German, French and Italian.

Swiss company purposes are written in DE, FR or IT. "ship spare parts" becomes
    schiff|navire|nave|marine|ship  ersatzteil|piece de rechange|pieces detachees|ricambi|spare part
i.e. one group per concept (all groups must match, any word inside a group may), the same
syntax search_companies.py and the browser use. Claude does the translation (needs
ANTHROPIC_API_KEY in .env); results are cached in the database, so each phrase is translated
once. Without a key the phrase is used as typed.

A phrase starting with "=" is never translated: "=schaltanlag handel|vertrieb" is used as is.
"""
import json
import os
import sqlite3

from dotenv import load_dotenv

from company_register import DB_PATH, normalize

load_dotenv()
MODEL = "claude-haiku-5-5"
SCHEMA = """CREATE TABLE IF NOT EXISTS query_translations (
    phrase TEXT PRIMARY KEY, expansion TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)"""

PROMPT_VERSION = "v3"  # part of the cache key: changing the prompt re-translates phrases

SYSTEM = """You turn an English search phrase into substring search terms for Swiss \
commercial-register purpose texts ("Zweck"), which are written in German, French or Italian \
(sometimes English). A sales manager uses this to find suppliers and customers, so RECALL \
matters more than precision: they filter the results by hand afterwards.

Think about how such a company actually describes itself in its registered purpose. Purpose \
texts are generic and rarely use buzzwords: a robotics integrator writes "Automatisierung", \
"Sondermaschinen", "Handhabungssysteme", "Steuerungstechnik", "Anlagenbau", not \
"Robotik-Integrator". So for each concept give 6-20 terms: the direct translations in German, \
French, Italian and English PLUS the closely related words such companies typically use.

Groups: every group must match, so keep groups few. Make a separate group only for a truly \
separate required condition (e.g. a product AND an activity like trading: "ship spare parts \
trading" -> [ship terms], [spare part terms]). Role and company words (integrator, supplier, \
provider, company, specialist, manufacturer, distributor, service) are NOT a group unless the \
role itself is the point (e.g. "distributor" when the user clearly wants traders only) - fold \
their meaning into the main group instead. Most searches need 1 group, some 2, rarely 3.
Rules for terms:
- lower case, no accents (a, e, u instead of ä, é, ü), no quotes;
- use word STEMS that also match inflections and German compounds: "schaltanlag" matches \
"Mittelspannungsschaltanlagen", "ersatzteil" matches "Ersatzteilen", "robot" matches \
"Robotik"/"robotique"/"robotica";
- at least 4 characters, never generic words that would match everything (handel, service, \
produkt, waren, commerce, vente, vendita are fine ONLY if the concept itself is trade/sale);
- spaces inside a term are allowed for fixed expressions ("pieces de rechange").
Concepts that are only filler ("companies", "firms", "in Switzerland") get no group.
Also give "core": 2-8 stems that ONLY a company truly doing this would write (for robotics: robot, cobot, roboter; for switchgear: schaltanlag, appareillage). Not the broad related words. They are used to rank the results: core hits first, related-only hits after.
Optionally list exclude terms only when the user asks to exclude something ("not", "without")."""

OUT_SCHEMA = {
    "type": "object",
    "properties": {
        "groups": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
        "exclude": {"type": "array", "items": {"type": "string"}},
        "core": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["groups", "exclude", "core"],
    "additionalProperties": False,
}


def _clean(term: str) -> str:
    return " ".join(normalize(term).replace("|", " ").replace("_", " ").split())


def to_query(groups: list, exclude: list) -> str:
    """Build the matches() syntax. Spaces separate groups, so inner spaces become '_'."""
    parts = []
    for g in groups:
        terms = [t for t in dict.fromkeys(_clean(x) for x in g) if len(t) >= 3]
        if terms:
            parts.append("|".join(t.replace(" ", "_") for t in terms))
    for x in exclude:
        t = _clean(x)
        if len(t) >= 3:
            parts.append("-" + t.replace(" ", "_"))
    return " ".join(parts)


def translate(phrase: str, db_path=DB_PATH) -> tuple:
    """(query, note). note says how the phrase was handled."""
    query, _core, note = translate_full(phrase, db_path)
    return query, note


CORE_SEP = "\n#core:"   # the cache stores "query" + CORE_SEP + "core1|core2"


def translate_full(phrase: str, db_path=DB_PATH) -> tuple:
    """(query, core, note). core = the most specific terms, used to rank results."""
    phrase = " ".join((phrase or "").split())
    if not phrase:
        return "", "", ""
    if phrase.startswith("="):
        return phrase[1:].strip(), "", "used as typed"
    key = f"{PROMPT_VERSION}:{phrase.lower()}"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(SCHEMA)
        row = conn.execute("SELECT expansion FROM query_translations WHERE phrase = ?",
                           (key,)).fetchone()
        if row:
            query, _, core = row[0].partition(CORE_SEP)
            return query, core, "translated (cached)"
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return phrase, "", "not translated: ANTHROPIC_API_KEY missing in .env"
        import anthropic
        client = anthropic.Anthropic()
        resp = client.messages.create(
            model=MODEL, max_tokens=1500, system=SYSTEM,
            messages=[{"role": "user", "content": phrase}],
            output_config={"format": {"type": "json_schema", "schema": OUT_SCHEMA}},
        )
        data = json.loads(next(b.text for b in resp.content if b.type == "text"))
        query = to_query(data["groups"], data["exclude"]) or phrase
        core = "|".join(t for t in dict.fromkeys(_clean(x) for x in data.get("core", []))
                        if len(t) >= 3)
        conn.execute("INSERT OR REPLACE INTO query_translations (phrase, expansion) VALUES (?, ?)",
                     (key, query + CORE_SEP + core))
        conn.commit()
        return query, core, "translated"
    except Exception as e:  # never break the search page because of the translation
        return phrase, "", f"not translated ({type(e).__name__}: {e})"
    finally:
        conn.close()


if __name__ == "__main__":
    import sys
    print(translate(" ".join(sys.argv[1:]) or "ship spare parts"))
