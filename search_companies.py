"""Search the local copy of the Swiss commercial register (built by company_register.py).

Every TERM must match (AND). Inside one term, "|" separates alternatives (OR). Matching is a
substring match over name, other trade names and purpose text, case- and accent-insensitive,
so German compounds are caught: "schaltanlag" finds "Mittelspannungsschaltanlagen".

Examples:
    python search_companies.py schaltanlag
    python search_companies.py robot "handel|vertrieb|distribu|commerce" --canton AG,ZH
    python search_companies.py "mittelspannung|moyenne tension|media tensione" --count
    python search_companies.py transformator --not "immobilien|holding" --csv out.csv
    python search_companies.py --name "ABB" --legal-form aktien
"""
import argparse
import csv
import sqlite3
import sys
from pathlib import Path

from company_register import DB_PATH, format_uid, normalize

OUTPUT_FIELDS = [
    "name", "uid", "legal_form", "street", "postal_code", "locality", "canton",
    "municipality", "purpose", "other_names", "in_liquidation", "first_seen", "url",
]


def _alternatives(term: str) -> list:
    return [normalize(a.strip()) for a in term.split("|") if a.strip()]


def build_query(terms=(), exclude=(), name=None, cantons=None, legal_form=None, postal=None,
                include_liquidation=False, include_removed=False):
    where, params = [], []
    for term in terms:
        alts = _alternatives(term)
        if alts:
            where.append("(" + " OR ".join("instr(search_text, ?) > 0" for _ in alts) + ")")
            params += alts
    for term in exclude:
        alts = _alternatives(term)
        if alts:
            where.append("NOT (" + " OR ".join("instr(search_text, ?) > 0" for _ in alts) + ")")
            params += alts
    if name:
        alts = [a.strip() for a in name.split("|") if a.strip()]
        where.append("(" + " OR ".join("name LIKE ?" for _ in alts) + ")")
        params += [f"%{a}%" for a in alts]
    if cantons:
        where.append(f"canton IN ({','.join('?' for _ in cantons)})")
        params += cantons
    if legal_form:
        where.append("legal_form LIKE ?")
        params.append(f"%{legal_form}%")
    if postal:
        where.append("postal_code LIKE ?")
        params.append(f"{postal}%")
    if not include_liquidation:
        where.append("in_liquidation = 0")
    if not include_removed:
        where.append("removed_on IS NULL")
    return (" WHERE " + " AND ".join(where)) if where else "", params


def search(terms=(), limit=None, db_path: Path = DB_PATH, **filters) -> list:
    """Return matching companies as dicts, ordered by canton then name."""
    where, params = build_query(terms, **filters)
    sql = f"SELECT {', '.join(OUTPUT_FIELDS)} FROM companies{where} ORDER BY canton, name"
    if limit:
        sql += f" LIMIT {int(limit)}"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def count(terms=(), db_path: Path = DB_PATH, **filters) -> list:
    """(canton, count) pairs for the matches, largest first."""
    where, params = build_query(terms, **filters)
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            f"SELECT canton, count(*) FROM companies{where} GROUP BY canton ORDER BY 2 DESC",
            params,
        ).fetchall()
    finally:
        conn.close()


def _snippet(purpose: str, terms, width: int = 110) -> str:
    text = " ".join((purpose or "").split())
    norm = normalize(text)
    pos = -1
    for term in terms:
        for alt in _alternatives(term):
            pos = norm.find(alt)
            if pos >= 0:
                break
        if pos >= 0:
            break
    # normalize() keeps the length of ordinary text (it may grow for ß/ligatures), so the
    # position is close enough to centre the snippet
    start = max(0, min(pos, len(text)) - width // 3) if pos >= 0 else 0
    out = text[start:start + width]
    return ("…" if start else "") + out + ("…" if start + width < len(text) else "")


def main():
    ap = argparse.ArgumentParser(
        description="Search the local Swiss company register.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 2)[2],
    )
    ap.add_argument("terms", nargs="*", help='all must match; "a|b" = a or b')
    ap.add_argument("--not", dest="exclude", action="append", default=[],
                    help='exclude companies matching this (repeatable, "a|b" allowed)')
    ap.add_argument("--name", help='match in the company name only, e.g. "ABB|Siemens"')
    ap.add_argument("--canton", help="comma-separated canton codes, e.g. ZH,AG")
    ap.add_argument("--legal-form", help='substring of the legal form, e.g. "aktien", "GmbH"')
    ap.add_argument("--postal", help="postal code prefix, e.g. 80 for Zürich city")
    ap.add_argument("--include-liquidation", action="store_true",
                    help="also show companies in liquidation (hidden by default)")
    ap.add_argument("--include-removed", action="store_true",
                    help="also show companies no longer in the register")
    ap.add_argument("--limit", type=int, default=50, help="rows to print (default 50, 0 = all)")
    ap.add_argument("--count", action="store_true", help="only print counts per canton")
    ap.add_argument("--csv", help="write ALL matches to this CSV file")
    args = ap.parse_args()

    if not DB_PATH.exists():
        sys.exit(f"{DB_PATH} not found: run `python company_register.py update` first")
    if not (args.terms or args.name or args.canton or args.legal_form or args.postal):
        ap.error("give at least one search term or filter")

    filters = dict(
        exclude=args.exclude, name=args.name,
        cantons=[c.strip().upper() for c in args.canton.split(",")] if args.canton else None,
        legal_form=args.legal_form, postal=args.postal,
        include_liquidation=args.include_liquidation, include_removed=args.include_removed,
    )
    per_canton = count(args.terms, **filters)
    total = sum(n for _, n in per_canton)
    print(f"{total} companies match" + (
        ": " + ", ".join(f"{c} {n}" for c, n in per_canton) if per_canton else ""))
    if args.count or not total:
        return

    if args.csv:
        rows = search(args.terms, **filters)
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:  # BOM: Excel-friendly
            w = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS)
            w.writeheader()
            for r in rows:
                w.writerow({**r, "uid": format_uid(r["uid"])})
        print(f"wrote {len(rows)} rows to {args.csv}")

    shown = search(args.terms, limit=args.limit or None, **filters)
    for r in shown:
        place = " ".join(x for x in (r["postal_code"], r["locality"]) if x)
        print(f"\n{r['name']}  [{format_uid(r['uid'])}]  {r['legal_form'] or ''}")
        street = ", ".join(line.strip() for line in (r["street"] or "").splitlines() if line.strip())
        print(f"  {street}, {place} ({r['canton']})")
        print(f"  {_snippet(r['purpose'], args.terms or [r['name']])}")
    if len(shown) < total:
        print(f"\n… {total - len(shown)} more (use --limit 0 or --csv)")


if __name__ == "__main__":
    main()
