"""People behind Swiss companies (board members, managers, signatories, auditors), from the
commercial-register publications in the Swiss Official Gazette of Commerce (SHAB/FOSC/FUSC).

Data source: the public SHAB API, no credentials (verified live 2026-12-09):
- GET https://www.shab.ch/api/v1/publications?publicationStates=PUBLISHED&subRubrics=HR01,HR02
  &publicationDate.start=YYYY-MM-DD&publicationDate.end=YYYY-MM-DD&keyword=...
  &pageRequest.page=N&pageRequest.size=<=3000  -> JSON list of publication metadata (no text).
  keyword=CHE-123.456.789 finds a company's publications (and others that mention that UID,
  e.g. as an auditor, which is why results are filtered on the publication's own UID).
- GET .../publications/{id}/xml -> one publication with its full text. ~7 per second per
  connection. (/publications/xml returns a bulk XML of the same list, but metadata only.)
- History starts in December 2018: 419k HR01 (new entries), 1.7M HR02 (changes), 257k HR03
  (deletions) as of 2026-12-09; about 1.7k HR01 + 7k HR02 a week.

People are only in the publication's free text. people_parser.py reads the headed lists that
most cantons use; publications from cantons that write prose (GE, VD, NE, FR, part of VS/JU)
are marked people_method='pending_llm' and can be read by Claude with `llm` (needs
ANTHROPIC_API_KEY, Message Batches API). Each publication yields people_events (added / removed);
the view company_people_current keeps, per company and person, only those whose latest
event is "added", i.e. the people currently registered — as far as the fetched publications go.
A company whose last people change predates December 2018 has no people here.

Usage:
    python company_people.py update                    # new publications since the last run
    python company_people.py update --since 2026-11-01
    python company_people.py company CHE-106.055.075   # one company's full history, then show
    python company_people.py search schaltanlag --canton AG,ZH   # every company a search finds
    python company_people.py show CHE-106.055.075
    python company_people.py person "Müller, Hans"     # which companies a person is in
    python company_people.py llm                       # read prose publications with Claude
"""
import argparse
import concurrent.futures as cf
import html
import re
import sqlite3
import sys
import threading
import time
from datetime import date, timedelta

import requests

from company_register import DB_PATH, connect as connect_register, format_uid, normalize
from people_parser import has_person_sections, parse_people

API = "https://www.shab.ch/api/v1/publications"
PAGE_SIZE = 500
WORKERS = 4  # parallel XML downloads; the API serves ~7/s per connection
PROSE_CANTONS = {"GE", "VD", "NE", "FR", "VS", "JU"}
_PEOPLE_WORDS_RE = re.compile(
    r"administrat|gérant|signature|membre|président|directeur|associé|titulaire|liquidat|"
    r"organe de révision|fondé de procuration|procuration|conseil", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS shab_publications (
    id TEXT PRIMARY KEY,
    uid TEXT,                    -- CHE123456789 of the company the publication is about
    company_name TEXT,
    sub_rubric TEXT NOT NULL,    -- HR01 new entry, HR02 change, HR03 deletion
    pub_date TEXT NOT NULL,
    language TEXT,
    canton TEXT,
    text TEXT,
    people_method TEXT,          -- rules | llm | pending_llm | none
    fetched_on TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shab_uid ON shab_publications(uid);
CREATE INDEX IF NOT EXISTS idx_shab_method ON shab_publications(people_method);

CREATE TABLE IF NOT EXISTS people_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pub_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    pub_date TEXT NOT NULL,
    action TEXT NOT NULL,        -- added (new or changed) | removed
    kind TEXT NOT NULL,          -- person | organisation (e.g. auditor, corporate partner)
    person_key TEXT NOT NULL,    -- normalized name, to follow one person across publications
    last_name TEXT, first_names TEXT, org_name TEXT, org_uid TEXT,
    origin TEXT,                 -- "von Basel" / "deutsche Staatsangehörige"
    residence TEXT,
    role TEXT, signature TEXT, shares TEXT, previous TEXT,
    raw TEXT,
    method TEXT NOT NULL         -- rules | llm
);
CREATE INDEX IF NOT EXISTS idx_people_uid ON people_events(uid);
CREATE INDEX IF NOT EXISTS idx_people_key ON people_events(person_key);
CREATE INDEX IF NOT EXISTS idx_people_pub ON people_events(pub_id);

CREATE TABLE IF NOT EXISTS shab_company_backfill (
    uid TEXT PRIMARY KEY,        -- companies whose whole publication history has been fetched
    done_on TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shab_sync (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    synced_until TEXT NOT NULL   -- last publication date fully fetched by `update`
);

DROP VIEW IF EXISTS company_people_current;
CREATE VIEW company_people_current AS
SELECT * FROM (
    SELECT e.*, ROW_NUMBER() OVER (
        PARTITION BY e.uid, e.person_key ORDER BY e.pub_date DESC, e.id DESC) AS rn
    FROM people_events e
) WHERE rn = 1 AND action = 'added';
"""

_local = threading.local()


def connect() -> sqlite3.Connection:
    conn = connect_register()
    conn.executescript(SCHEMA)
    return conn


def _session() -> requests.Session:
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
    return _local.s


def _get(url, params=None, retries=4):
    for attempt in range(1, retries + 1):
        try:
            r = _session().get(url, params=params, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if attempt == retries:
                raise
            time.sleep(3 * attempt)
            print(f"  [retry {attempt}] {e}", file=sys.stderr)


def list_publications(sub_rubrics="HR01,HR02", since=None, until=None, keyword=None):
    """Yield publication metadata dicts matching the filters (all pages)."""
    page = 0
    while True:
        params = {"publicationStates": "PUBLISHED", "subRubrics": sub_rubrics,
                  "pageRequest.page": page, "pageRequest.size": PAGE_SIZE}
        if since:
            params["publicationDate.start"] = since
        if until:
            params["publicationDate.end"] = until
        if keyword:
            params["keyword"] = keyword
        data = _get(API, params).json()
        content = data.get("content") or []
        for item in content:
            yield item["meta"]
        if len(content) < PAGE_SIZE or (page + 1) * PAGE_SIZE >= (data.get("total") or 0):
            return
        page += 1


def fetch_publication(meta: dict) -> dict:
    """Download one publication's XML and pull out what we store."""
    xml = _get(f"{API}/{meta['id']}/xml").text
    text = re.search(r"<publicationText>(.*?)</publicationText>", xml, re.S)
    text = html.unescape(text.group(1)).strip() if text else ""
    uid = re.search(r"<uid>\s*(CHE-\d{3}\.\d{3}\.\d{3})\s*</uid>", xml) or \
        re.search(r"CHE-\d{3}\.\d{3}\.\d{3}", text)
    uid = (uid.group(1) if uid.re.groups else uid.group(0)) if uid else None
    name = re.search(r"<company>\s*<name>(.*?)</name>", xml, re.S)
    return dict(
        id=meta["id"], uid=uid.replace("-", "").replace(".", "") if uid else None,
        company_name=html.unescape(name.group(1)).strip() if name else None,
        sub_rubric=meta["subRubric"], pub_date=meta["publicationDate"][:10],
        language=meta.get("language"), canton=(meta.get("cantons") or [None])[0], text=text,
    )


def _person_key(rec: dict) -> str:
    if rec["kind"] == "organisation":
        return "org:" + (rec.get("org_uid") or normalize(rec.get("org_name") or ""))
    # last name + FIRST given name only: the register sometimes adds middle names later
    # ("Leutwyler, André" in 2020, "Leutwyler, André Guido" in 2024 — same person)
    first = (rec.get("first_names") or "").replace(",", " ").split()
    return normalize(f"{rec.get('last_name') or ''} {first[0] if first else ''}").strip()


def _store_people(conn, pub: dict, people: list, method: str) -> None:
    conn.execute("DELETE FROM people_events WHERE pub_id = ?", (pub["id"],))
    for p in people:
        conn.execute(
            """INSERT INTO people_events (pub_id, uid, pub_date, action, kind, person_key,
               last_name, first_names, org_name, org_uid, origin, residence, role, signature,
               shares, previous, raw, method)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (pub["id"], pub["uid"], pub["pub_date"], p["action"], p["kind"], _person_key(p),
             p.get("last_name"), p.get("first_names"), p.get("org_name"),
             (p.get("org_uid") or "").replace("-", "").replace(".", "") or None,
             p.get("origin"), p.get("residence"), p.get("role"), p.get("signature"),
             p.get("shares"), p.get("previous"), p.get("raw"), method),
        )


def store_publication(conn, pub: dict) -> int:
    """Insert/replace a publication and its rule-parsed people. Returns people found."""
    people = []
    if pub["sub_rubric"] == "HR03" or not pub["uid"]:
        method = "none"
    elif has_person_sections(pub["text"]):
        people = parse_people(pub["text"])
        method = "rules"
    elif pub["canton"] in PROSE_CANTONS and _PEOPLE_WORDS_RE.search(pub["text"]):
        method = "pending_llm"
    else:
        method = "none"
    conn.execute(
        """INSERT OR REPLACE INTO shab_publications (id, uid, company_name, sub_rubric, pub_date,
           language, canton, text, people_method, fetched_on)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (pub["id"], pub["uid"], pub["company_name"], pub["sub_rubric"], pub["pub_date"],
         pub["language"], pub["canton"], pub["text"], method, date.today().isoformat()),
    )
    if pub["uid"]:
        _store_people(conn, pub, people, "rules")
    return len(people)


def _fetch_and_store(conn, metas: list, only_uid: str = None) -> tuple:
    known = {r[0] for r in conn.execute("SELECT id FROM shab_publications")} if metas else set()
    todo = [m for m in metas if m["id"] not in known]
    stored = people = 0
    t0 = time.time()
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        for i, pub in enumerate(ex.map(fetch_publication, todo), 1):
            if only_uid and pub["uid"] != only_uid:
                continue  # publication of another company that merely mentions this UID
            people += store_publication(conn, pub)
            stored += 1
            if i % 500 == 0:
                conn.commit()
                print(f"  {i}/{len(todo)} publications ({i / (time.time() - t0):.0f}/s)")
    conn.commit()
    return stored, people


def update(since=None, until=None) -> None:
    conn = connect()
    if not since:
        row = conn.execute("SELECT synced_until FROM shab_sync WHERE id = 1").fetchone()
        since = row[0] if row else (date.today() - timedelta(days=7)).isoformat()
    until = until or date.today().isoformat()
    metas = list(list_publications("HR01,HR02,HR03", since=since, until=until))
    print(f"{len(metas)} publications {since} .. {until}")
    stored, people = _fetch_and_store(conn, metas)
    conn.execute("INSERT OR REPLACE INTO shab_sync (id, synced_until) VALUES (1, ?)", (until,))
    conn.commit()
    _report(conn, stored, people)


def backfill_company(conn, uid: str, quiet=False) -> tuple:
    """Fetch every publication of one company (since Dec 2018)."""
    metas = list(list_publications("HR01,HR02,HR03", keyword=format_uid(uid)))
    stored, people = _fetch_and_store(conn, metas, only_uid=uid)
    conn.execute("INSERT OR REPLACE INTO shab_company_backfill (uid, done_on) VALUES (?, ?)",
                 (uid, date.today().isoformat()))
    conn.commit()
    if not quiet:
        print(f"{format_uid(uid)}: {len(metas)} publications found, {stored} new, "
              f"{people} people entries")
    return stored, people


def _report(conn, stored, people):
    pending = conn.execute(
        "SELECT count(*) FROM shab_publications WHERE people_method = 'pending_llm'").fetchone()[0]
    print(f"stored {stored} publications, {people} people entries by rules; "
          f"{pending} prose publications waiting for `llm`")


def _uid_arg(s: str) -> str:
    uid = re.sub(r"[^0-9]", "", s)
    if len(uid) != 9:
        sys.exit(f"not a UID: {s} (expected CHE-123.456.789)")
    return "CHE" + uid


def show(conn, uid: str) -> None:
    c = conn.execute("SELECT name, locality, canton FROM companies WHERE uid = ?", (uid,)).fetchone()
    print(f"\n{c[0] if c else uid}  [{format_uid(uid)}]" + (f"  {c[1]} ({c[2]})" if c else ""))
    rows = conn.execute(
        """SELECT kind, last_name, first_names, org_name, origin, residence, role, signature,
                  pub_date FROM company_people_current WHERE uid = ?
           ORDER BY kind DESC, role IS NULL, last_name""", (uid,)).fetchall()
    n_pubs = conn.execute("SELECT count(*) FROM shab_publications WHERE uid = ?", (uid,)).fetchone()[0]
    if not rows:
        print(f"  no people known ({n_pubs} publications stored"
              + ("; run `company` to fetch its history)" if not n_pubs else ")"))
        return
    for kind, last, first, org, origin, residence, role, sig, d in rows:
        who = org if kind == "organisation" else ", ".join(x for x in (last, first) if x)
        details = "; ".join(x for x in (role, sig) if x)
        place = f", {residence}" if residence else ""
        print(f"  - {who}{place}: {details or '-'}  (since publ. {d})")
    pending = conn.execute(
        "SELECT count(*) FROM shab_publications WHERE uid = ? AND people_method = 'pending_llm'",
        (uid,)).fetchone()[0]
    if pending:
        print(f"  ({pending} prose publication(s) not read yet: run `llm`)")


def find_person(conn, name: str) -> None:
    key = normalize(name.replace(",", " "))
    words = key.split()
    where = " AND ".join("instr(person_key, ?) > 0" for _ in words)
    rows = conn.execute(
        f"""SELECT p.last_name, p.first_names, p.residence, p.role, p.signature, p.uid,
                   c.name, c.canton, p.pub_date
            FROM company_people_current p LEFT JOIN companies c ON c.uid = p.uid
            WHERE kind = 'person' AND {where} ORDER BY p.last_name, c.name LIMIT 200""",
        words).fetchall()
    print(f"{len(rows)} current role(s)")
    for last, first, res, role, sig, uid, cname, canton, d in rows:
        print(f"  {last}, {first or ''} ({res or '?'}): {role or sig or '-'} at "
              f"{cname or format_uid(uid)} [{format_uid(uid)}] {canton or ''}  (publ. {d})")


# ---------------------------------------------------------------- LLM for prose publications

LLM_MODEL = "claude-haiku-5-5"  # cheap, plenty for structured extraction
LLM_SYSTEM = """You extract people and organisations from one Swiss commercial-register \
publication (SHAB/FOSC). Return every natural person or legal entity whose registration \
changes in it: board members, managers, partners, holders, liquidators, people with signing \
authority, auditors. action = "removed" if they leave or their signing authority is struck \
off, otherwise "added" (new or changed). Copy names, origin/nationality, place of residence, \
function and signing authority exactly as written, in the original language. Use null for \
anything not stated. Do not include the company the publication is about."""
LLM_SCHEMA = {
    "type": "object",
    "properties": {"people": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["added", "removed"]},
            "kind": {"type": "string", "enum": ["person", "organisation"]},
            "last_name": {"type": ["string", "null"]},
            "first_names": {"type": ["string", "null"]},
            "org_name": {"type": ["string", "null"]},
            "org_uid": {"type": ["string", "null"]},
            "origin": {"type": ["string", "null"]},
            "residence": {"type": ["string", "null"]},
            "role": {"type": ["string", "null"]},
            "signature": {"type": ["string", "null"]},
        },
        "required": ["action", "kind", "last_name", "first_names", "org_name", "org_uid",
                     "origin", "residence", "role", "signature"],
        "additionalProperties": False,
    }}},
    "required": ["people"],
    "additionalProperties": False,
}


def run_llm(limit: int = 5000, model: str = LLM_MODEL, poll: int = 15) -> None:
    """Read pending prose publications with Claude (Message Batches API, 50% cheaper)."""
    import json
    from llm_classify import _client  # loads .env, checks ANTHROPIC_API_KEY
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    conn = connect()
    pubs = conn.execute(
        """SELECT id, uid, pub_date, text FROM shab_publications
           WHERE people_method = 'pending_llm' ORDER BY pub_date DESC LIMIT ?""",
        (limit,)).fetchall()
    if not pubs:
        print("nothing to do")
        return
    client = _client()
    batch = client.messages.batches.create(requests=[
        Request(custom_id=pid, params=MessageCreateParamsNonStreaming(
            model=model, max_tokens=4096, system=LLM_SYSTEM,
            messages=[{"role": "user", "content": text}],
            output_config={"format": {"type": "json_schema", "schema": LLM_SCHEMA}},
        )) for pid, _, _, text in pubs
    ])
    print(f"batch {batch.id}: {len(pubs)} publications")
    while (batch := client.messages.batches.retrieve(batch.id)).processing_status != "ended":
        print(f"  {batch.processing_status}: {batch.request_counts.succeeded} done")
        time.sleep(poll)
    by_id = {pid: dict(id=pid, uid=uid, pub_date=d) for pid, uid, d, _ in pubs}
    ok = failed = 0
    for res in client.messages.batches.results(batch.id):
        pub = by_id[res.custom_id]
        try:
            assert res.result.type == "succeeded", res.result.type
            text = next(b.text for b in res.result.message.content if b.type == "text")
            people = json.loads(text)["people"]
            for p in people:
                p.setdefault("shares", None)
                p.setdefault("previous", None)
                p["raw"] = None
            _store_people(conn, pub, people, "llm")
            conn.execute("UPDATE shab_publications SET people_method = 'llm' WHERE id = ?",
                         (pub["id"],))
            ok += 1
        except Exception as e:  # leave it pending; it is retried on the next run
            print(f"  {res.custom_id}: {e}", file=sys.stderr)
            failed += 1
    conn.commit()
    print(f"read {ok} publications, {failed} failed (still pending)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("update", help="fetch new publications (default: since last run)")
    up.add_argument("--since", help="YYYY-MM-DD")
    up.add_argument("--until", help="YYYY-MM-DD")
    co = sub.add_parser("company", help="fetch one company's history and show its people")
    co.add_argument("uid")
    se = sub.add_parser("search", help="fetch history for every company a search finds")
    se.add_argument("terms", nargs="+")
    se.add_argument("--canton")
    se.add_argument("--max", type=int, default=300, help="at most this many companies")
    se.add_argument("--refresh", action="store_true", help="refetch companies done before")
    sh = sub.add_parser("show", help="current people of a company")
    sh.add_argument("uid")
    pe = sub.add_parser("person", help="companies a person currently has a role in")
    pe.add_argument("name")
    ll = sub.add_parser("llm", help="read prose publications with Claude")
    ll.add_argument("--limit", type=int, default=5000)
    args = ap.parse_args()

    if args.cmd == "update":
        update(args.since, args.until)
    elif args.cmd == "llm":
        run_llm(args.limit)
    else:
        conn = connect()
        if args.cmd == "company":
            uid = _uid_arg(args.uid)
            backfill_company(conn, uid)
            show(conn, uid)
        elif args.cmd == "show":
            show(conn, _uid_arg(args.uid))
        elif args.cmd == "person":
            find_person(conn, args.name)
        elif args.cmd == "search":
            from search_companies import search
            cantons = [c.strip().upper() for c in args.canton.split(",")] if args.canton else None
            found = search(args.terms, cantons=cantons)
            done = set() if args.refresh else {
                r[0] for r in conn.execute("SELECT uid FROM shab_company_backfill")}
            todo = [r for r in found if r["uid"] not in done][: args.max]
            print(f"{len(found)} companies match, fetching history for {len(todo)} "
                  f"({len(found) - len(todo)} done before or over --max)")
            t0 = time.time()
            for i, r in enumerate(todo, 1):
                stored, people = backfill_company(conn, r["uid"], quiet=True)
                if i % 10 == 0 or i == len(todo):
                    print(f"  {i}/{len(todo)} companies ({time.time() - t0:.0f}s)")
            _report(conn, 0, 0)
            for r in found[:10]:
                show(conn, r["uid"])
            if len(found) > 10:
                print(f"\n… {len(found) - 10} more: `show <UID>` or query company_people_current")


if __name__ == "__main__":
    main()
