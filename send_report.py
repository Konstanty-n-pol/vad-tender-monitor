"""Email an ad-hoc markdown report (reports/*.md) through the same SMTP mailbox as the weekly digest.

Used by .github/workflows/send-report.yml: committing a new file under reports/ mails it once,
using the SMTP_* / DIGEST_TO repo secrets (credentials never need to exist locally).
Run: python send_report.py reports/2026-12-07-zefix-liquidation.md [...]
"""
import html
import re
import sys

import mailer


def _inline(text: str) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    return re.sub(r"(https?://\S+)", r'<a href="\1">\1</a>', text)


def md_to_html(md: str) -> str:
    """Minimal markdown: #/## headings, '- ' bullets, paragraphs, `code`, **bold**, bare links."""
    out, in_list = [], False
    for line in md.splitlines():
        s = line.strip()
        if s.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline(s[2:])}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if s.startswith("## "):
            out.append(f"<h3>{_inline(s[3:])}</h3>")
        elif s.startswith("# "):
            out.append(f"<h2>{_inline(s[2:])}</h2>")
        elif s:
            out.append(f"<p>{_inline(s)}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def main(paths):
    for path in paths:
        with open(path, encoding="utf-8") as f:
            md = f.read()
        title = next((l[2:].strip() for l in md.splitlines() if l.startswith("# ")), path)
        mailer.send_digest(md_to_html(md), has_content=True, subject_prefix=f"VAD Monitor — {title}")


if __name__ == "__main__":
    main(sys.argv[1:])
