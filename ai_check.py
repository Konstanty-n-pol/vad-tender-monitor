"""AI check: Claude Haiku reads the company descriptions and says yes / maybe / no.

You decide WHAT to check (a question, e.g. "integrates industrial robots") and WHICH
companies (the rows visible on /search). Haiku checks them in parallel, 25 companies per
call, many calls at once. Every answer is saved: the same question for the same company
is never paid for twice.

    python ai_check.py "integrates industrial robots" CHE-294.833.942 CHE-...
"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from dotenv import load_dotenv

from company_enrich import SCHEMA as ENRICH_SCHEMA  # company_profile table
from company_register import connect as connect_register, normalize

load_dotenv()

MODEL = "claude-haiku-5-5"
PER_CALL = 25        # companies in one request (shared instructions = cheaper)
PARALLEL = 12        # requests at the same time ("full speed")
MAX_COMPANIES = 500  # safety limit per click
PURPOSE_CHARS = 700  # long legal boilerplate at the end of purposes is not needed

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_checks (
    question TEXT NOT NULL,      -- normalized question
    uid TEXT NOT NULL,
    verdict TEXT NOT NULL,       -- yes | maybe | no
    reason TEXT,
    checked_on TEXT,
    PRIMARY KEY (question, uid)
);
"""

SYSTEM = """You screen Swiss companies for a B2B sales person.
For every company decide if it matches the user's question:
  yes   = the text clearly shows it
  maybe = plausible but not clear from the text
  no    = the text shows another business
Use only the text given (register purpose, maybe a website summary). Texts are often German,
French or Italian. The reason: max 12 English words, name the concrete evidence."""

OUT = {
    "type": "object",
    "properties": {"results": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"},
                       "verdict": {"type": "string", "enum": ["yes", "maybe", "no"]},
                       "reason": {"type": "string"}},
        "required": ["id", "verdict", "reason"], "additionalProperties": False}}},
    "required": ["results"], "additionalProperties": False,
}


def connect():
    conn = connect_register()
    conn.executescript(ENRICH_SCHEMA + SCHEMA)
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def qkey(question: str) -> str:
    return " ".join(normalize(question).split())


def cached(conn, question: str, uids: list) -> dict:
    if not uids:
        return {}
    q = qkey(question)
    out = {}
    for i in range(0, len(uids), 900):
        part = uids[i:i + 900]
        out.update({u: (v, r) for u, v, r in conn.execute(
            f"SELECT uid, verdict, reason FROM ai_checks WHERE question = ? "
            f"AND uid IN ({','.join('?' * len(part))})", [q, *part])})
    return out


def _ask(client, question: str, companies: list) -> dict:
    """One Haiku call for up to PER_CALL companies -> {uid: (verdict, reason)}."""
    lines = []
    for i, c in enumerate(companies):
        text = (c["purpose"] or "")[:PURPOSE_CHARS]
        if c.get("summary"):
            text += f" | Website: {c['summary']}"
        lines.append(f"[{i}] {c['name']} ({c['locality']}): {text}")
    resp = client.messages.create(
        model=MODEL, max_tokens=3000, system=SYSTEM,
        messages=[{"role": "user", "content": f"Question: {question}\n\nCompanies:\n"
                   + "\n".join(lines)}],
        output_config={"format": {"type": "json_schema", "schema": OUT}},
    )
    data = json.loads(next(b.text for b in resp.content if b.type == "text"))
    return {companies[r["id"]]["uid"]: (r["verdict"], r["reason"])
            for r in data["results"] if 0 <= r["id"] < len(companies)}


def check(question: str, uids: list) -> tuple:
    """Returns ({uid: (verdict, reason)}, note). Only unchecked companies cost money."""
    question = question.strip()
    uids = list(dict.fromkeys(uids))[:MAX_COMPANIES]
    if not question or not uids:
        return {}, "nothing to check"
    conn = connect()
    try:
        result = cached(conn, question, uids)
        todo = [u for u in uids if u not in result]
        if not todo:
            return result, f"{len(result)} from memory, 0 new"
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return result, "ANTHROPIC_API_KEY missing in .env"
        companies = []
        for i in range(0, len(todo), 900):
            part = todo[i:i + 900]
            companies += [dict(zip(["uid", "name", "locality", "purpose", "summary"], r))
                          for r in conn.execute(
                f"SELECT c.uid, c.name, c.locality, c.purpose, p.summary FROM companies c "
                f"LEFT JOIN company_profile p ON p.uid = c.uid "
                f"WHERE c.uid IN ({','.join('?' * len(part))})", part)]
        import anthropic
        client = anthropic.Anthropic(max_retries=4)
        chunks = [companies[i:i + PER_CALL] for i in range(0, len(companies), PER_CALL)]
        new, errors = {}, 0
        with ThreadPoolExecutor(PARALLEL) as pool:
            for fut in [pool.submit(_ask, client, question, ch) for ch in chunks]:
                try:
                    new.update(fut.result())
                except Exception as e:
                    errors += 1
                    err = f"{type(e).__name__}: {e}"
        today, q = date.today().isoformat(), qkey(question)
        conn.executemany("INSERT OR REPLACE INTO ai_checks VALUES (?,?,?,?,?)",
                         [(q, u, v, r, today) for u, (v, r) in new.items()])
        conn.commit()
        result.update(new)
        note = f"{len(new)} checked now, {len(uids) - len(todo)} from memory"
        if errors:
            note += f", {errors} request(s) failed ({err})"
        return result, note
    finally:
        conn.close()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    import re
    res, note = check(sys.argv[1], ["CHE" + re.sub(r"\D", "", u) for u in sys.argv[2:]])
    for u, (v, r) in res.items():
        print(f"{u}  {v:5}  {r}")
    print(note)
