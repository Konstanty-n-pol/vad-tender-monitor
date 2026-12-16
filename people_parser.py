"""Extract people (board members, managers, signatories) and auditors from the text of Swiss
commercial-register publications (SHAB/FOSC/FUSC, rubrics HR01 new entry and HR02 change).

Most cantons (all German- and Italian-speaking ones, and some French-speaking ones) write the
people part as headed lists, one entry per person, separated by ";":

    Eingetragene Personen neu oder mutierend: Müller, Hans Peter, von Basel, in Zürich,
    Mitglied des Verwaltungsrates, mit Kollektivunterschrift zu zweien [bisher: in Bern];
    UTA Treuhand AG (CHE-107.117.282), in Lenzburg, Revisionsstelle.
    Ausgeschiedene Personen und erloschene Unterschriften: Meier, Anna, deutsche
    Staatsangehörige, in Basel, Geschäftsführerin, mit Einzelunterschrift.

The same structure exists in Italian ("Nuove persone iscritte o modifiche", "Persone
dimissionarie e firme cancellate") and French ("Inscription ou modification de personne(s)",
"Personne(s) et signature(s) radiée(s)"). parse_people() handles those, deterministically.

Several French-speaking cantons (GE and VD above all, also NE, FR, part of VS) instead write
free prose ("X, d'Iran, à Nice, avec signature collective à deux, et Y ... sont membres du
conseil"). has_person_sections() returns False for those; they need the LLM extractor in
company_people.py. Headings were collected from 1,500 publications of 20 Nov - 9 Dec 2026.
"""
import re

# heading -> action. Order matters only for readability; matching is by regex alternation.
ADDED_HEADINGS = [
    "Eingetragene Personen neu oder mutierend", "Eingetragene Personen", "Eingetragene Person geändert",
    "Eingetragene Person", "Neu eingetragene Personen",
    "Nuove persone iscritte o modifiche", "Persone iscritte", "Persona iscritta", "Persone registrate",
    "Inscription ou modification de personne\\(s\\)", "Personne\\(s\\) inscrite\\(s\\)",
    "Nouvelles personnes inscrites", "Nouvelle personne inscrite", "Personnes inscrites",
    "Personne inscrite",
]
REMOVED_HEADINGS = [
    "Ausgeschiedene Personen und erloschene Unterschriften", "Ausgeschiedene Personen",
    "Persone dimissionarie e firme cancellate", "Persone dimissionarie",
    "Personne\\(s\\) et signature\\(s\\) radiée\\(s\\)", "Personne\\(s\\) radiée\\(s\\)",
    "Personnes radiées", "Personne radiée",
]
_HEADING_RE = re.compile(
    "(" + "|".join(ADDED_HEADINGS + REMOVED_HEADINGS) + r")\s*:", re.IGNORECASE)
_REMOVED_RE = re.compile("^(?:" + "|".join(REMOVED_HEADINGS) + ")$", re.IGNORECASE)

# "[bisher: ...]", "[finora: ...]", "[précédemment: ...]" — previous values of a changed entry
_PREVIOUS_RE = re.compile(r"\[\s*(?:bisher|finora|précédemment|precedemment)\s*:\s*([^\]]*)\]", re.I)
_UID_RE = re.compile(r"\(?\s*(CHE-\d{3}\.\d{3}\.\d{3})\s*\)?")

_ORIGIN_RE = re.compile(
    r"^(?:von|de|d'|d’|da|dal|dalla|di)\s|staatsangehörig|staatsbürger|ressortissant|"
    r"cittadin[oaie]|citoyen|de nationalité|nationalité|apolide|staatenlos", re.I)
_RESIDENCE_RE = re.compile(r"^(?:in|à|a|ad)\s+\S", re.I)
_SIGNATURE_RE = re.compile(
    r"unterschrift|prokura|zeichnungsberecht|zeichnungsrecht|signature|procuration|"
    r"\bfirma\b|procura|droit de signature|diritto di firma|sans signature|senza firma", re.I)
_SHARES_RE = re.compile(
    r"stammanteil|parts? sociales?|\bquot[ae]\b|genossenschaftsantei|anteilschein|"
    r"\bactions?\b|\bazioni\b|\baktien\b", re.I)
_NICKNAME_RE = re.compile(r"^(?:genannt|dit|dite|detto|detta)\s", re.I)
_ORG_HINT_RE = re.compile(
    r"\b(?:AG|SA|GmbH|Sàrl|Sagl|S\.A\.|S\.?R\.?L\.?|S\.p\.A\.|B\.V\.|N\.V\.|Ltd|Ltda|LLC|"
    r"Inc|KG|GbR|Genossenschaft|Stiftung|"
    r"Fondation|Fondazione|Verein|Association|Treuhand|Revision|Fiduciaire|Fiduciaria|"
    r"Revisione|révision)\b", re.I)


# Where a person list runs into ordinary prose: ". Die Gesellschaft ...", ". Zweck: ...",
# ". Nouvelle succursale: ...". Abbreviations inside entries ("Dr. Georg", "S.A. Fiscalité")
# are not followed by an article or by a capitalised "Label:".
_SENTENCE_END_RE = re.compile(
    r"\.\s+(?=(?:Die|Der|Das|La|Le|Les|Il|Lo|Gli|I)\s|[A-ZÄÖÜÉÈ][\w\- ]{2,40}\s?:)")


def has_person_sections(text: str) -> bool:
    return bool(_HEADING_RE.search(text or ""))


def _split_top_level(s: str, sep: str) -> list:
    """Split on sep, but not inside (...) or [...]."""
    out, depth, cur = [], 0, []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        if depth == 0 and s.startswith(sep, i):
            out.append("".join(cur))
            cur = []
            i += len(sep)
            continue
        cur.append(ch)
        i += 1
    out.append("".join(cur))
    return [p.strip() for p in out if p.strip()]


def _sections(text: str) -> list:
    """[(action, body)] for each headed person list in the text."""
    # hide "[bisher: ...]" so the colon inside it is never mistaken for a heading
    masked = _PREVIOUS_RE.sub(lambda m: "[" + "\x00" * (len(m.group(0)) - 2) + "]", text)
    matches = list(_HEADING_RE.finditer(masked))
    out = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        action = "removed" if _REMOVED_RE.match(m.group(1).strip()) else "added"
        out.append((action, text[m.end():end]))
    return out


def parse_entry(entry: str, action: str) -> dict:
    raw = " ".join(entry.split()).strip(" .")
    previous = "; ".join(m.group(1).strip() for m in _PREVIOUS_RE.finditer(raw)) or None
    body = _PREVIOUS_RE.sub("", raw).strip(" .,")
    tokens = _split_top_level(body, ", ")
    rec = dict(action=action, kind="person", last_name=None, first_names=None, org_name=None,
               org_uid=None, origin=None, residence=None, role=None, signature=None,
               shares=None, previous=previous, raw=raw)
    if not tokens:
        return rec

    first = tokens[0]
    uid = _UID_RE.search(first)
    if uid or (len(tokens) < 3 and _ORG_HINT_RE.search(first)) or (
            _ORG_HINT_RE.search(first) and len(tokens) > 1 and _RESIDENCE_RE.match(tokens[1])):
        rec["kind"] = "organisation"
        rec["org_name"] = _UID_RE.sub("", first).strip(" ,\"'«»")
        rec["org_uid"] = uid.group(1) if uid else None
        rest = tokens[1:]
    else:
        rec["last_name"] = first.strip(" \"")
        rest = tokens[1:]
        if rest and not (_ORIGIN_RE.search(rest[0]) or _RESIDENCE_RE.match(rest[0])):
            rec["first_names"] = rest.pop(0)
        while rest and _NICKNAME_RE.match(rest[0]):
            rec["first_names"] = f"{rec['first_names'] or ''}, {rest.pop(0)}".strip(", ")

    roles, signatures, shares = [], [], []
    for tok in rest:
        if rec["origin"] is None and rec["residence"] is None and _ORIGIN_RE.search(tok):
            rec["origin"] = tok
        elif rec["residence"] is None and _RESIDENCE_RE.match(tok):
            rec["residence"] = re.sub(r"^(?:in|à|a|ad)\s+", "", tok, flags=re.I)
        elif _SHARES_RE.search(tok) and re.search(r"\d|CHF|ohne|sans|senza", tok):
            shares.append(tok)
        elif _SIGNATURE_RE.search(tok):
            signatures.append(tok)
        else:
            roles.append(tok)
    rec["role"] = ", ".join(roles) or None
    rec["signature"] = ", ".join(signatures) or None
    rec["shares"] = ", ".join(shares) or None
    return rec


def parse_people(text: str) -> list:
    """All person/organisation entries in a publication text's headed lists."""
    out = []
    for action, body in _sections(text or ""):
        # a section ends at its last entry's full stop when ordinary prose follows; entries
        # themselves never contain ". " followed by a capitalised sentence start except in
        # abbreviations, so cut at the first ". X" that starts a non-entry sentence
        for entry in _split_top_level(body, ";"):
            entry = _SENTENCE_END_RE.split(entry)[0]
            rec = parse_entry(entry, action)
            if rec["last_name"] or rec["org_name"]:
                out.append(rec)
    return out
