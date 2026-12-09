"""SQL functions for the Datasette browser (browse.py).

matches(search_text, query) uses the same rules as search_companies.py:
  words separated by spaces must ALL match, "a|b" = a or b, "-word" = must NOT match,
  "_" = a space inside one term;
  case and accents do not matter ("uberwachung" finds "Überwachung").
"""
import unicodedata

from datasette import hookimpl


def _normalize(text):
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def matches(search_text, query):
    if not query or not query.strip():
        return 1
    text = search_text or ""
    for word in query.split():
        negate = word.startswith("-") and len(word) > 1
        # "_" stands for a space inside one term ("pieces_de_rechange")
        alts = [_normalize(a.replace("_", " ")) for a in word.lstrip("-").split("|") if a]
        hit = any(a in text for a in alts)
        if hit == negate:
            return 0
    return 1


@hookimpl
def prepare_connection(conn):
    conn.create_function("matches", 2, matches, deterministic=True)
    conn.create_function("normalize", 1, _normalize, deterministic=True)
