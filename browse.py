"""Open the Swiss company database in the web browser (Datasette).

    python browse.py            # opens http://127.0.0.1:8001/search in the browser
    python browse.py --port 8050

Creates two friendly views first (firmy = companies + contacts, osoby = current people),
then starts Datasette with browse/metadata.yml and the search functions in browse/plugins.
Stop it with Ctrl+C in the Terminal.
"""
import argparse
import subprocess
import sys
from pathlib import Path

import company_contacts
import company_enrich
import company_people
import company_research
from company_register import DB_PATH

HERE = Path(__file__).parent
UID_FMT = "'CHE-' || substr({c}, 4, 3) || '.' || substr({c}, 7, 3) || '.' || substr({c}, 10, 3)"

VIEWS = f"""
DROP VIEW IF EXISTS firmy;
CREATE VIEW firmy AS
SELECT c.name AS nazwa, {UID_FMT.format(c='c.uid')} AS uid, c.legal_form AS forma_prawna,
       c.street AS ulica, c.postal_code AS kod, c.locality AS miejscowosc, c.canton AS kanton,
       k.website AS strona, k.emails AS emaile, k.phones AS telefony, c.purpose AS cel,
       c.in_liquidation AS w_likwidacji, c.first_seen AS w_bazie_od, c.uid AS uid_raw
FROM companies c LEFT JOIN company_contacts k ON k.uid = c.uid
WHERE c.removed_on IS NULL;

DROP VIEW IF EXISTS osoby;
CREATE VIEW osoby AS
SELECT coalesce(p.last_name, p.org_name) AS nazwisko, p.first_names AS imiona,
       p.residence AS miejsce_zamieszkania, p.role AS funkcja, p.signature AS podpis,
       c.name AS firma, {UID_FMT.format(c='p.uid')} AS uid, c.canton AS kanton,
       p.pub_date AS od, p.kind AS rodzaj, p.person_key AS klucz, p.uid AS uid_raw
FROM company_people_current p LEFT JOIN companies c ON c.uid = p.uid;
"""


def main():
    ap = argparse.ArgumentParser(description="Open the database in the browser")
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--no-open", action="store_true", help="do not open the browser")
    args = ap.parse_args()
    if not DB_PATH.exists():
        sys.exit(f"{DB_PATH} not found: run `python company_register.py update` first")

    company_contacts.connect().close()           # make sure all tables exist
    company_enrich.connect().close()             # shortlist, news, profiles
    company_research.connect().close()           # deep research reports
    conn = company_people.connect()
    conn.executescript(VIEWS)
    conn.commit()
    conn.close()

    cmd = [sys.executable, "-m", "datasette", str(DB_PATH),
           "--metadata", str(HERE / "browse" / "metadata.yml"),
           "--plugins-dir", str(HERE / "browse" / "plugins"),
           "--port", str(args.port),
           "--setting", "sql_time_limit_ms", "60000",
           "--setting", "facet_time_limit_ms", "3000",
           "--setting", "default_page_size", "100"]
    url = f"http://127.0.0.1:{args.port}/search"
    print(f"Wyszukiwarka: {url}   (zatrzymanie: Ctrl+C)")
    if not args.no_open:
        import threading, webbrowser
        threading.Timer(3, webbrowser.open, [url]).start()
    # cwd = project folder, so the plugins can import query_translate / company_register
    subprocess.run(cmd, cwd=HERE)


if __name__ == "__main__":
    main()
