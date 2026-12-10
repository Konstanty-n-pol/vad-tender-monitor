"""Deep research on one picked company: many sources in, one written report out.

The shortlist (company_enrich.py) gives a quick card for every picked company. This goes
further, but only for the companies you choose, because it costs more:

  - web:      4 targeted Tavily searches (news, projects / tenders, owners / finances,
              jobs), with the page text of each hit           (about 4 Tavily credits)
  - website:  homepage plus up to 6 sub-pages (about us, products, references, news) (free)
  - registry: local Swiss register row and the full SHAB history: new entry, changes of
              board, capital, address, name, mergers          (free, already in the database)
  - report:   one Claude Sonnet call writes a structured report; every claim points to a
              numbered source [S1], [S2] ... listed at the end  (about 0.05-0.15 USD)

The report is saved in the database (table company_research) and as a Markdown file in
data/research/ (local only, not on GitHub). Open it on /shortlist (button "Deep research"),
or in any text editor. A company is researched again only when you ask (--refresh).

Commands:
    python company_research.py run CHE-294.833.942 [more UIDs] [--refresh]
    python company_research.py list
    python company_research.py show CHE-294.833.942
"""
import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

import company_contacts as cc
import company_enrich as ce
import company_people as cp
from company_register import DB_PATH, format_uid

MODEL = "claude-sonnet-5-5"
LANGUAGE = "English"          # language of the report; change with --lang Polish
MAX_TOKENS = 6000
RESULTS_PER_SEARCH = 5
CHARS_PER_WEB_SOURCE = 3500   # page text per web hit sent to Claude
CHARS_PER_SITE_PAGE = 3000    # per page of the company's own website
MAX_SITE_PAGES = 6            # sub-pages besides the homepage
MAX_SHAB = 30                 # newest SHAB publications sent to Claude
RESEARCH_DIR = DB_PATH.parent / "research"

# social networks give little text and often block; registry mirrors (moneyhouse, northdata)
# are kept on purpose: they can show related companies and size estimates
SKIP_HOSTS = re.compile(r"linkedin|facebook|instagram|twitter|x\.com|youtube|tiktok|xing", re.I)
SITE_LINK_RE = re.compile(
    r"about|ueber-uns|uber-uns|unternehmen|firma|company|a-propos|entreprise|chi-siamo|azienda|"
    r"produkt|product|produit|prodott|leistung|service|dienst|solution|loesung|"
    r"referen|projekt|project|projet|kunden|clients|news|aktuell|actualit|medien|"
    r"geschichte|history|histoire|team|standort|karriere|jobs|career", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS company_research (
    uid TEXT PRIMARY KEY,
    report_md TEXT NOT NULL,      -- full report, Markdown, with the source list at the end
    sources TEXT,                 -- JSON list of {n, kind, title, url}
    model TEXT,
    note TEXT,                    -- sources used, tokens, errors
    made_on TEXT NOT NULL,
    file_path TEXT
);
"""

SEARCHES = [   # (label, query template); {n} = quoted company name, {t} = town
    ("news", '{n} {t}'),
    ("projects", '{n} Projekt OR Auftrag OR Ausschreibung OR projet OR contract OR investment'),
    ("owners / finances", '{n} Inhaber OR Übernahme OR Umsatz OR Mitarbeiter OR acquisition '
                          'OR revenue OR employees'),
    ("jobs", '{n} Stellenangebot OR Jobs OR emploi OR careers'),
]

SYSTEM = f"""You are a business analyst preparing a due-diligence style company report for a
B2B sales and procurement team (Swiss market). Use ONLY the material given. Sources may be in
German, French, Italian or English. Every factual sentence must cite its source(s) like [S3]
or [S2][S7]. Sources about a different company with a similar name must be ignored; say so in
"Open questions" if you are unsure whether a source is about this company. Do not invent
numbers; when something is unknown, write "not found". Be concise and concrete.

Write the report in {{lang}}, in Markdown, with exactly these sections:

## Summary
3-4 sentences: who they are, what they do, how relevant they look as a supplier/partner.
## What they do
Products and services, technologies, certifications. Bullet list.
## Customers, references and markets
Industries, named customers or projects, export markets.
## Ownership, management and size
Legal form, owners or group, board and management, employees, sites, revenue if stated.
## Registry history
Founding and key changes from the SHAB publications (dates!): name, capital, address,
board, mergers, liquidation. Short dated bullet list, newest first.
## Recent developments
News, investments, projects, hiring from the last ~2 years, with dates.
## Sales signals
What could make them a good lead or supplier now (growth, new plant, tenders, hiring).
## Risks and red flags
Liquidation, frequent board changes, lawsuits, layoffs, negative press, thin web presence.
## Open questions
What could not be confirmed and is worth asking or checking.

Do not add a source list; it is appended automatically."""


def connect():
    conn = ce.connect()
    conn.executescript(SCHEMA)
    return conn


# ------------------------------------------------------------------ collecting sources

def tavily_search(query: str) -> list:
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return []
    try:
        r = requests.post(cc.TAVILY_URL, timeout=60,
                          headers={"Authorization": f"Bearer {key}"},
                          json={"query": query, "max_results": RESULTS_PER_SEARCH,
                                "include_raw_content": True})
        r.raise_for_status()
        return r.json().get("results") or []
    except (requests.RequestException, ValueError) as e:
        print(f"  [tavily] {query[:60]}: {e}", file=sys.stderr)
        return []


def web_sources(company: dict) -> list:
    name = f'"{company["name"]}"'
    queries = [(label, q.format(n=name, t=company.get("locality") or ""))
               for label, q in SEARCHES]
    with ThreadPoolExecutor(len(queries)) as pool:
        results = list(pool.map(lambda lq: (lq[0], tavily_search(lq[1])), queries))
    out, seen = [], set()
    for label, hits in results:
        for h in hits:
            url = h.get("url") or ""
            if not url or url in seen or SKIP_HOSTS.search(urlparse(url).netloc):
                continue
            seen.add(url)
            text = " ".join((h.get("raw_content") or h.get("content") or "").split())
            out.append(dict(kind=f"web: {label}", title=h.get("title") or url, url=url,
                            date=h.get("published_date") or "",
                            text=text[:CHARS_PER_WEB_SOURCE]))
    return out


def site_sources(website: str) -> list:
    """Homepage and the most useful sub-pages of the company's own website (free)."""
    if not website:
        return []
    s = requests.Session()
    base, page = cc._fetch(s, website)
    if not page:
        return []
    out = [dict(kind="company website", title="Homepage", url=base,
                text=cc._visible_text(page)[:CHARS_PER_SITE_PAGE])]
    host = urlparse(base).netloc.removeprefix("www.")
    links = []
    for href in re.findall(r"""href\s*=\s*["']([^"'#?]+)""", page, re.I):
        url = urljoin(base, href)
        if (urlparse(url).netloc.removeprefix("www.") == host and SITE_LINK_RE.search(url)
                and not re.search(r"\.(pdf|jpe?g|png|zip|docx?)$", url, re.I)
                and url.rstrip("/") != base.rstrip("/") and url not in links):
            links.append(url)
    for url in links[:MAX_SITE_PAGES]:
        final, sub = cc._fetch(s, url)
        if sub:
            out.append(dict(kind="company website", title=urlparse(final).path or final,
                            url=final, text=cc._visible_text(sub)[:CHARS_PER_SITE_PAGE]))
    return out


def registry_sources(conn, uid: str) -> list:
    """Register row, current people and SHAB history from the local database (free)."""
    conn.row_factory = None
    row = conn.execute(
        "SELECT name, other_names, legal_form, purpose, street, postal_code, locality, canton, "
        "in_liquidation, url, first_seen, removed_on FROM companies WHERE uid=?",
        (uid,)).fetchone()
    out = []
    if row:
        (name, other, form, purpose, street, plz, town, canton, liq, url, first,
         removed) = row
        out.append(dict(kind="registry", title="Swiss commercial register (Zefix / LINDAS)",
                        url=url, text=(
                            f"Name: {name}\nOther names: {other or '-'}\nLegal form: {form}\n"
                            f"Address: {street or ''}, {plz or ''} {town or ''} ({canton})\n"
                            f"In liquidation: {'yes' if liq else 'no'}\n"
                            f"Removed from register: {removed or 'no'}\nPurpose: {purpose}")))
    people = conn.execute(
        "SELECT coalesce(last_name, org_name), first_names, role, signature, residence, pub_date "
        "FROM company_people_current WHERE uid=? ORDER BY pub_date", (uid,)).fetchall()
    if people:
        out.append(dict(kind="registry", title="Current board / management (from SHAB)",
                        url=f"https://www.zefix.ch/en/search/entity/list?name={format_uid(uid)}",
                        text="\n".join(
                            f"- {n} {f or ''}, {r or 'role?'}, {s or ''}, {res or ''} "
                            f"(since {d})" for n, f, r, s, res, d in people)))
    for pid, rub, d, text in conn.execute(
            "SELECT id, sub_rubric, pub_date, text FROM shab_publications WHERE uid=? "
            "ORDER BY pub_date DESC LIMIT ?", (uid, MAX_SHAB)):
        kind = {"HR01": "new entry", "HR02": "change", "HR03": "deletion"}.get(rub, rub)
        out.append(dict(kind="registry: SHAB", title=f"SHAB {d} ({kind})", date=d,
                        url=f"https://www.shab.ch/#!/search/publications/detail/{pid}",
                        text=" ".join((text or "").split())[:1500]))
    return out


# ------------------------------------------------------------------ the report

def write_report(company: dict, sources: list, lang: str = LANGUAGE) -> tuple:
    """One Claude Sonnet call. Returns (markdown, usage dict)."""
    import anthropic
    material = [f"Company to research: {company['name']}, {company.get('locality') or ''} "
                f"({company.get('canton') or ''}), UID {format_uid(company['uid'])}\n"
                f"Today: {date.today().isoformat()}\n\nSOURCES:"]
    for n, s in enumerate(sources, 1):
        material.append(f"\n[S{n}] {s['kind']} | {s['title']} | {s['url']}"
                        f"{' | ' + s['date'] if s.get('date') else ''}\n{s['text']}")
    resp = anthropic.Anthropic().messages.create(
        model=MODEL, max_tokens=MAX_TOKENS,
        system=SYSTEM.replace("{lang}", lang),
        messages=[{"role": "user", "content": "\n".join(material)}])
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    return text, {"input": resp.usage.input_tokens, "output": resp.usage.output_tokens}


def assemble(company: dict, body: str, sources: list) -> str:
    head = (f"# {company['name']}\n\n{format_uid(company['uid'])} · "
            f"{company.get('locality') or ''} ({company.get('canton') or ''}) · "
            f"research of {date.today().isoformat()}\n\n")
    src = "\n## Sources\n\n" + "\n".join(
        f"- [S{n}] {s['kind']}: [{s['title'].replace(']', ')').replace('[', '(')}]({s['url']})"
        f"{' (' + s['date'][:10] + ')' if s.get('date') else ''}"
        for n, s in enumerate(sources, 1))
    return head + body + "\n" + src + "\n"


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")[:50] or "company"


def research(uid: str, refresh: bool = False, lang: str = LANGUAGE, progress=print) -> str:
    """Research one company and save the report. Returns a one-line note."""
    conn = connect()
    try:
        if not refresh and conn.execute("SELECT 1 FROM company_research WHERE uid=?",
                                        (uid,)).fetchone():
            return "already researched (use refresh to redo)"
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return "ANTHROPIC_API_KEY not set in .env"
        company = cc._load(conn, uid)
        progress(f"{company['name']}: registry and SHAB history")
        try:
            if not conn.execute("SELECT 1 FROM shab_company_backfill WHERE uid=?",
                                (uid,)).fetchone():
                cp.backfill_company(conn, uid, quiet=True)
                conn.commit()
        except Exception as e:
            progress(f"  SHAB not updated: {e}")
        reg = registry_sources(conn, uid)
        known = conn.execute("SELECT website FROM company_contacts WHERE uid=?",
                             (uid,)).fetchone()
        website = known[0] if known else None
        if not known:
            found = cc.find_contacts(company)
            cc._save(conn, uid, found)
            conn.commit()
            website = found.get("website")
        progress(f"{company['name']}: website and web search")
        with ThreadPoolExecutor(2) as pool:
            site_job = pool.submit(site_sources, website)
            web_job = pool.submit(web_sources, company)
            site, web = site_job.result(), web_job.result()
        sources = reg + site + web
        progress(f"{company['name']}: Claude is writing the report ({len(sources)} sources)")
        body, usage = write_report(company, sources, lang)
        report = assemble(company, body, sources)
        RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
        path = RESEARCH_DIR / f"{uid}_{_slug(company['name'])}.md"
        path.write_text(report, encoding="utf-8")
        note = (f"{len(reg)} registry, {len(site)} website, {len(web)} web sources; "
                f"{usage['input']} in / {usage['output']} out tokens")
        conn.execute(
            "INSERT OR REPLACE INTO company_research VALUES (?,?,?,?,?,?,?)",
            (uid, report, json.dumps([{k: s.get(k) for k in ("kind", "title", "url", "date")}
                                      for s in sources], ensure_ascii=False),
             MODEL, note, datetime.now().isoformat(timespec="minutes"), str(path)))
        conn.commit()
        progress(f"{company['name']}: done, {note}")
        return note
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="research these companies")
    r.add_argument("uids", nargs="+")
    r.add_argument("--refresh", action="store_true", help="redo existing reports (costs)")
    r.add_argument("--lang", default=LANGUAGE, help="report language, e.g. Polish, German")
    sub.add_parser("list", help="companies with a report")
    s = sub.add_parser("show", help="print a report")
    s.add_argument("uid")
    args = ap.parse_args()

    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).parent / ".env")
    except ImportError:
        pass
    if args.cmd == "run":
        for u in args.uids:
            uid = cc._uid_arg(u)
            print(f"{format_uid(uid)}: {research(uid, args.refresh, args.lang)}")
    else:
        conn = connect()
        if args.cmd == "list":
            for uid, name, made, path in conn.execute(
                    "SELECT r.uid, c.name, r.made_on, r.file_path FROM company_research r "
                    "LEFT JOIN companies c ON c.uid = r.uid ORDER BY r.made_on DESC"):
                print(f"{format_uid(uid)}  {name}  {made}  {path}")
        else:
            row = conn.execute("SELECT report_md FROM company_research WHERE uid=?",
                               (cc._uid_arg(args.uid),)).fetchone()
            print(row[0] if row else "no report yet")


if __name__ == "__main__":
    main()
