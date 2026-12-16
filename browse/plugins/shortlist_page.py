"""The shortlist: companies you ticked on /search, plus everything collected about them.

/shortlist           page with profile, contacts, people and news per company
/shortlist/toggle    POST uid=..&on=1|0   (the tick box on /search)
/shortlist/enrich    POST  -> starts company_enrich.run() in the background
/shortlist.xlsx      Excel download
"""
import asyncio
import io
import threading

from datasette import hookimpl
from datasette.utils.asgi import Response

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))   # so the sibling plugin file can be imported
import company_enrich  # noqa: E402
from search_page import DB, STYLE, _e  # noqa: E402

# state of the background enrichment (one run at a time)
JOB = {"running": False, "log": []}

SQL = """
select s.uid, c.name, c.locality, c.canton, k.website, k.emails, k.phones,
       (select group_concat(coalesce(p.last_name, p.org_name) || coalesce(' ' || p.first_names, '')
               || coalesce(' (' || p.role || ')', ''), '; ')
        from company_people_current p where p.uid = s.uid) as people,
       f.summary, f.products, f.customers, f.signals, f.size_hint,
       s.added_on, s.enriched_on, s.enrich_note, c.purpose
from shortlist s left join companies c on c.uid = s.uid
left join company_contacts k on k.uid = s.uid left join company_profile f on f.uid = s.uid
order by s.enriched_on is not null, s.added_on desc, c.name
"""
COLUMNS = ["UID", "Company", "Town", "Canton", "Website", "E-mails", "Phones", "People",
           "Summary", "Products", "Customers", "Signals", "Size", "Added", "Enriched", "Note",
           "Register purpose", "News"]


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
.card .k{{color:#8a93a3}}.rm{{float:right;background:#fff;color:#b42318;border-color:#e4b4ae;font-size:13px;padding:4px 10px}}
header a{{color:#fff;font-size:15px;margin-left:18px}}
</style>{'<meta http-equiv="refresh" content="5">' if JOB["running"] else ''}</head><body>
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
         added, enriched, note, purpose) in rows:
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
            + "</div></div>")
    out.append("</main></body></html>")
    return Response.html("".join(out))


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
        ws.append([_fmt_uid(r[0])] + [x if x is not None else "" for x in r[1:]] + [links])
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
            (r"^/shortlist/enrich$", enrich), (r"^/shortlist\.xlsx$", shortlist_xlsx)]


@hookimpl
def skip_csrf(scope):
    # local-only app: let the page's own buttons POST without a CSRF token
    return scope.get("path", "").startswith("/shortlist")
