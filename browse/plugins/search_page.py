"""The simple search page: /search (HTML) and /search.xlsx (Excel download).

One box in English -> query_translate.translate() turns it into DE/FR/IT terms -> the same
matches() search as everywhere else, with the company's website, e-mails, phones and people.
"""
import asyncio
import html
import io
import re
from urllib.parse import urlencode

from datasette import hookimpl
from datasette.utils.asgi import Response

import ai_check
import query_translate

DB = "ch_companies"
MAX_ROWS = 5000   # rows in the Excel file
SHOW_ROWS = 1000  # rows shown on the page (filtered/sorted in the browser)
CANTONS = ["AG", "AI", "AR", "BE", "BL", "BS", "FR", "GE", "GL", "GR", "JU", "LU", "NE", "NW",
           "OW", "SG", "SH", "SO", "SZ", "TG", "TI", "UR", "VD", "VS", "ZG", "ZH"]

SQL = """
with hits as (
  select c.uid, c.name, c.legal_form, c.street, c.postal_code, c.locality, c.canton, c.purpose,
         relevance(c.search_text, c.name, :core) as rel
  from companies c left join company_contacts k on k.uid = c.uid
  where c.in_liquidation = 0 and c.removed_on is null
    and (:canton = '' or c.canton = :canton)
    and (:contact = '' or k.website is not null)
    and matches(c.search_text, :q)
  order by rel desc, (k.website is null), c.canton, c.name
  limit :lim
),
people as (
  select p.uid, group_concat(coalesce(p.last_name, p.org_name) || coalesce(' ' || p.first_names, '')
         || coalesce(' (' || p.role || ')', ''), '; ') as people
  from company_people_current p where p.uid in (select uid from hits) group by p.uid
)
select h.name, 'CHE-' || substr(h.uid,4,3) || '.' || substr(h.uid,7,3) || '.' || substr(h.uid,10,3) as uid,
       h.legal_form, h.street, h.postal_code, h.locality, h.canton,
       k.website, k.emails, k.phones, pp.people, h.purpose,
       exists(select 1 from shortlist s where s.uid = h.uid) as picked, h.rel
from hits h left join company_contacts k on k.uid = h.uid left join people pp on pp.uid = h.uid
order by h.rel desc, (k.website is null), h.canton, h.name
"""
COLUMNS = ["Company", "UID", "Legal form", "Street", "Postal code", "Town", "Canton",
           "Website", "E-mails", "Phones", "People (board, management)", "Purpose"]

STYLE = """
body{font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:0;color:#1d2433;background:#f6f7f9}
header{background:#14213d;color:#fff;padding:14px 28px;font-size:18px;font-weight:600}
main{padding:20px 28px;max-width:1400px}
form{display:flex;gap:10px;flex-wrap:wrap;align-items:center;background:#fff;padding:16px;border-radius:8px;box-shadow:0 1px 3px #0001}
input[type=text]{flex:1;min-width:320px;font-size:17px;padding:10px 12px;border:1px solid #c5cad3;border-radius:6px}
select,button,a.btn{font-size:15px;padding:9px 14px;border-radius:6px;border:1px solid #c5cad3;background:#fff}
button{background:#1f6feb;color:#fff;border-color:#1f6feb;cursor:pointer}
a.btn{background:#1a7f37;color:#fff;border-color:#1a7f37;text-decoration:none}
.info{margin:14px 2px;color:#4b5565;font-size:14px}.info code{background:#eef1f5;padding:1px 5px;border-radius:4px}
table{border-collapse:collapse;width:100%;background:#fff;font-size:13.5px;box-shadow:0 1px 3px #0001}
th{background:#eef1f5;text-align:left;padding:8px;position:sticky;top:0}
td{padding:7px 8px;border-top:1px solid #e6e8ec;vertical-align:top}
td.p{color:#4b5565;max-width:420px}.muted{color:#8a93a3}
.examples a{margin-right:12px}
th.s{cursor:pointer;user-select:none}th.s:after{content:" \\2195";color:#8a93a3;font-weight:400}
tr.f th{background:#fff;padding:4px}tr.f input{width:100%;box-sizing:border-box;font-size:13px;padding:5px 6px;border:1px solid #c5cad3;border-radius:4px}
#shown{font-weight:600}
.rel{font-size:11px;padding:0 5px;border-radius:4px;background:#eef1f5;color:#8a93a3}.rel.hi{background:#ddf4ff;color:#0969da}
.aibar input#ask{width:420px;font-size:14px;padding:7px 9px;border:1px solid #c5cad3;border-radius:6px}
.v{font-weight:700;padding:1px 6px;border-radius:4px}.v.yes{background:#dafbe1;color:#1a7f37}.v.maybe{background:#fff8c5;color:#9a6700}.v.no{background:#ffebe9;color:#b42318}
td.ai{min-width:150px;font-size:12.5px}
header a.sl{float:right;color:#fff;font-size:15px}
input.pick{transform:scale(1.25);margin-right:6px}
"""

# Column filters + click-to-sort, all in the browser: no new search needed.
SCRIPT = """<script>
const norm = s => s.normalize('NFKD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase();
const tbl = document.getElementById('res'), body = tbl.tBodies[0];
const rows = Array.from(body.rows), inputs = Array.from(tbl.querySelectorAll('tr.f input'));
rows.forEach(r => r._t = Array.from(r.cells).map(c => norm(c.innerText)));
function apply(){
  const f = inputs.map(i => norm(i.value.trim()).split(/\\s+/).filter(Boolean));
  let n = 0;
  rows.forEach(r => { const ok = f.every((words,i) => words.every(w => w.startsWith('-') && w.length>1 ? !r._t[i].includes(w.slice(1)) : r._t[i].includes(w)));
    r.style.display = ok ? '' : 'none'; if (ok) n++; });
  document.getElementById('shown').textContent = n;
}
inputs.forEach(i => i.addEventListener('input', apply));
// AI check: send the visible rows + the question, fill the AI column with the answers
document.getElementById('aibtn').addEventListener('click', async () => {
  const uids = rows.filter(r => r.style.display !== 'none').map(r => r.querySelector('td.ai').dataset.uid);
  const q = document.getElementById('ask').value.trim(), st = document.getElementById('aistat');
  if (!q) { alert('Type what the AI should check'); return; }
  if (uids.length > 500 && !confirm(uids.length + ' rows visible, only the first 500 are checked. Continue?')) return;
  st.textContent = 'checking ' + Math.min(uids.length, 500) + ' companies…';
  const r = await fetch('/ai/check', {method:'POST', headers:{'content-type':'application/json'},
    body: JSON.stringify({question: q, uids: uids})});
  const d = await r.json();
  if (!r.ok) { st.textContent = d.error || 'failed'; return; }
  rows.forEach(row => { const c = row.querySelector('td.ai'), v = d.results[c.dataset.uid];
    if (v) { c.innerHTML = '<span class="v ' + v[0] + '">' + v[0] + '</span> <span class="muted"></span>';
      c.lastChild.textContent = v[1]; row._t = Array.from(row.cells).map(x => norm(x.innerText)); } });
  st.textContent = d.note + ' — tip: type "yes" in the filter box under "AI check"';
});
// tick box = add to / remove from the shortlist (saved at once)
document.querySelectorAll('input.pick').forEach(cb => cb.addEventListener('change', async () => {
  const r = await fetch('/shortlist/toggle', {method:'POST',
    headers:{'content-type':'application/x-www-form-urlencoded'},
    body:'uid='+cb.dataset.uid+'&on='+(cb.checked?1:0)});
  if (!r.ok) { cb.checked = !cb.checked; alert('Could not save'); return; }
  document.getElementById('picked').textContent = (await r.json()).count;
}));
tbl.querySelectorAll('th.s').forEach((th,i) => th.addEventListener('click', () => {
  const dir = th._d = -(th._d || -1);
  rows.sort((a,b) => (a._t[i] || '\\uffff').localeCompare(b._t[i] || '\\uffff') * dir).forEach(r => body.appendChild(r));
}));
</script>"""


def _params(request):
    a = request.args
    canton = (a.get("canton") or "").upper()
    return ((a.get("q") or "").strip(), canton if canton in CANTONS else "",
            "1" if a.get("contact") else "")


async def _run(datasette, phrase, canton, contact, limit):
    query, core, note = await asyncio.to_thread(query_translate.translate_full, phrase)
    db = datasette.get_database(DB)
    res = await db.execute(SQL, {"q": query, "core": core, "canton": canton,
                                 "contact": contact, "lim": limit}, custom_time_limit=60000)
    return query, core, note, [list(r) for r in res.rows]


def _e(x):
    return html.escape(str(x)) if x not in (None, "") else ""


def _rel(rel, core):
    """Small label: was the company found by a core word or only by a related word?"""
    if not core:
        return ""
    return " <span class='rel hi'>core</span>" if rel else " <span class='rel'>related</span>"


def _ai_cell(uid, v):
    """The AI verdict cell: coloured word + short reason (empty until checked)."""
    if not v:
        return f"<td class='ai' data-uid='{uid}'></td>"
    return (f"<td class='ai' data-uid='{uid}'><span class='v {v[0]}'>{v[0]}</span> "
            f"<span class='muted'>{_e(v[1])}</span></td>")


def _page(phrase, canton, contact, query, note, rows, total_more, picked=0, verdicts=None,
          core=""):
    verdicts = verdicts or {}
    opts = "".join(f'<option value="{c}"{" selected" if c == canton else ""}>{c}</option>'
                   for c in CANTONS)
    out = [f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Swiss company search</title>
<style>{STYLE}</style></head><body><header>Swiss company search <a class="sl" href="/shortlist">Shortlist (<span id="picked">{picked}</span>)</a></header><main>
<form method="get" action="/search">
<input type="text" name="q" value="{_e(phrase)}" placeholder="e.g. ship spare parts, robotics distributor, medium voltage switchgear" autofocus>
<select name="canton"><option value="">All cantons</option>{opts}</select>
<label><input type="checkbox" name="contact" value="1"{" checked" if contact else ""}> only with website/contact</label>
<button type="submit">Search</button>
</form>"""]
    if not phrase:
        ex = ["ship spare parts", "marine equipment trading", "robotics distributor",
              "medium voltage switchgear", "industrial valves wholesale"]
        out.append('<p class="info examples">Type in English, the search covers German, French '
                   'and Italian company descriptions. Examples: ' + "".join(
                       f'<a href="/search?{urlencode({"q": x})}">{x}</a>' for x in ex) + "</p>")
    else:
        dl = "/search.xlsx?" + urlencode({"q": phrase, "canton": canton, "contact": contact})
        found = f"{len(rows)}{'+' if total_more else ''}"
        out.append(f'<p class="info"><b>{found} companies</b> &nbsp; <a class="btn" href="{dl}">'
                   f'Download Excel</a> &nbsp; Searched for: <code>{_e(query)}</code> '
                   + (f'Ranked first (core): <code>{_e(core)}</code> ' if core else '') +
                   f'<span class="muted">({_e(note)})</span> '
                   f'<a href="#" onclick="var b=document.querySelector(\'input[name=q]\');'
                   f'b.value=\'=\'+{html.escape(repr(query))};b.focus();return false;">edit these words</a></p>')
        if rows:
            heads = ["Company", "AI check", "Town", "Canton", "Website", "E-mail", "Phone", "People",
                     "Purpose"]
            out.append(f'<p class="info"><span id="shown">{len(rows)}</span> of {len(rows)} shown. '
                       'Tick the box next to a company to put it on your <a href="/shortlist">shortlist</a>; extra data is collected only for those. Type in the boxes under the headers to filter each column (several '
                       'words = all must appear, <code>-word</code> = without it); click a '
                       'header to sort.</p>')
            out.append(f'<p class="info aibar"><b>AI check</b> of the rows you see now: '
                       f'<input type="text" id="ask" value="{_e(phrase)}" '
                       f'placeholder="what should the AI check, e.g. integrates industrial robots"> '
                       f'<button id="aibtn" type="button">Check visible with AI</button> '
                       f'<span id="aistat" class="muted">yes / maybe / no per company; '
                       f'answers are saved, nothing is paid twice</span></p>')
            out.append('<table id="res"><thead><tr>'
                       + "".join(f'<th class="s">{c}</th>' for c in heads)
                       + '</tr><tr class="f">'
                       + "".join(f'<th><input type="search" placeholder="filter {c.lower()}"></th>'
                                 for c in heads)
                       + "</tr></thead><tbody>")
            for r in rows:
                (name, uid, _lf, _st, pc, town, cant, web, emails, phones, people, purpose, picked,
                 rel) = r
                raw = uid.replace('-', '').replace('.', '')
                link = f'<a href="{_e(web)}" target="_blank">{_e(re.sub(r"^https?://(www\\.)?", "", web))}</a>' if web else '<span class="muted">-</span>'
                short = (purpose or "")[:260] + ("…" if purpose and len(purpose) > 260 else "")
                out.append(
                    f"<tr><td><label title='add to shortlist'><input type='checkbox' class='pick' "
                    f"data-uid='{raw}'{' checked' if picked else ''}> </label><b>{_e(name)}</b>{_rel(rel, core)}<br><span class='muted'>{_e(uid)}</span></td>"
                    f"{_ai_cell(raw, verdicts.get(raw))}"
                    f"<td>{_e(pc)} {_e(town)}</td><td>{_e(cant)}</td><td>{link}</td>"
                    f"<td>{_e((emails or '').replace(' | ', ', '))}</td>"
                    f"<td>{_e((phones or '').replace(' | ', ', '))}</td>"
                    f"<td>{_e((people or '')[:300])}</td><td class='p'>{_e(short)}</td></tr>")
            out.append("</tbody></table>" + SCRIPT)
            if total_more:
                out.append(f'<p class="info">Showing the first {SHOW_ROWS}. The Excel file '
                           f'has up to {MAX_ROWS}. Add words or pick a canton to narrow down.</p>')
        out.append('<p class="info muted">Tip: start with "=" to search exact terms without '
                   'translation, e.g. <code>=schaltanlag handel|vertrieb -immobilien</code></p>')
    out.append("</main></body></html>")
    return "".join(out)


async def search_page(datasette, request):
    phrase, canton, contact = _params(request)
    picked = (await datasette.get_database(DB).execute(
        "select count(*) from shortlist")).first()[0]
    if not phrase:
        return Response.html(_page("", canton, contact, "", "", [], False, picked))
    query, core, note, rows = await _run(datasette, phrase, canton, contact, SHOW_ROWS + 1)
    more = len(rows) > SHOW_ROWS
    rows = rows[:SHOW_ROWS]
    uids = [r[1].replace("-", "").replace(".", "") for r in rows]
    verdicts = await asyncio.to_thread(_cached, phrase, uids)
    return Response.html(_page(phrase, canton, contact, query, note, rows, more, picked,
                               verdicts, core))


def _cached(phrase, uids):
    conn = ai_check.connect()
    try:
        return ai_check.cached(conn, phrase, uids)
    finally:
        conn.close()


async def ai_check_route(datasette, request):
    import json
    try:
        body = json.loads((await request.post_body()) or b"{}")
    except ValueError:
        return Response.json({"error": "bad request"}, status=400)
    results, note = await asyncio.to_thread(ai_check.check, body.get("question") or "",
                                            body.get("uids") or [])
    return Response.json({"results": results, "note": note})


async def search_xlsx(datasette, request):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    phrase, canton, contact = _params(request)
    query, core, note, rows = await _run(datasette, phrase, canton, contact, MAX_ROWS)
    wb = Workbook()
    ws = wb.active
    ws.title = "Companies"
    ws.append(COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([x if x is not None else "" for x in r[:len(COLUMNS)]])
    for col, width in zip("ABCDEFGHIJKL", [40, 17, 22, 28, 10, 20, 8, 32, 40, 22, 60, 90]):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    info = wb.create_sheet("Search")
    for row in [("Phrase", phrase), ("Searched for", query), ("Note", note),
                ("Canton", canton or "all"), ("Only with contact", "yes" if contact else "no"),
                ("Companies", len(rows))]:
        info.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    fname = re.sub(r"[^a-z0-9]+", "-", phrase.lower()).strip("-")[:40] or "companies"
    return Response(buf.getvalue(), content_type=(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        headers={"content-disposition": f'attachment; filename="{fname}.xlsx"'})


@hookimpl
def register_routes():
    return [(r"^/search$", search_page), (r"^/search\.xlsx$", search_xlsx),
            (r"^/ai/check$", ai_check_route)]


@hookimpl
def skip_csrf(scope):
    return scope.get("path", "") == "/ai/check"   # local app, the page's own button
