"""SQL functions for the Datasette browser (browse.py).

matches(search_text, query) uses the same rules as search_companies.py:
  words separated by spaces must ALL match, "a|b" = a or b, "-word" = must NOT match,
  "_" = a space inside one term;
  case and accents do not matter ("uberwachung" finds "Überwachung").
"""
import unicodedata
from functools import lru_cache

from datasette import hookimpl


def _normalize(text):
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


@lru_cache(maxsize=256)
def _compile(query):
    """[(regex, negate)] for a query; compiled once per query, not once per company row."""
    out = []
    for word in query.split():
        negate = word.startswith("-") and len(word) > 1
        # "_" stands for a space inside one term ("pieces_de_rechange")
        alts = [_normalize(a.replace("_", " ")) for a in word.lstrip("-").split("|") if a]
        if alts:
            # plain substring tests: ~2.5x faster than one regex alternation of the same
            # 20 terms over 800k purposes (5 s vs 12 s, measured)
            out.append((tuple(alts), negate))
    return tuple(out)


def matches(search_text, query):
    if not query or not query.strip():
        return 1
    text = search_text or ""
    for alts, negate in _compile(query):
        hit = False
        for a in alts:
            if a in text:
                hit = True
                break
        if hit == negate:
            return 0
    return 1


@lru_cache(maxsize=64)
def _core(core):
    return tuple(_normalize(t.replace("_", " ")) for t in (core or "").split("|") if t)


def relevance(search_text, name, core):
    """Ranking: 2 = a core term is in the description, +1 = it is even in the name.
    0 = found only through the broad related words."""
    terms = _core(core)
    if not terms:
        return 0
    score = 2 if any(t in (search_text or "") for t in terms) else 0
    n = _normalize(name or "")
    return score + (1 if any(t in n for t in terms) else 0)


@hookimpl
def prepare_connection(conn):
    conn.create_function("matches", 2, matches, deterministic=True)
    conn.create_function("normalize", 1, _normalize, deterministic=True)
    conn.create_function("relevance", 3, relevance, deterministic=True)
