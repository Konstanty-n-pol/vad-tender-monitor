"""Weekly newsletter digest for the CEO (runs on your Mac, privacy first).

What it does:
  1. Logs in to the newsletter mailbox over IMAP, READ-ONLY (it cannot send, delete or mark).
  2. Takes the mails of the last 7 days, skips sign-up confirmations / terms / system mails.
  3. Keeps only the text (no images, no tracking links, no footers), hides e-mail
     addresses and phone numbers.
  4. Sends that text to Claude with the Sourcing Manager instructions -> 1-page summary.
  5. Saves it in raporty/YYYY-MM-DD.md (and e-mails it if DIGEST_MAIL_TO is set).

Settings in .env (never in the chat, never on GitHub):
    NEWSLETTER_IMAP_USER=twoja.skrzynka@gmail.com
    NEWSLETTER_IMAP_PASSWORD=xxxx xxxx xxxx xxxx    # Google "app password"
    DIGEST_MAIL_TO=                                 # optional: CEO address
    ANTHROPIC_API_KEY=...                           # already there

Commands:
    python newsletter_digest.py --dry-run     # only lists the mails, no Claude, free
    python newsletter_digest.py               # full summary of the last 7 days
    python newsletter_digest.py --days 14
"""
import argparse
import email
import imaplib
import os
import re
import smtplib
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from html import unescape
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")   # .env next to this file, also when run from launchd
OUT_DIR = HERE / "raporty"
IMAP_HOST = "imap.gmail.com"
MODEL = "claude-sonnet-5-5"   # good writing for the CEO; one call per week = small cost
MAIL_CHARS = 3500             # text kept per mail (newsletters repeat a lot)
TOTAL_CHARS = 250_000         # safety cap for one week
HISTORY_DAYS = 56             # senders seen in the last 8 weeks = "companies we follow"

# mails that are not newsletters (subject check, any language we see)
SKIP_RE = re.compile(
    r"confirm|bestätig|potwierd|verify|verif|welcome|willkommen|witamy|bienvenue|"
    r"subscription|abonnement|subskryp|newsletter.?anmeld|terms|agb|regulamin|privacy|"
    r"datenschutz|prywatno|password|passwort|hasło|security alert|sicherheitswarnung|"
    r"alert bezpiecze|sign.?in|login|anmeldung|account|konto", re.I)
SYSTEM_SENDERS = re.compile(r"google\.com|accounts\.|no-?reply@accounts|mailer-daemon", re.I)

SYSTEM = """Jesteś Sourcing Managerem w firmie Techtorinio. Szukasz nowych okazji zakupowych: \
produktów, dostawców, trendów i promocji. Jesteś zapisany na newslettery obserwowanych firm.

Zadanie: przygotuj dla CEO podsumowanie najważniejszych informacji z newsletterów (dostajesz \
ich tekst poniżej, każdy z nadawcą i datą).

Jak pracujesz:
1. Z każdego newslettera wyciągnij tylko konkrety: nowe produkty i kolekcje (nazwa, kategoria, \
cena); promocje i rabaty (ile %, na co, do kiedy); zmiany cen; nowych dostawców, marki i \
kategorie, w które wchodzą firmy; sygnały o sytuacji firmy (wyprzedaże końcówek, problemy z \
dostępnością, nowe kanały sprzedaży, nowe rynki).
2. Oceń każdą informację z perspektywy sourcingu: okazja (produkt do sprawdzenia, nisza, \
dostawca) czy zagrożenie (konkurencja obniża ceny, wchodzi w naszą kategorię).
3. Nie zgaduj i nie dopowiadaj. Brak ceny albo daty = „brak danych”. Każdą informację podpisz \
nazwą firmy i datą maila.

Format (maksymalnie 1 strona, po polsku, Markdown):
# Podsumowanie tygodnia: [daty]
## Najważniejsze w 3 punktach
## Okazje sourcingowe
Tabela: produkt / kategoria | firma | cena | dlaczego warto | rekomendowany krok \
(sprawdzić dostawcę / zamówić próbkę / obserwować)
## Ruchy konkurencji
## Promocje i ceny (z datą końca promocji)
## Trendy (co powtarza się u kilku firm naraz)
## Rekomendacje na ten tydzień (maks. 3, priorytet wysoki / średni / niski)

Zasady: krótko i konkretnie, bez lania wody i bez streszczania całych maili. Lepiej 5 ważnych \
rzeczy niż 30 drobnych. Jeśli w tym tygodniu nie było nic istotnego, napisz to wprost. \
Listę firm bez maili dopisze program, nie twórz jej."""


# ------------------------------------------------------------------ reading the mailbox

def _imap():
    user = os.environ.get("NEWSLETTER_IMAP_USER")
    pwd = os.environ.get("NEWSLETTER_IMAP_PASSWORD")
    if not user or not pwd:
        sys.exit("Brak NEWSLETTER_IMAP_USER / NEWSLETTER_IMAP_PASSWORD w .env")
    m = imaplib.IMAP4_SSL(IMAP_HOST)
    m.login(user, pwd.replace(" ", ""))
    m.select("INBOX", readonly=True)    # read-only: nothing in the mailbox can change
    return m


def _search_since(m, days):
    since = (date.today() - timedelta(days=days)).strftime("%d-%b-%Y")
    typ, data = m.search(None, "SINCE", since)
    return data[0].split() if typ == "OK" else []


def _sender(msg):
    name, addr = parseaddr(str(msg.get("From", "")))
    domain = addr.split("@")[-1].lower() if "@" in addr else addr
    return (name or domain).strip(), domain


def _text(msg) -> str:
    """Plain text of a mail: prefer text/plain, else strip the HTML."""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        body = part.get_content()
    except Exception:
        body = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if part.get_content_type() == "text/html":
        body = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", body)
        body = re.sub(r"(?i)<br\s*/?>|</p>|</tr>|</td>|</div>|</a>|</h\d>|</li>", "\n", body)
        body = unescape(re.sub(r"(?s)<[^>]+>", " ", body))
    body = re.sub(r"https?://\S+", "", body)                                  # links
    body = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", body)                # addresses
    # phones: international (+41 / 0041 ...) or Swiss/Polish style "044 123 45 67";
    # kept strict on purpose so prices like "1 299.00" are NOT removed
    body = re.sub(r"(?<!\d)(?:\+|00)\d{2}[\d ()/.-]{7,14}\d", "[tel]", body)
    body = re.sub(r"(?<![\d.,])0\d{2} ?\d{3} ?\d{2} ?\d{2}(?!\d)", "[tel]", body)
    body = re.sub(r"(?im)^.*(unsubscribe|abmelden|wypisz|désinscri|impressum).*$", "", body)
    lines = [ln.strip() for ln in body.splitlines()]
    return "\n".join(ln for ln in lines if ln)[:MAIL_CHARS]


def read_mails(days):
    m = _imap()
    try:
        mails, skipped = [], 0
        for num in _search_since(m, days):
            typ, data = m.fetch(num, "(BODY.PEEK[])")    # PEEK = do not mark as read
            if typ != "OK" or not data or not isinstance(data[0], tuple):
                continue
            msg = email.message_from_bytes(data[0][1], policy=policy.default)
            subject = str(msg.get("Subject", ""))
            name, domain = _sender(msg)
            if SKIP_RE.search(subject) or SYSTEM_SENDERS.search(domain):
                skipped += 1
                continue
            try:
                when = parsedate_to_datetime(msg["Date"]).date().isoformat()
            except Exception:
                when = "brak daty"
            mails.append(dict(company=name, domain=domain, date=when, subject=subject,
                              text=_text(msg)))
        # senders of the last 8 weeks, to find who went silent
        history = Counter()
        for num in _search_since(m, HISTORY_DAYS):
            typ, data = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM)])")
            if typ == "OK" and data and isinstance(data[0], tuple):
                hdr = email.message_from_bytes(data[0][1], policy=policy.default)
                name, domain = _sender(hdr)
                if not SYSTEM_SENDERS.search(domain):
                    history[(domain, name)] += 1
        return mails, skipped, history
    finally:
        m.logout()


# ------------------------------------------------------------------ summary

def summarize(mails, start, end) -> str:
    import anthropic
    parts, total = [], 0
    for x in sorted(mails, key=lambda x: (x["company"].lower(), x["date"])):
        block = (f"=== {x['company']} ({x['domain']}) | {x['date']} | {x['subject']}\n"
                 f"{x['text']}\n")
        if total + len(block) > TOTAL_CHARS:
            break
        parts.append(block)
        total += len(block)
    resp = anthropic.Anthropic().messages.create(
        model=MODEL, max_tokens=4000, system=SYSTEM,
        messages=[{"role": "user", "content": f"Okres: {start} – {end}. "
                   f"Liczba newsletterów: {len(parts)}.\n\n" + "\n".join(parts)}],
    )
    return next(b.text for b in resp.content if b.type == "text")


def silent_companies(mails, history):
    seen_now = {x["domain"] for x in mails}
    names = {}
    for (domain, name), _n in history.items():
        names.setdefault(domain, name)
    return sorted(f"{names[d]} ({d})" for d in names if d not in seen_now)


def send_mail(to, subject, body):
    msg = EmailMessage()
    msg["From"] = os.environ["NEWSLETTER_IMAP_USER"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(os.environ["NEWSLETTER_IMAP_USER"],
                os.environ["NEWSLETTER_IMAP_PASSWORD"].replace(" ", ""))
        s.send_message(msg)


def main():
    ap = argparse.ArgumentParser(description="Weekly newsletter digest")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true", help="only list mails, no Claude call")
    args = ap.parse_args()

    end = date.today()
    start = end - timedelta(days=args.days)
    mails, skipped, history = read_mails(args.days)
    silent = silent_companies(mails, history)
    print(f"{len(mails)} newsletterów, {skipped} pominiętych (potwierdzenia, systemowe)")
    if args.dry_run:
        for x in mails:
            print(f"  {x['date']}  {x['company']:30.30}  {x['subject'][:70]}")
        print("Bez maila w tym okresie:", ", ".join(silent) or "-")
        return

    if mails:
        report = summarize(mails, start, end)
    else:
        report = f"# Podsumowanie tygodnia: {start} – {end}\n\nBrak newsletterów w tym okresie."
    report += ("\n\n## Firmy bez maila w tym tygodniu\n"
               + ("\n".join(f"- {s}" for s in silent) if silent else "- wszystkie przysłały")
               + "\n\n_Może to znaczyć, że zapis nie zadziałał._\n"
               f"\n<sub>Wygenerowano {datetime.now():%Y-%m-%d %H:%M}, {len(mails)} maili.</sub>\n")
    OUT_DIR.mkdir(exist_ok=True)
    path = OUT_DIR / f"{end.isoformat()}.md"
    path.write_text(report, encoding="utf-8")
    print(f"Zapisano: {path}")
    to = os.environ.get("DIGEST_MAIL_TO")
    if to:
        send_mail(to, f"Podsumowanie newsletterów {start} – {end}", report)
        print(f"Wysłano do: {to}")


if __name__ == "__main__":
    main()
