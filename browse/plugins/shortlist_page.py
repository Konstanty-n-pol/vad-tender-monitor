"""The shortlist: companies you ticked on /search, plus everything collected about them.

/shortlist           page with profile, contacts, people and news per company
/shortlist/toggle    POST uid=..&on=1|0   (the tick box on /search)
/shortlist/enrich    POST  -> starts company_enrich.run() in the background
/shortlist.xlsx      Excel download
/shortlist/research  POST uid=..&refresh=0|1 -> deep research for one company (background)
/shortlist/research/CHE123456789      the research report as a page
/shortlist/research/CHE123456789.md   the same report as a Markdown file
"""
import asyncio
import io
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from datasette import hookimpl
from datasette.utils.asgi import Response

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # so the sibling plugin file can be imported
import company_enrich  # noqa: E402
import company_research  # noqa: E402
from search_page import DB, STYLE, _e  # noqa: E402

# state of the background enrichment (one run at a time)
JOB = {"running": False, "log": []}
# deep research: uid -> last progress line while running; at most 2 companies at a time
RESEARCH = {}
RESEARCH_POOL = ThreadPoolExecutor(2)
RESEARCH_RESULT = {}   # uid -> note of the last run (shown if it did not produce a report)

SQL = """
select s.uid, c.name, c.locality, c.canton, k.website, k.emails, k.phones,
       (select group_concat(coalesce(p.last_name, p.org_name) || coalesce(' ' || p.first_names, '')
               || coalesce(' (' || p.role || ')', ''), '; ')
        from company_people_current p where p.uid = s.uid) as people,
       f.summary, f.products, f.customers, f.signals, f.size_hint,
       s.added_on, s.enriched_on, s.enrich_note, c.purpose, r.made_on, r.report_md
from shortlist s left join companies c on c.uid = s.uid
left join company_contacts k on k.uid = s.uid left join company_profile f on f.uid = s.uid
left join company_research r on r.uid = s.uid
order by s.enriched_on is not null, s.added_on desc, c.name
"""
COLUMNS = ["UID", "Company", "Town", "Canton", "Website", "E-mails", "Phones", "People",
           "Summary", "Products", "Customers", "Signals", "Size", "Added", "Enriched", "Note",
           "Register purpose", "Research date", "Research report", "News"]


def _fmt_uid(u):
    return f"CHE-{u[3:6]}.{u[6:9]}.{u[9:12]}"


async def _load(datasette):
    db = datasette.get_database(DB)
    rows = [list(r) for r in (await db.execute(SQL)).rows]
    news = {}
    for uid, title, url, pub in (await db.execute(
            "select uid, title, url, published from company_news "
            "where uid in (select uid from shortlist) order by published desc")).rows:
        news.setdefault(uid, []).append((title, url, pub))
    return rows, news


def _run_job():
    JOB.update(running=True, log=[])
    try:
        company_enrich.run(progress=lambda m: JOB["log"].append(m))
    except Exception as e:
        JOB["log"].append(f"stopped: {type(e).__name__}: {e}")
    finally:
        JOB["running"] = False


async def shortlist_page(datasette, request):
    rows, news = await _load(datasette)
    todo = sum(1 for r in rows if not r[14])
    out = [f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Shortlist</title>
<style>{STYLE}
.card{{background:#fff;border-radius:8px;box-shadow:0 1px 3px #0001;padding:14px 18px;margin:12px 0}}
.card h3{{margin:0 0 4px}}.card .grid{{display:grid;grid-template-columns:130px 1fr;gap:3px 12px;font-size:14px}}
.card .k{{color:#8a93a3}}.research{{margin-top:10px;padding-top:8px;border-top:1px solid #eef0f3;font-size:14px}}
.research button{{font-size:13px;padding:4px 10px}}.rm{{float:right;background:#fff;color:#b42318;border-color:#e4b4ae;font-size:13px;padding:4px 10px}}
header a{{color:#fff;font-size:15px;margin-left:18px}}
</style>{'<meta http-equiv="refresh" content="5">' if JOB["running"] or RESEARCH else ''}</head><body>
<header>Shortlist ({len(rows)}) <a href="/search">&larr; back to search</a></header><main>"""]
    if JOB["running"]:
        out.append(f'<p class="info"><b>Collecting data…</b> (page refreshes by itself)<br>'
                   + "<br>".join(_e(m) for m in JOB["log"][-8:]) + "</p>")
    else:
        btn = (f'<button onclick="fetch(\'/shortlist/enrich\',{{method:\'POST\'}})'
               f'.then(()=>location.reload())">Collect data for {todo} new</button>'
               if todo else '<span class="muted">All companies have their data.</span>')
        out.append(f'<p class="info">{btn} &nbsp; <a class="btn" href="/shortlist.xlsx">'
                   f'Download Excel</a> &nbsp; <span class="muted">Each new company costs one '
                   f'web search (Tavily) and one short Claude call; nothing is fetched twice.'
                   f'</span></p>')
        if JOB["log"]:
            out.append('<p class="info muted">Last run: ' + _e(JOB["log"][-1]) + "</p>")
    if not rows:
        out.append('<p class="info">Empty. Tick companies on the <a href="/search">search page'
                   '</a>.</p>')
    for (uid, name, town, cant, web, emails, phones, people, summ, prod, cust, sig, size,
         added, enriched, note, purpose, researched, _report) in rows:
        items = [("Website", f'<a href="{_e(web)}" target="_blank">{_e(web)}</a>' if web else ""),
                 ("E-mail", _e((emails or "").replace(" | ", ", "))),
                 ("Phone", _e((phones or "").replace(" | ", ", "))),
                 ("Summary", _e(summ)), ("Products", _e(prod)), ("Customers", _e(cust)),
                 ("Signals", f"<b>{_e(sig)}</b>" if sig else ""), ("Size", _e(size)),
                 ("People", _e(people))]
        if not summ:
            items.append(("Register purpose", _e(purpose)))
        news_html = "".join(f'<li><a href="{_e(u)}" target="_blank">{_e(t or u)}</a> '
                            f'<span class="muted">{_e((p or "")[:16])}</span></li>'
                            for t, u, p in news.get(uid, []))
        if news_html:
            items.append(("News / web", f"<ul style='margin:0;padding-left:18px'>{news_html}</ul>"))
        status = (f"enriched {enriched} ({_e(note)})" if enriched
                  else "<b>not enriched yet</b>")
        out.append(
            f'<div class="card"><button class="rm" onclick="fetch(\'/shortlist/toggle\','
            f'{{method:\'POST\',headers:{{\'content-type\':\'application/x-www-form-urlencoded\'}},'
            f'body:\'uid={uid}&on=0\'}}).then(()=>location.reload())">remove</button>'
            f'<h3>{_e(name)}</h3><div class="muted">{_fmt_uid(uid)} · {_e(town)} ({_e(cant)}) · '
            f'added {added} · {status}</div><div class="grid" style="margin-top:8px">'
            + "".join(f'<div class="k">{k}</div><div>{v}</div>' for k, v in items if v)
            + "</div>" + _research_line(uid, researched) + "</div>")
    out.append("</main></body></html>")
    return Response.html("".join(out))


def _research_button(uid, label, refresh=0):
    return (f'<button onclick="fetch(\'/shortlist/research\',{{method:\'POST\','
            f'headers:{{\'content-type\':\'application/x-www-form-urlencoded\'}},'
            f'body:\'uid={uid}&refresh={refresh}\'}}).then(()=>location.reload())">'
            f'{label}</button>')


def _research_line(uid, researched):
    if uid in RESEARCH:
        return f'<div class="research"><b>Deep research running…</b> {_e(RESEARCH[uid])}</div>'
    if researched:
        return (f'<div class="research"><a class="btn" href="/shortlist/research/{uid}">'
                f'Open research report</a> <span class="muted">{_e(researched)}</span> &nbsp; '
                + _research_button(uid, "redo (costs again)", 1) + "</div>")
    if uid in RESEARCH_RESULT:
        return (f'<div class="research">{_research_button(uid, "Deep research")} '
                f'<b>Last try: {_e(RESEARCH_RESULT[uid])}</b></div>')
    return (f'<div class="research">{_research_button(uid, "Deep research")} <span class="muted">'
            f'web, website, registry history and news, written up by Claude Sonnet '
            f'(about 0.10-0.20 USD)</span></div>')


def _run_research(uid, refresh):
    def progress(m):
        RESEARCH[uid] = m
    try:
        RESEARCH[uid] = "waiting…"
        RESEARCH_RESULT[uid] = company_research.research(uid, refresh=refresh,
                                                         progress=progress)
    except BaseException as e:  # noqa: BLE001  (sys.exit from a missing company too)
        RESEARCH_RESULT[uid] = f"stopped: {type(e).__name__}: {e}"
        print(f"[research] {uid}: {type(e).__name__}: {e}", file=sys.stderr)
    finally:
        RESEARCH.pop(uid, None)


async def research_start(datasette, request):
    form = dict((await request.post_vars()))
    uid = (form.get("uid") or "").strip()
    if not re.fullmatch(r"CHE\d{9}", uid):
        return Response.json({"error": "bad uid"}, status=400)
    if uid not in RESEARCH:
        RESEARCH[uid] = "waiting…"
        RESEARCH_POOL.submit(_run_research, uid, form.get("refresh") == "1")
        await asyncio.sleep(0.2)
    return Response.json({"started": True})


def _inline(text):
    t = _e(text)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
               lambda m: f'<a href="{m[2]}" target="_blank">{m[1]}</a>', t)
    t = re.sub(r"\[S(\d+)\]", r'<a class="src" href="#S\1">[S\1]</a>', t)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)


def markdown_html(md):
    """Small Markdown renderer: headings, bullet lists, bold, links, [S1] source anchors."""
    out, in_list = [], False
    for line in md.splitlines():
        m = re.match(r"\s*[-*]\s+(.*)", line)
        if m:
            if not in_list:
                out.append("<ul>")
                in_list = True
            item = m[1]
            sid = re.match(r"\[S(\d+)\]", item)
            out.append(f'<li{" id=S" + sid[1] if sid else ""}>{_inline(item)}</li>')
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        h = re.match(r"(#{1,4})\s+(.*)", line)
        if h:
            n = len(h[1])
            out.append(f"<h{n}>{_inline(h[2])}</h{n}>")
        elif line.strip():
            out.append(f"<p>{_inline(line)}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


async def research_page(datasette, request):
    uid = request.url_vars["uid"]
    db = datasette.get_database(DB)
    row = (await db.execute("select report_md, file_path, note, model from company_research "
                            "where uid = ?", [uid])).first()
    if not row:
        return Response.html("No report yet. <a href='/shortlist'>Back</a>", status=404)
    report, path, note, model = row
    if request.url_vars.get("md"):
        return Response(report, content_type="text/markdown; charset=utf-8", headers={
            "content-disposition": f'attachment; filename="{uid}.md"'})
    return Response.html(f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>Research {uid}</title><style>{STYLE}
main{{max-width:900px;line-height:1.5}}h1{{margin-bottom:0}}h2{{margin-top:26px;border-bottom:1px solid #e3e6eb;padding-bottom:4px}}
a.src{{font-size:12px;text-decoration:none}}li:target{{background:#fff6d6}}
header a{{color:#fff;font-size:15px;margin-left:18px}}</style></head><body>
<header>Research report <a href="/shortlist">&larr; back to shortlist</a>
<a href="/shortlist/research/{uid}.md">Download .md</a></header><main>
{markdown_html(report)}
<p class="muted" style="margin-top:30px">{_e(model)} · {_e(note)}<br>File: {_e(path)}</p>
</main></body></html>""")


async def toggle(datasette, request):
    form = dict((await request.post_vars()))
    uid = (form.get("uid") or "").strip()
    if not (uid.startswith("CHE") and len(uid) == 12 and uid[3:].isdigit()):
        return Response.json({"error": "bad uid"}, status=400)
    db = datasette.get_database(DB)
    if form.get("on") == "1":
        await db.execute_write("insert or ignore into shortlist (uid, added_on) "
                               "values (?, date('now'))", [uid])
    else:
        await db.execute_write("delete from shortlist where uid = ?", [uid])
    count = (await db.execute("select count(*) from shortlist")).first()[0]
    return Response.json({"ok": True, "count": count})


async def enrich(datasette, request):
    if not JOB["running"]:
        threading.Thread(target=_run_job, daemon=True).start()
        await asyncio.sleep(0.2)
    return Response.json({"started": True})


async def shortlist_xlsx(datasette, request):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    rows, news = await _load(datasette)
    wb = Workbook()
    ws = wb.active
    ws.title = "Shortlist"
    ws.append(COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        links = "\n".join(f"{t} - {u}" for t, u, _ in news.get(r[0], []))
        vals = [x if x is not None else "" for x in r[1:]]
        vals[-1] = vals[-1][:32000]          # Excel cell limit
        ws.append([_fmt_uid(r[0])] + vals + [links])
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), content_type=(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        headers={"content-disposition": 'attachment; filename="shortlist.xlsx"'})


@hookimpl
def register_routes():
    return [(r"^/shortlist$", shortlist_page), (r"^/shortlist/toggle$", toggle),
            (r"^/shortlist/enrich$", enrich), (r"^/shortlist\.xlsx$", shortlist_xlsx),
            (r"^/shortlist/research$", research_start),
            (r"^/shortlist/research/(?P<uid>CHE\d{9})(?P<md>\.md)?$", research_page)]


@hookimpl
def skip_csrf(scope):
    # local-only app: let the page's own buttons POST without a CSRF token
    return scope.get("path", "").startswith("/shortlist")
