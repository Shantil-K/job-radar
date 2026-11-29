"""Government / PSU recruitment notices -> docs/govt.json.

Sources: AAI, ISRO, BEL, HAL. Each source is fetched independently; if one
site is down (or blocks the runner), its notices from the previous run are kept.
To add an organisation, write a fetch_<org>() returning notice dicts and add it
to SOURCES.
"""
import html
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
from curl_cffi import requests as cr

OUT = Path(__file__).resolve().parent.parent / "docs" / "govt.json"
NOW = datetime.now(timezone.utc)

# Entry-level routes for an IT / electronics graduate.
RELEVANT_RE = re.compile(
    r"junior executive|apprentice|graduate|trainee|fresher|\bgate\b|information technology|"
    r"computer science|electronics|scientist\s*/\s*engineer|scientist/eng|engineer\s*['‘’]?sc|"
    r"technical assistant|project engineer|probationary engineer|engineer-i\b|trainee engineer",
    re.I,
)
NOT_RELEVANT_RE = re.compile(
    r"medical|nurs|doctor|physiotherap|x-ray|lab technician|pilot|advisor|consultant|\blaw\b|"
    r"official language|fire service|hindi|arbitrator|non-engineering|accounts\)|catering|driver",
    re.I,
)


def relevant(title):
    return bool(RELEVANT_RE.search(title)) and not NOT_RELEVANT_RE.search(title)


def text(s):
    s = s or ""
    for _ in range(3):  # some sites escape entities two or three times
        s = html.unescape(s)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()


def dmy(s):
    """First dd-mm-yyyy / dd.mm.yyyy / dd/mm/yyyy / dd-Mon-yyyy date in s -> yyyy-mm-dd."""
    m = re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", s or "")
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.search(r"\b(\d{1,2})[ -]([A-Za-z]{3})[a-z]*[ -,]*(\d{4})\b", s or "")
    if m:
        try:
            return datetime.strptime(f"{m.group(1)} {m.group(2)[:3].title()} {m.group(3)}", "%d %b %Y").date().isoformat()
        except ValueError:
            return None
    return None


def get(url, method="GET", plain=False, **kw):
    """plain=True uses python-requests (HAL's firewall rejects the browser-impersonating client)."""
    for attempt in range(3):
        try:
            if plain:
                r = requests.request(method, url, timeout=60, headers={"User-Agent": "Mozilla/5.0"}, **kw)
            else:
                r = cr.request(method, url, impersonate="chrome", timeout=60, **kw)
            r.raise_for_status()
            return r
        except Exception:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def notice(org, title, url, unit=None, posted=None, deadline=None, updated=None, links=None, posts=None):
    return {"org": org, "title": title, "url": url, "unit": unit, "posted": posted, "deadline": deadline,
            "updated": updated or posted, "posts": posts, "links": links or [], "relevant": relevant(title)}


# ------------------------------------------------------------------ AAI

def fetch_aai():
    base = "https://www.aai.aero/en/careers/recruitment"
    cols = {4: "Advertisement", 5: "Press note", 6: "Register", 7: "Syllabus", 8: "Admit card", 10: "Result"}
    cutoff = (NOW - timedelta(days=400)).date().isoformat()
    out = []
    for page in range(2):
        r = get(base, params={"order": "field_job_post_date", "sort": "desc", "page": page})
        table = re.search(r"<table.*?</table>", r.text, re.S)
        if not table:
            break
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table.group(0), re.S)[1:]:
            c = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
            if len(c) < 11:
                continue
            links = []
            for i, label in cols.items():
                for n, href in enumerate(re.findall(r'href="([^"]+)"', c[i])):
                    links.append({"label": label if n == 0 else ("Objection" if i == 6 else f"{label} {n + 1}"),
                                  "url": urljoin(base, html.unescape(href)), "updated": dmy(text(c[i]))})
            posted, updated = dmy(text(c[3])), dmy(text(c[9])) or dmy(text(c[3]))
            if (updated or "") < cutoff and (posted or "") < cutoff:
                continue
            main = next((l["url"] for l in links if l["label"] == "Advertisement"), base)
            out.append(notice("AAI", text(c[0]), main, unit=text(c[1]), posted=posted, updated=updated,
                              links=links, posts=text(c[2]) if text(c[2]) not in ("", "N/A") else None))
    return out


# ------------------------------------------------------------------ ISRO

def fetch_isro():
    """ISRO lists every centre's recruitment updates as links; group them by advertisement page."""
    base = "https://www.isro.gov.in/Careers.html"
    s = get(base).text
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S)
    groups = {}
    for href, inner in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', s, re.S):
        t = re.sub(r"\s*Read\s*More\s*$", "", text(inner), flags=re.I).strip(" -:")
        if len(t) < 25 or not re.search(r"advt|advertisement|recruit|post of|applications|selection|"
                                        r"interview|skill test|answer key|result|candidates", t, re.I):
            continue
        url = urljoin(base, html.unescape(href))
        groups.setdefault(url, []).append(t)
    out = []
    for url, texts in groups.items():
        unit = re.match(r"([A-Z]+?)_?Recruitment", url.rsplit("/", 1)[-1])
        title = texts[0]
        out.append(notice("ISRO", title, url, unit=unit.group(1) if unit else None,
                          posted=dmy(re.search(r"dated?[:\s]*([\d./-]+)", title, re.I).group(1))
                          if re.search(r"dated?[:\s]*[\d./-]+", title, re.I) else None,
                          links=[{"label": "Details", "url": url}]))
        out[-1]["updates"] = texts[1:4]
        out[-1]["relevant"] = relevant(" ".join(texts))
    return out


# ------------------------------------------------------------------ BEL

def fetch_bel():
    base = "https://bel-india.in/job-notifications/"
    # bel-india.in serves an incomplete certificate chain; this is a public read-only page.
    s = get(base, verify=False).text
    out = []
    for box in re.split(r'<div class="career-result-box">', s)[1:]:
        box = box[:15000]
        m = re.search(r"<h2>(.*?)</h2>", box, re.S)
        if not m:
            continue
        title = text(m.group(1))
        body = text(box)
        links = []
        for href, inner in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', box, re.S):
            raw = text(inner).lower()
            if "certificate" in raw or ("format" in raw and "application" not in raw):
                continue  # skip caste/EWS certificate templates
            label = ("Advertisement" if "advertisement" in raw else
                     "Pre-register" if "registration" in raw else
                     "Payment help" if "instruction" in raw or "manual" in raw else
                     "Pay fee" if "payment" in raw else
                     "Application form" if "form" in raw or "format" in raw else
                     "Apply" if "appl" in raw else None)
            if label:
                links.append({"label": label, "url": html.unescape(href)})
        loc = re.search(r"Location:\s*([^:]+?)\s*(?:Last Date|$)", body)
        deadline = re.search(r"Last Date[^:]*:\s*([\d./-]+)", body)
        main = next((l["url"] for l in links if l["url"].endswith(".pdf")), base)
        out.append(notice("BEL", title, main, unit=(loc.group(1).strip() or None) if loc else None,
                          deadline=dmy(deadline.group(1)) if deadline else None, links=links))
    return out


# ------------------------------------------------------------------ HAL

def fetch_hal():
    api = "https://hal-india.co.in/backend/wp-json/hal/v1"
    items = get(f"{api}/career", method="POST", plain=True).json().get("career") or []
    out = []
    for it in items:
        links = []
        try:
            d = get(f"{api}/career_detail", method="POST", plain=True, data={"id": it["id"]}).json()["career"][0]
            for n, f in enumerate((d.get("file") or {}).get("file") or []):
                links.append({"label": "Advertisement" if n == 0 else f"Document {n + 1}",
                              "url": f["filename"].replace("backend//", "backend/")})
            for f in (d.get("corrigendum_file") or {}).get("corrigendum_data") or []:
                if isinstance(f, dict) and f.get("filename"):
                    links.append({"label": "Corrigendum", "url": f["filename"]})
        except Exception:
            pass
        links.append({"label": "HAL careers", "url": "https://hal-india.co.in/career"})
        out.append(notice("HAL", text(it.get("title")), links[0]["url"], unit=text(it.get("division")),
                          posted=dmy(it.get("floated_date")), deadline=dmy(it.get("activeupto")), links=links))
        time.sleep(0.5)
    return out


SOURCES = {"AAI": fetch_aai, "ISRO": fetch_isro, "BEL": fetch_bel, "HAL": fetch_hal}


def main():
    import warnings
    warnings.filterwarnings("ignore")
    today = NOW.date().isoformat()
    prev = json.loads(OUT.read_text()) if OUT.exists() else {"notices": [], "orgs": {}}
    old = {(n["org"], n["title"]): n for n in prev.get("notices", [])}
    notices, orgs = [], {}
    for org, fn in SOURCES.items():
        try:
            got = fn()
            orgs[org] = {"ok": True, "count": len(got), "checked": today}
        except Exception as e:
            print(f"  ! {org}: {str(e)[:150]} (keeping previous notices)", file=sys.stderr)
            got = [n for n in prev.get("notices", []) if n["org"] == org]
            orgs[org] = {**prev.get("orgs", {}).get(org, {}), "ok": False, "count": len(got)}
        seen = set()
        for n in got:
            k = (n["org"], n["title"])
            if k in seen:
                continue
            seen.add(k)
            p = old.get(k)
            n["first_seen"] = p["first_seen"] if p else today
            sig = json.dumps([n.get("updated"), n.get("deadline"), n.get("updates"), len(n["links"])])
            n["sig"] = sig
            n["changed"] = today if not p or p.get("sig") != sig else p.get("changed", today)
            notices.append(n)
        print(f"  {org:5} {len(got)} notices ({sum(n['relevant'] for n in got)} relevant)")
    notices.sort(key=lambda n: (n["changed"], n.get("updated") or n.get("posted") or ""), reverse=True)
    OUT.write_text(json.dumps({"updated": NOW.isoformat(timespec="minutes"), "orgs": orgs, "notices": notices},
                              ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()
