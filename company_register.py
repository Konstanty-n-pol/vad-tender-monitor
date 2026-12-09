"""Full local copy of the Swiss commercial register (Zefix), searchable offline.

Unlike sources/zefix.py, which runs keyword regexes against LINDAS and keeps only the hits
(slow, and a non-deterministic partial sample, see that module's docstring), this module
downloads EVERY company in the register into its own SQLite file and indexes it for full-text
search. Any later question ("robotics distributors in Aargau", "who mentions Schaltanlagen")
is then a local query that takes milliseconds and sees the whole register.

Data source: the same public LINDAS SPARQL endpoint (https://lindas.admin.ch/query), no
credentials. Verified live on 2026-12-09:
- 798,616 companies (admin:ZefixOrganisation); every one has a UID, schema:legalName, a legal
  form, a municipality and a postal address whose schema:addressRegion is the canton code.
- Fetching one canton with a plain triple-pattern query (no regex) is fast and returns exactly
  one row per company: canton SO, 19,042 companies, in ~3 s. So the whole register is 26 such
  queries, one per canton. If a canton's query fails, it is retried split by postal-code
  prefix (the first digit) before giving up.
- schema:name holds additional per-language trade names (several per company); they are
  fetched separately and stored in companies.other_names so searches cover them too.
- A handful of URIs repeat within one canton's result (agricultural companies carry extra
  triples); rows are deduplicated by company URI. Three UIDs appear under two different
  company URIs (in different cantons) — the last one fetched wins, so the table holds
  798,613 rows for 798,616 URIs.
- Search (search_companies.py) is a plain substring scan over companies.search_text, a
  lower-cased, accent-stripped copy of name + other names + purpose: ~0.6 s for one term over
  the whole register, and exact. An FTS5 trigram index was tried and measured: equally exact,
  ~0.02 s, but +1.5-2 GB on disk (2.85 GB file instead of ~1 GB), not worth it at this speed.
- There is no per-company registration date and no "deleted" flag in this graph. first_seen /
  last_seen are our own, and a company that disappears from the register after a COMPLETE run
  (every canton fetched) gets removed_on set; it is kept, not deleted.

Usage:
    python company_register.py update            # full download / refresh (a few minutes)
    python company_register.py update --cantons SO,ZG
    python company_register.py stats
Search it with search_companies.py.
"""
import argparse
import csv
import io
import re
import sqlite3
import sys
import time
import unicodedata
from datetime import date
from pathlib import Path

import requests

ENDPOINT = "https://lindas.admin.ch/query"
DB_PATH = Path(__file__).parent / "data" / "ch_companies.sqlite3"
TIMEOUT = 600
CANTONS = [
    "ZH", "BE", "LU", "UR", "SZ", "OW", "NW", "GL", "ZG", "FR", "SO", "BS", "BL",
    "SH", "AR", "AI", "SG", "GR", "AG", "TG", "TI", "VD", "VS", "NE", "GE", "JU",
]

# Same convention as sources/zefix.py: Swiss practice appends the status to the registered name
# ("X AG in Liquidation", "X SA en liquidation", "in liquidazione", "in Liq.", "i.L.").
LIQUIDATION_NAME_RE = re.compile(
    r"\b(?:in|en)\s+liq(?:uidation|uidazione)?\b\.?"
    r"|\bliquida(?:tion|zione)\s*\)?\s*$"
    r"|\si\.\s?L\.\s*\)?\s*$",
    re.IGNORECASE,
)

_PREFIXES = """
PREFIX schema: <http://schema.org/>
PREFIX admin: <https://schema.ld.admin.ch/>
"""

_COMPANIES_QUERY = _PREFIXES + """
SELECT ?c ?uid ?legalName ?description ?legalForm ?street ?postalCode ?locality ?muni WHERE {{
  ?c a admin:ZefixOrganisation ; schema:legalName ?legalName ; schema:additionalType ?legalForm ;
     schema:address ?adr ; admin:municipality ?muni ; schema:identifier ?uidNode .
  ?adr schema:addressRegion "{canton}" .
  ?uidNode schema:name "CompanyUID" ; schema:value ?uid .
  OPTIONAL {{ ?c schema:description ?description }}
  OPTIONAL {{ ?adr schema:streetAddress ?street }}
  OPTIONAL {{ ?adr schema:postalCode ?postalCode }}
  OPTIONAL {{ ?adr schema:addressLocality ?locality }}
  {extra_filter}
}}
"""

_NAMES_QUERY = _PREFIXES + """
SELECT ?c ?name WHERE {{
  ?c a admin:ZefixOrganisation ; schema:name ?name ; schema:address ?adr .
  ?adr schema:addressRegion "{canton}" .
  {extra_filter}
}}
"""

_LEGAL_FORMS_QUERY = _PREFIXES + """
SELECT ?lf ?name WHERE {
  ?lf schema:inDefinedTermset <https://ld.admin.ch/ech/97/legalforms> ; schema:name ?name .
  FILTER(lang(?name) = "de")
}
"""

_MUNICIPALITIES_QUERY = _PREFIXES + """
SELECT ?m ?name WHERE { ?m a admin:Municipality ; schema:name ?name . }
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    uid TEXT PRIMARY KEY,            -- CHE123456789 (display: CHE-123.456.789)
    zefix_id INTEGER NOT NULL,
    name TEXT NOT NULL,              -- schema:legalName
    other_names TEXT,                -- other schema:name values (trade names per language), ' | '
    legal_form_code TEXT,            -- eCH-0097, e.g. 0106
    legal_form TEXT,                 -- e.g. Aktiengesellschaft
    purpose TEXT,                    -- Zweck / but social / scopo
    street TEXT,
    postal_code TEXT,
    locality TEXT,
    canton TEXT NOT NULL,
    municipality_id INTEGER,
    municipality TEXT,
    in_liquidation INTEGER NOT NULL DEFAULT 0,
    url TEXT NOT NULL,               -- LINDAS page for the company
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    removed_on TEXT,                 -- set when a complete run no longer finds the company
    search_text TEXT NOT NULL        -- normalize(name | other_names | purpose), see normalize()
);
CREATE INDEX IF NOT EXISTS idx_companies_canton ON companies(canton);
CREATE INDEX IF NOT EXISTS idx_companies_legal_form ON companies(legal_form_code);
CREATE INDEX IF NOT EXISTS idx_companies_postal ON companies(postal_code);
CREATE INDEX IF NOT EXISTS idx_companies_zefix_id ON companies(zefix_id);

CREATE TABLE IF NOT EXISTS register_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT NOT NULL,
    cantons TEXT NOT NULL,
    complete INTEGER NOT NULL,
    companies_seen INTEGER NOT NULL,
    companies_new INTEGER NOT NULL,
    companies_removed INTEGER NOT NULL,
    seconds REAL NOT NULL
);
"""




def normalize(text: str) -> str:
    """Lower-case, strip accents, ß->ss: 'Überwachung Zürich Straße' -> 'uberwachung zurich strasse'.
    Applied to both the stored search_text and the search terms, so either spelling matches."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def format_uid(uid: str) -> str:
    """CHE100435947 -> CHE-100.435.947"""
    d = uid[3:]
    return f"CHE-{d[0:3]}.{d[3:6]}.{d[6:9]}" if len(d) == 9 else uid


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def _sparql_csv(query: str, retries: int = 3) -> list:
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(
                ENDPOINT, data={"query": query}, headers={"Accept": "text/csv"}, timeout=TIMEOUT
            )
            resp.raise_for_status()
            resp.encoding = "utf-8"
            return list(csv.DictReader(io.StringIO(resp.text)))
        except requests.RequestException as e:
            last_err = e
            print(f"  [retry {attempt}/{retries}] {e}", file=sys.stderr)
            time.sleep(5 * attempt)
    raise last_err


def _fetch_canton(template: str, canton: str) -> list:
    """Whole canton in one query; on failure, split by first digit of the postal code."""
    try:
        return _sparql_csv(template.format(canton=canton, extra_filter=""))
    except requests.RequestException:
        print(f"  [{canton}] full query failed, splitting by postal code", file=sys.stderr)
    rows = []
    for digit in "123456789":
        flt = (f'?adr schema:postalCode ?pcf . FILTER(STRSTARTS(STR(?pcf), "{digit}"))')
        rows += _sparql_csv(template.format(canton=canton, extra_filter=flt))
    # companies without a postal code would be missed by the split; report rather than hide it
    print(f"  [{canton}] fetched {len(rows)} rows via postal-code split", file=sys.stderr)
    return rows


def _lookup_labels() -> tuple:
    legal_forms = {r["lf"]: r["name"] for r in _sparql_csv(_LEGAL_FORMS_QUERY)}
    municipalities = {}
    for r in _sparql_csv(_MUNICIPALITIES_QUERY):
        municipalities.setdefault(r["m"], r["name"])
    return legal_forms, municipalities


def _tail_id(uri: str):
    tail = uri.rstrip("/").rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else None


def update(cantons=None, path: Path = DB_PATH) -> dict:
    started = time.time()
    today = date.today().isoformat()
    cantons = cantons or CANTONS
    complete = set(cantons) == set(CANTONS)
    legal_forms, municipalities = _lookup_labels()
    print(f"labels: {len(legal_forms)} legal forms, {len(municipalities)} municipalities")

    conn = connect(path)
    seen = new = 0
    failed = []
    for canton in cantons:
        t0 = time.time()
        try:
            rows = _fetch_canton(_COMPANIES_QUERY, canton)
            name_rows = _fetch_canton(_NAMES_QUERY, canton)
        except requests.RequestException as e:
            print(f"[{canton}] FAILED: {e}", file=sys.stderr)
            failed.append(canton)
            continue

        names_by_uri = {}
        for r in name_rows:
            n = r["name"].strip()
            lst = names_by_uri.setdefault(r["c"], [])
            if n and n not in lst:
                lst.append(n)

        seen_uris = set()
        canton_new = 0
        for r in rows:
            uid = r["uid"]
            if r["c"] in seen_uris:
                continue  # duplicate row for the same company, see module docstring
            seen_uris.add(r["c"])
            name = r["legalName"].strip()
            other = [n for n in names_by_uri.get(r["c"], []) if n != name]
            other_names = " | ".join(other) or None
            purpose = r["description"] or None
            lf_code = r["legalForm"].rsplit("/", 1)[-1]
            values = dict(
                uid=uid, zefix_id=_tail_id(r["c"]), name=name, other_names=other_names,
                legal_form_code=lf_code, legal_form=legal_forms.get(r["legalForm"]),
                purpose=purpose,
                street=r["street"] or None, postal_code=r["postalCode"] or None,
                locality=r["locality"] or None, canton=canton,
                municipality_id=_tail_id(r["muni"]), municipality=municipalities.get(r["muni"]),
                in_liquidation=int(bool(LIQUIDATION_NAME_RE.search(name))), url=r["c"],
                search_text=normalize(" | ".join([name, *other, purpose or ""])),
                today=today,
            )
            cur = conn.execute(
                """UPDATE companies SET zefix_id=:zefix_id, name=:name, other_names=:other_names,
                   legal_form_code=:legal_form_code, legal_form=:legal_form, purpose=:purpose,
                   street=:street, postal_code=:postal_code, locality=:locality, canton=:canton,
                   municipality_id=:municipality_id, municipality=:municipality,
                   in_liquidation=:in_liquidation, url=:url, search_text=:search_text,
                   last_seen=:today, removed_on=NULL
                   WHERE uid=:uid""",
                values,
            )
            if cur.rowcount == 0:
                conn.execute(
                    """INSERT INTO companies (uid, zefix_id, name, other_names, legal_form_code,
                       legal_form, purpose, street, postal_code, locality, canton,
                       municipality_id, municipality, in_liquidation, url, search_text,
                       first_seen, last_seen)
                       VALUES (:uid, :zefix_id, :name, :other_names, :legal_form_code,
                       :legal_form, :purpose, :street, :postal_code, :locality, :canton,
                       :municipality_id, :municipality, :in_liquidation, :url, :search_text,
                       :today, :today)""",
                    values,
                )
                canton_new += 1

        conn.commit()
        seen += len(seen_uris)
        new += canton_new
        print(f"[{canton}] {len(seen_uris):>7} companies, {canton_new:>6} new  "
              f"({time.time() - t0:.1f}s)")

    removed = 0
    if complete and not failed:
        removed = conn.execute(
            "UPDATE companies SET removed_on = ? WHERE last_seen < ? AND removed_on IS NULL",
            (today, today),
        ).rowcount
    else:
        print("partial run: removals not marked (needs every canton fetched successfully)")

    secs = time.time() - started
    conn.execute(
        """INSERT INTO register_runs (run_date, cantons, complete, companies_seen,
           companies_new, companies_removed, seconds) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (today, ",".join(c for c in cantons if c not in failed),
         int(complete and not failed), seen, new, removed, round(secs, 1)),
    )
    conn.commit()
    conn.close()
    result = dict(seen=seen, new=new, removed=removed, failed=failed, seconds=round(secs, 1))
    print(result)
    return result


def stats(path: Path = DB_PATH) -> None:
    conn = connect(path)
    q = lambda sql: conn.execute(sql).fetchall()
    print("companies:", q("SELECT count(*) FROM companies")[0][0])
    print("active (not removed, not in liquidation):",
          q("SELECT count(*) FROM companies WHERE removed_on IS NULL AND in_liquidation = 0")[0][0])
    print("in liquidation:", q("SELECT count(*) FROM companies WHERE in_liquidation = 1")[0][0])
    print("with purpose text:", q("SELECT count(*) FROM companies WHERE purpose IS NOT NULL")[0][0])
    print("per canton:", q("SELECT canton, count(*) FROM companies GROUP BY 1 ORDER BY 2 DESC"))
    print("top legal forms:", q("""SELECT legal_form, count(*) FROM companies
                                   GROUP BY 1 ORDER BY 2 DESC LIMIT 8"""))
    print("last runs:", q("SELECT * FROM register_runs ORDER BY id DESC LIMIT 3"))
    print(f"file size: {path.stat().st_size / 1e6:.0f} MB")
    conn.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("update", help="download / refresh the register")
    up.add_argument("--cantons", help="comma-separated canton codes (default: all 26)")
    sub.add_parser("stats", help="show what is in the local database")
    args = ap.parse_args()
    if args.cmd == "update":
        cantons = [c.strip().upper() for c in args.cantons.split(",")] if args.cantons else None
        bad = [c for c in cantons or [] if c not in CANTONS]
        if bad:
            ap.error(f"unknown canton(s): {', '.join(bad)}")
        update(cantons)
    else:
        stats()


if __name__ == "__main__":
    main()
