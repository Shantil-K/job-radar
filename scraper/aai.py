"""Airports Authority of India recruitment notices -> docs/aai.json.

Reads the table at https://www.aai.aero/en/careers/recruitment (newest posts
first). If the site is unreachable the previous aai.json is kept.
"""
import html
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

from curl_cffi import requests as cr

BASE = "https://www.aai.aero/en/careers/recruitment"
OUT = Path(__file__).resolve().parent.parent / "docs" / "aai.json"
KEEP_DAYS = 400  # notices posted within roughly the last year
LINK_COLS = {4: "Advertisement", 5: "Press note", 6: "Register", 7: "Syllabus", 8: "Admit card", 10: "Result"}
# Entry-level routes for an IT/engineering graduate: JE via GATE, apprenticeships, freshers.
RELEVANT_RE = re.compile(r"junior executive|apprentice|graduate|trainee|fresher|\bgate\b|"
                         r"information technology|electronics", re.I)


def text(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s or ""))).strip()


def date(s):
    m = re.search(r"(\d{2})-(\d{2})-(\d{4})", s or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def fetch(pages=2):
    rows = []
    for page in range(pages):
        r = cr.get(BASE, params={"order": "field_job_post_date", "sort": "desc", "page": page},
                   impersonate="chrome", timeout=40)
        r.raise_for_status()
        table = re.search(r"<table.*?</table>", r.text, re.S)
        if not table:
            break
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table.group(0), re.S)[1:]:
            cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
            if len(cells) < 11:
                continue
            links = []
            for i, label in LINK_COLS.items():
                for n, href in enumerate(re.findall(r'href="([^"]+)"', cells[i])):
                    name = label if n == 0 else ("Objection" if i == 6 else f"{label} {n + 1}")
                    links.append({"label": name, "url": urljoin(BASE, html.unescape(href)),
                                  "updated": date(text(cells[i]))})
            title = text(cells[0])
            rows.append({
                "title": title,
                "department": text(cells[1]),
                "posts": text(cells[2]),
                "posted": date(text(cells[3])),
                "updated": date(text(cells[9])) or date(text(cells[3])),
                "relevant": bool(RELEVANT_RE.search(title)),
                "links": links,
            })
    return rows


def main():
    now = datetime.now(timezone.utc)
    old = {}
    if OUT.exists():
        old = {n["title"]: n for n in json.loads(OUT.read_text()).get("notices", [])}
    try:
        rows = fetch()
    except Exception as e:
        print(f"  ! AAI site unreachable, keeping previous list: {e}", file=sys.stderr)
        return
    cutoff = (now - timedelta(days=KEEP_DAYS)).date().isoformat()
    today = now.date().isoformat()
    notices = []
    for n in rows:
        if (n["updated"] or "") < cutoff and (n["posted"] or "") < cutoff:
            continue
        prev = old.get(n["title"])
        n["first_seen"] = prev["first_seen"] if prev else today
        # "changed" = AAI updated this notice (new result, admit card...) since we last looked.
        n["changed"] = today if not prev or prev.get("updated") != n["updated"] else prev.get("changed", today)
        notices.append(n)
    notices.sort(key=lambda n: n["updated"] or "", reverse=True)
    OUT.write_text(json.dumps({"updated": now.isoformat(timespec="minutes"), "source": BASE,
                               "notices": notices}, ensure_ascii=False, indent=0))
    print(f"  AAI: {len(notices)} recruitment notices ({sum(n['relevant'] for n in notices)} relevant)")


if __name__ == "__main__":
    main()
