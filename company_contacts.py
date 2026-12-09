"""Company websites, e-mails and phone numbers from Swiss company websites (Impressum).

Step 1, free: candidate domains are guessed from the registered name and trade names
(e.g. "Beltech Schaltanlagen AG" -> beltech.ch, beltech-schaltanlagen.ch, ...).
Step 2, only if step 1 finds nothing and TAVILY_API_KEY is set (.env): a Tavily web search
for '"<name>" <locality>'; business directories (moneyhouse, LinkedIn, ...) are skipped and
the remaining result domains are checked the same way.
A site is only accepted when it proves it belongs to that company:
- "uid": the company's UID (CHE-123.456.789) is printed on the site, which Swiss law requires
  in the Impressum of most companies -> certain;
- "name+address": the company name AND its postal code or street appear -> very likely.
Sites that only mention the name are rejected (too many false matches). The homepage and up
to 3 linked pages (Impressum / Kontakt / Contact / Mentions légales / Note legali) are read;
e-mails (incl. mailto: and "name(at)firma.ch") and Swiss phone numbers (fax numbers skipped)
are stored in company_contacts, with the page they came from.

Usage:
    python company_contacts.py search schaltanlag --canton AG     # every company a search finds
    python company_contacts.py company CHE-100.839.121            # one company
    python company_contacts.py company CHE-100.839.121 --website https://www.beltech.ch
    python company_contacts.py export schaltanlag --canton AG --csv kontakty.csv
"""
import argparse
import concurrent.futures as cf
import csv
import html
import re
import sys
import time
from datetime import date
from urllib.parse import urljoin, urlparse

import requests
from dotenv import load_dotenv
import os

load_dotenv()
TAVILY_URL = "https://api.tavily.com/search"
# result domains that are directories/registers/social networks, never the company's own site
DIRECTORY_HOSTS = re.compile(
    r"moneyhouse|zefix|linkedin|facebook|instagram|twitter|x\.com|youtube|xing|local\.ch|"
    r"search\.ch|help\.ch|easymonitoring|northdata|companyhouse|business-monitor|monetas|"
    r"firmenwissen|kompass|europages|yelp|google|wikipedia|shab\.ch|uid\.admin|"
    r"dnb\.com|opencorporates|bisnode|tel\.search|swissfirms|cylex|gelbe|indeed|jobs|"
    r"glassdoor|kununu", re.I)

from company_register import connect as connect_register, format_uid, normalize

TIMEOUT = 10
WORKERS = 8
MAX_EXTRA_PAGES = 3
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; company-contact-check/1.0)",
           "Accept-Language": "de-CH,de;q=0.9,fr;q=0.8,it;q=0.7,en;q=0.6"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS company_contacts (
    uid TEXT PRIMARY KEY,
    website TEXT,              -- NULL = no verified website found
    confidence TEXT,           -- uid | name+address | manual
    emails TEXT,               -- ' | ' separated
    phones TEXT,               -- ' | ' separated, +41 format
    source_pages TEXT,         -- pages the contacts were read from
    checked_on TEXT NOT NULL,
    note TEXT
);
"""

LEGAL_WORDS = {
    "ag", "sa", "gmbh", "sarl", "sagl", "ltd", "llc", "inc", "kg", "co", "cie", "und", "et",
    "e", "the", "in", "en", "liquidation", "liquidazione", "zweigniederlassung", "succursale",
    "filiale", "branch", "aktiengesellschaft", "genossenschaft", "societe", "anonyme",
    "schweiz", "suisse", "svizzera", "switzerland", "swiss", "holding", "klg", "kollg",
}
SECONDARY_LINK_RE = re.compile(
    r"impressum|imprint|kontakt|contact|mentions|legal|note-legali|colophon|about|ueber-uns|"
    r"uber-uns|a-propos|chi-siamo", re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
OBFUSCATED_AT_RE = re.compile(r"\s*(?:\(at\)|\[at\]|\{at\}|\s\(?@\)?\s)\s*", re.I)
OBFUSCATED_DOT_RE = re.compile(r"\s*(?:\(dot\)|\[dot\]|\(punkt\)|\[punkt\])\s*", re.I)
PHONE_RE = re.compile(
    r"(?<![\d+])(?:\+|00)41[\s.\-/]?(?:\(0\)[\s.\-/]?)?\d{2}[\s.\-/]?\d{3}[\s.\-/]?\d{2}"
    r"[\s.\-/]?\d{2}(?!\d)|(?<![\d+])0\d{2}[\s.\-/]?\d{3}[\s.\-/]?\d{2}[\s.\-/]?\d{2}(?!\d)")
# e-mail domains must end in a real-looking TLD: drops script-encoded junk like vasb@tlfgrp.pu
GOOD_TLDS = {"ch", "com", "net", "org", "swiss", "de", "li", "at", "fr", "it", "eu", "info",
             "biz", "io", "co", "uk", "nl", "be", "lu", "us", "zuerich", "gmbh", "ag"}
BAD_EMAIL_RE = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|css|js)$|example\.|sentry|wixpress|"
                          r"@2x|domain\.|yourdomain|email\.com$", re.I)


def connect():
    conn = connect_register()
    conn.executescript(SCHEMA)
    return conn


# ------------------------------------------------------------------ candidate domains

def _name_tokens(name: str) -> list:
    name = re.sub(r"\(.*?\)", " ", name or "")
    words = re.findall(r"[a-z0-9]+", normalize(name).replace("&", " "))
    return [w for w in words if w not in LEGAL_WORDS and len(w) > 1]


def candidate_domains(names: list) -> list:
    out = []
    # Swiss domains usually spell umlauts as ae/oe/ue ("bürge" -> buerge.ch), sometimes drop
    # them ("burge.ch"): try both
    names = [v for n in names
             for v in dict.fromkeys([n.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
                                     .replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue"), n])]
    for name in names:
        t = _name_tokens(name)
        if not t:
            continue
        stems = ["".join(t), "-".join(t)]
        if len(t) > 1:
            stems += [t[0] + t[1], f"{t[0]}-{t[1]}"]
        if len(t[0]) >= 4 or len(t) == 1:
            stems.append(t[0])
        for tld in (".ch", ".com"):  # Swiss companies: .ch far more often
            for stem in stems:
                d = stem + tld
                if 4 < len(d) <= 63 and d not in out:
                    out.append(d)
    return out[:12]


# ------------------------------------------------------------------ fetching and extraction

def _fetch(session, url):
    try:
        r = session.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
        if r.ok and "html" in r.headers.get("content-type", "html"):
            r.encoding = r.apparent_encoding if r.encoding in (None, "ISO-8859-1") else r.encoding
            return r.url, r.text
    except requests.RequestException:
        pass
    return None, None


def _visible_text(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", page)
    return " ".join(html.unescape(re.sub(r"(?s)<[^>]+>", " ", page)).split())


def _links(base_url: str, page: str) -> list:
    host = urlparse(base_url).netloc.removeprefix("www.")
    found = []
    for href in re.findall(r"""href\s*=\s*["']([^"'#]+)""", page, re.I):
        url = urljoin(base_url, html.unescape(href))
        if urlparse(url).netloc.removeprefix("www.") == host and SECONDARY_LINK_RE.search(url):
            if url not in found and url.rstrip("/") != base_url.rstrip("/"):
                found.append(url)
    # Impressum first, then contact, then the rest
    found.sort(key=lambda u: (not re.search(r"impressum|imprint|mentions|legal|legali", u, re.I),
                              not re.search(r"kontakt|contact", u, re.I)))
    return found[:MAX_EXTRA_PAGES]


def extract_emails(page: str) -> list:
    text = html.unescape(page)
    text = OBFUSCATED_AT_RE.sub("@", text)
    text = OBFUSCATED_DOT_RE.sub(".", text)
    out = []
    for e in EMAIL_RE.findall(text):
        e = e.strip(".").lower()
        if not BAD_EMAIL_RE.search(e) and e.rsplit(".", 1)[-1] in GOOD_TLDS and e not in out:
            out.append(e)
    return out


def extract_phones(text: str) -> list:
    out = []
    for m in PHONE_RE.finditer(text):
        before = text[max(0, m.start() - 12):m.start()].lower()
        if "fax" in before or "telefax" in before:
            continue
        digits = re.sub(r"\D", "", m.group(0).replace("(0)", ""))
        if digits.startswith("0041"):
            digits = digits[4:]
        elif digits.startswith("41") and len(digits) == 11:
            digits = digits[2:]
        elif digits.startswith("0"):
            digits = digits[1:]
        if len(digits) != 9:
            continue
        nice = f"+41 {digits[0:2]} {digits[2:5]} {digits[5:7]} {digits[7:9]}"
        if nice not in out:
            out.append(nice)
    return out


def _verify(text: str, company: dict) -> str:
    """'uid', 'name+address' or None."""
    digits = company["uid"][3:]
    flat = re.sub(r"[\s.\-]", "", text.upper())
    if f"CHE{digits}" in flat:
        return "uid"
    norm = normalize(text)
    core = " ".join(_name_tokens(company["name"]))
    if core and len(core) >= 4 and core in " ".join(re.findall(r"[a-z0-9]+", norm)):
        # the address must really be the company's: postal code next to the locality
        # ("5630 Muri"), or street name + postal code. A bare postal code is not enough
        # (it matched a Basel optician's site for "H. Messner" in Aargau).
        pc = company["postal_code"] or ""
        town = (re.findall(r"[a-z]{3,}", normalize(company["locality"] or "")) or [""])[0]
        street = normalize(company["street"] or "").split("\n")[-1].strip()
        street_word = (re.findall(r"[a-z]{5,}", street) or [""])[0]
        if pc and town and re.search(rf"\b{pc}\s+{town}", norm):
            return "name+address"
        if pc and street_word and street_word in norm and re.search(rf"\b{pc}\b", norm):
            return "name+address"
    return None


def check_site(session, start_url: str, company: dict, require_proof: bool = True) -> dict:
    url, page = _fetch(session, start_url)
    if not page:
        return None
    pages = [(url, page)]
    for link in _links(url, page):
        lurl, lpage = _fetch(session, link)
        if lpage:
            pages.append((lurl, lpage))
    texts = [(u, _visible_text(p), p) for u, p in pages]
    proof = None
    for _, text, _ in texts:
        proof = _verify(text, company)
        if proof == "uid":
            break
    if require_proof and not proof:
        return None
    emails, phones, sources = [], [], []
    site_host = urlparse(url).netloc.removeprefix("www.")
    for u, text, raw in texts:
        e, p = extract_emails(raw), extract_phones(text)
        if e or p:
            sources.append(u)
        emails += [x for x in e if x not in emails]
        phones += [x for x in p if x not in phones]
    # if the company has addresses on its own domain, drop the rest (web agency, impressum
    # generator, ... e.g. hello@legally-ok.com)
    own = [e for e in emails if e.endswith("@" + site_host) or e.endswith("." + site_host)]
    emails = own or emails
    root = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
    return dict(website=root, confidence=proof or "manual", emails=emails[:6],
                phones=phones[:4], source_pages=sources)


def find_contacts(company: dict, website: str = None) -> dict:
    session = requests.Session()
    if website:
        found = check_site(session, website, company, require_proof=False)
        return found or dict(website=None, note=f"could not open {website}")
    names = [company["name"]] + [n for n in (company["other_names"] or "").split(" | ") if n]
    for domain in candidate_domains(names):
        for prefix in ("https://www.", "https://"):
            found = check_site(session, prefix + domain, company)
            if found:
                return found
    tried = set(candidate_domains(names))
    for root in tavily_candidates(company):
        host = urlparse(root).netloc.removeprefix("www.")
        if host in tried:
            continue
        tried.add(host)
        found = check_site(session, root, company)
        if found:
            found["found_by"] = "tavily"
            return found
    note = "no verified website among guessed domains"
    if not os.environ.get("TAVILY_API_KEY"):
        note += " (Tavily not used: TAVILY_API_KEY not set)"
    else:
        note += " or Tavily results"
    return dict(website=None, note=note)


def tavily_candidates(company: dict, max_sites: int = 4) -> list:
    """Root URLs of the top web-search results that are not directories."""
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return []
    query = f'"{company['name']}" {company['locality'] or ''}'.strip()
    try:
        r = requests.post(TAVILY_URL, json={"query": query, "max_results": 8},
                          headers={"Authorization": f"Bearer {key}"}, timeout=30)
        r.raise_for_status()
        results = r.json().get("results") or []
    except (requests.RequestException, ValueError) as e:
        print(f"  [tavily] {company['name']}: {e}", file=sys.stderr)
        return []
    roots = []
    for res in results:
        u = urlparse(res.get("url") or "")
        if not u.netloc or DIRECTORY_HOSTS.search(u.netloc):
            continue
        root = f"{u.scheme}://{u.netloc}"
        hosts = {urlparse(r).netloc.removeprefix("www.") for r in roots}
        if u.netloc.removeprefix("www.") not in hosts:
            roots.append(root)
    return roots[:max_sites]


# ------------------------------------------------------------------ storage and commands

def _load(conn, uid):
    conn.row_factory = None
    row = conn.execute(
        "SELECT uid, name, other_names, street, postal_code, locality, canton FROM companies "
        "WHERE uid = ?", (uid,)).fetchone()
    if not row:
        sys.exit(f"{format_uid(uid)} not in the local register (run company_register.py update)")
    return dict(zip(["uid", "name", "other_names", "street", "postal_code", "locality",
                     "canton"], row))


def _save(conn, uid, res):
    j = lambda xs: " | ".join(xs) if xs else None
    conn.execute(
        """INSERT OR REPLACE INTO company_contacts (uid, website, confidence, emails, phones,
           source_pages, checked_on, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (uid, res.get("website"), res.get("confidence"), j(res.get("emails")),
         j(res.get("phones")), j(res.get("source_pages")), date.today().isoformat(),
         res.get("note")))


def _print(company, res):
    print(f"\n{company['name']}  [{format_uid(company['uid'])}]  {company['locality']} "
          f"({company['canton']})")
    if not res.get("website"):
        print(f"  - {res.get('note')}")
        return
    via = " via Tavily" if res.get("found_by") == "tavily" else ""
    print(f"  www:   {res['website']}  (proof: {res.get('confidence')}{via})")
    print(f"  email: {', '.join(res.get('emails') or []) or '-'}")
    print(f"  tel:   {', '.join(res.get('phones') or []) or '-'}")


def _uid_arg(s):
    d = re.sub(r"\D", "", s)
    if len(d) != 9:
        sys.exit(f"not a UID: {s}")
    return "CHE" + d


def run_search(terms, cantons, max_n, refresh):
    from search_companies import search
    conn = connect()
    found = search(terms, cantons=cantons)
    done = set() if refresh else {r[0] for r in conn.execute("SELECT uid FROM company_contacts")}
    todo = [r for r in found if r["uid"] not in done][:max_n]
    print(f"{len(found)} companies match, checking {len(todo)} "
          f"({len(found) - len(todo)} checked before or over --max)")
    companies = [_load(conn, r["uid"]) for r in todo]
    t0, hits = time.time(), 0
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        for i, (c, res) in enumerate(zip(companies, ex.map(find_contacts, companies)), 1):
            _save(conn, c["uid"], res)
            hits += bool(res.get("website"))
            if i % 10 == 0 or i == len(companies):
                conn.commit()
                print(f"  {i}/{len(companies)} checked, {hits} websites found "
                      f"({time.time() - t0:.0f}s)")
    conn.commit()


def export(terms, cantons, path):
    from search_companies import search
    conn = connect()
    rows = search(terms, cantons=cantons)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["name", "uid", "locality", "canton", "website", "emails", "phones",
                    "people", "purpose"])
        n = 0
        for r in rows:
            c = conn.execute("SELECT website, emails, phones FROM company_contacts WHERE uid = ?",
                             (r["uid"],)).fetchone() or (None, None, None)
            people = []
            try:
                people = [f"{a}, {b or ''} ({rl or s or ''})".replace(" ()", "") for a, b, rl, s in
                          conn.execute("""SELECT last_name, first_names, role, signature
                                          FROM company_people_current
                                          WHERE uid = ? AND kind = 'person'""", (r["uid"],))]
            except Exception:
                pass  # company_people.py never run: no people tables yet
            w.writerow([r["name"], format_uid(r["uid"]), r["locality"], r["canton"], *c,
                        " | ".join(people) or None, r["purpose"]])
            n += 1
    print(f"wrote {n} companies to {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    se = sub.add_parser("search", help="find contacts for every company a search finds")
    se.add_argument("terms", nargs="+")
    se.add_argument("--canton")
    se.add_argument("--max", type=int, default=300)
    se.add_argument("--refresh", action="store_true", help="check companies done before again")
    co = sub.add_parser("company", help="one company")
    co.add_argument("uid")
    co.add_argument("--website", help="use this website instead of guessing")
    ex = sub.add_parser("export", help="CSV: companies + website, e-mail, phone, people")
    ex.add_argument("terms", nargs="+")
    ex.add_argument("--canton")
    ex.add_argument("--csv", required=True)
    args = ap.parse_args()
    cantons = ([c.strip().upper() for c in args.canton.split(",")]
               if getattr(args, "canton", None) else None)
    if args.cmd == "search":
        run_search(args.terms, cantons, args.max, args.refresh)
    elif args.cmd == "export":
        export(args.terms, cantons, args.csv)
    else:
        conn = connect()
        company = _load(conn, _uid_arg(args.uid))
        res = find_contacts(company, args.website)
        _save(conn, company["uid"], res)
        conn.commit()
        _print(company, res)


if __name__ == "__main__":
    main()
