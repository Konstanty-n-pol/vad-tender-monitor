"""Shortlist + enrichment: you pick companies, the script collects everything else about them.

Flow:
  1. On the search page (/search) tick the box next to a company -> it lands in `shortlist`.
  2. Run enrichment (button on /shortlist, or `python company_enrich.py run`). For every
     picked company that has not been enriched yet it collects:
       - website, e-mails, phones          (company_contacts: free, Tavily only as fallback)
       - board / management from SHAB       (company_people: free)
       - news and web mentions              (Tavily: 1 search per company)
       - short profile: what they do, products, customers, recent signals
                                            (Claude Haiku: 1 call per company)
  3. Everything is saved, so a company is never paid for twice (unless you use --refresh).

Commands:
    python company_enrich.py add CHE-294.833.942 [more UIDs]
    python company_enrich.py remove CHE-294.833.942
    python company_enrich.py list
    python company_enrich.py run [--refresh]
"""
import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import urlparse

import requests

import company_contacts as cc
import company_people as cp
from company_register import format_uid

MODEL = "claude-haiku-5-5"   # cheap model, good enough for a short profile
WORKERS = 4                  # companies processed at the same time
SITE_CHARS = 6000            # how much website text goes to Claude (keeps the cost low)

SCHEMA = """
CREATE TABLE IF NOT EXISTS shortlist (
    uid TEXT PRIMARY KEY,
    added_on TEXT NOT NULL,
    enriched_on TEXT,          -- empty = still to do
    enrich_note TEXT           -- what worked / what did not
);
CREATE TABLE IF NOT EXISTS company_news (
    uid TEXT NOT NULL, url TEXT NOT NULL, title TEXT, published TEXT, snippet TEXT,
    found_on TEXT, PRIMARY KEY (uid, url)
);
CREATE TABLE IF NOT EXISTS company_profile (
    uid TEXT PRIMARY KEY, summary TEXT, products TEXT, customers TEXT, signals TEXT,
    size_hint TEXT, made_on TEXT
);
"""

PROFILE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "2-3 sentences: what the company does"},
        "products": {"type": "string", "description": "main products / services, comma list"},
        "customers": {"type": "string", "description": "industries / customer types they serve"},
        "signals": {"type": "string", "description": "recent events useful for sales: "
                    "expansion, new projects, hiring, new owner, problems. Empty if none."},
        "size_hint": {"type": "string", "description": "size clue if stated (employees, "
                      "sites), else empty"},
    },
    "required": ["summary", "products", "customers", "signals", "size_hint"],
    "additionalProperties": False,
}


def connect():
    conn = cp.connect()                         # also creates contacts/people tables
    cc.connect().close()
    conn.executescript(SCHEMA)
    conn.execute("PRAGMA busy_timeout = 30000")  # wait if the web page is writing too
    return conn


def _uid(s):
    return cc._uid_arg(s)


# ------------------------------------------------------------------ the paid / slow parts

def find_news(company: dict, max_results: int = 8) -> list:
    """Tavily web search for the company name (1 credit). Skips directory sites."""
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return []
    query = f'"{company["name"]}" {company["locality"] or ""}'.strip()
    try:
        r = requests.post(cc.TAVILY_URL, json={"query": query, "max_results": max_results},
                          headers={"Authorization": f"Bearer {key}"}, timeout=30)
        r.raise_for_status()
        results = r.json().get("results") or []
    except (requests.RequestException, ValueError) as e:
        print(f"  [tavily] {company['name']}: {e}", file=sys.stderr)
        return []
    out = []
    for res in results:
        host = urlparse(res.get("url") or "").netloc
        if host and not cc.DIRECTORY_HOSTS.search(host):
            out.append(dict(url=res["url"], title=res.get("title"),
                            published=res.get("published_date"),
                            snippet=(res.get("content") or "")[:500]))
    return out


def site_text(website: str) -> str:
    """Visible text of the homepage (free)."""
    if not website:
        return ""
    _, page = cc._fetch(requests.Session(), website)
    return cc._visible_text(page)[:SITE_CHARS] if page else ""


def make_profile(company: dict, text: str, news: list) -> dict:
    """One Claude Haiku call -> short sales profile. Empty dict if no key or no material."""
    if not os.environ.get("ANTHROPIC_API_KEY") or not (text or news or company["purpose"]):
        return {}
    import anthropic
    material = (f"Company: {company['name']}, {company['locality']} ({company['canton']})\n"
                f"Register purpose: {company['purpose'] or '-'}\n\n"
                f"Website text:\n{text or '-'}\n\nWeb mentions:\n"
                + "\n".join(f"- {n['title']} ({n['published'] or 'no date'}): {n['snippet']}"
                            for n in news))
    resp = anthropic.Anthropic().messages.create(
        model=MODEL, max_tokens=800,
        system="You write short, factual English company profiles for a B2B sales person. "
               "Use only the material given. Texts may be German, French or Italian.",
        messages=[{"role": "user", "content": material}],
        output_config={"format": {"type": "json_schema", "schema": PROFILE_SCHEMA}},
    )
    return json.loads(next(b.text for b in resp.content if b.type == "text"))


def gather(company: dict, website: str, need_contacts: bool) -> dict:
    """All network work for one company (runs in a thread, no database access)."""
    out, notes = {}, []
    try:
        if need_contacts:
            out["contacts"] = cc.find_contacts(company)
            website = out["contacts"].get("website")
        out["news"] = find_news(company)
        notes.append(f"{len(out['news'])} web mentions")
        out["profile"] = make_profile(company, site_text(website), out["news"])
        notes.append("profile ok" if out["profile"] else "no profile")
    except Exception as e:  # one bad company must not stop the others
        notes.append(f"error: {type(e).__name__}: {e}")
    out["note"] = ", ".join(notes)
    return out


# ------------------------------------------------------------------ commands

def add(conn, uids):
    for u in uids:
        conn.execute("INSERT OR IGNORE INTO shortlist (uid, added_on) VALUES (?, ?)",
                     (u, date.today().isoformat()))
    conn.commit()


def run(refresh=False, progress=print):
    """Enrich every picked company that is not done yet (or all with refresh=True)."""
    conn = connect()
    where = "" if refresh else "WHERE s.enriched_on IS NULL"
    uids = [r[0] for r in conn.execute(f"SELECT s.uid FROM shortlist s {where}")]
    if not uids:
        progress("nothing to do")
        return 0
    companies = {u: cc._load(conn, u) for u in uids}
    for u in uids:
        row = conn.execute("SELECT name, locality, canton, purpose FROM companies WHERE uid=?",
                           (u,)).fetchone()
        companies[u]["purpose"] = row[3] if row else None
    known = {r[0]: r[1] for r in conn.execute(
        f"SELECT uid, website FROM company_contacts WHERE uid IN ({','.join('?' * len(uids))})",
        uids)}
    done = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {u: pool.submit(gather, companies[u], known.get(u), refresh or u not in known)
                for u in uids}
        for u, job in jobs.items():
            res = job.result()
            today = date.today().isoformat()
            if "contacts" in res:
                cc._save(conn, u, res["contacts"])
            for n in res.get("news", []):
                conn.execute("INSERT OR REPLACE INTO company_news VALUES (?,?,?,?,?,?)",
                             (u, n["url"], n["title"], n["published"], n["snippet"], today))
            p = res.get("profile")
            if p:
                conn.execute("INSERT OR REPLACE INTO company_profile VALUES (?,?,?,?,?,?,?)",
                             (u, p["summary"], p["products"], p["customers"], p["signals"],
                              p["size_hint"], today))
            try:   # people from SHAB (free), once per company
                if refresh or not conn.execute(
                        "SELECT 1 FROM shab_company_backfill WHERE uid=?", (u,)).fetchone():
                    cp.backfill_company(conn, u, quiet=True)
            except Exception as e:
                res["note"] += f", SHAB error: {e}"
            conn.execute("UPDATE shortlist SET enriched_on=?, enrich_note=? WHERE uid=?",
                         (today, res["note"], u))
            conn.commit()
            done += 1
            progress(f"{done}/{len(uids)} {companies[u]['name']}: {res['note']}")
    conn.close()
    return done


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="put companies on the shortlist")
    a.add_argument("uids", nargs="+")
    r = sub.add_parser("remove", help="take companies off the shortlist")
    r.add_argument("uids", nargs="+")
    sub.add_parser("list", help="show the shortlist")
    ru = sub.add_parser("run", help="collect data for picked companies")
    ru.add_argument("--refresh", action="store_true", help="redo already enriched ones (costs)")
    args = ap.parse_args()

    conn = connect()
    if args.cmd == "add":
        add(conn, [_uid(u) for u in args.uids])
    elif args.cmd == "remove":
        conn.executemany("DELETE FROM shortlist WHERE uid=?", [(_uid(u),) for u in args.uids])
        conn.commit()
    elif args.cmd == "list":
        for uid, name, town, done, note in conn.execute(
                "SELECT s.uid, c.name, c.locality, s.enriched_on, s.enrich_note FROM shortlist s "
                "LEFT JOIN companies c ON c.uid = s.uid ORDER BY s.added_on, c.name"):
            print(f"{format_uid(uid)}  {name}, {town}  ->  {done or 'not enriched yet'}"
                  f"{'  (' + note + ')' if note else ''}")
    elif args.cmd == "run":
        run(args.refresh)


if __name__ == "__main__":
    main()
