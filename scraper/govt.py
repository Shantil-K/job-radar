"""Government / PSU recruitment notices -> docs/govt.json.

Sources: AAI, ISRO, BEL, HAL, DRDO, BHEL, NTPC, ONGC, SEBI. Each source is fetched independently; if one
site is down (or blocks the runner), its notices from the previous run are kept.
To add an organisation, write a fetch_<org>() returning notice dicts and add it
to SOURCES.
"""
import html
import json
import os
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
    r"engineer trainee|executive trainee|geologists and engineers|\be1 level|officer grade a|"
    r"junior research fellow|\bjrf\b|\bit stream|\bit[- ]executive|"
    r"computer science|electronics|scientist\s*/\s*engineer|scientist/eng|engineer\s*['‘’]?sc|"
    r"technical assistant|project engineer|probationary engineer|engineer-i\b|trainee engineer",
    re.I,
)
NOT_RELEVANT_RE = re.compile(
    r"medical|nurs|doctor|physiotherap|x-ray|lab technician|pilot|advisor|consultant|\blaw\b|"
    r"official language|fire service|hindi|arbitrator|non-engineering|accounts\)|catering|driver|"
    r"retired|pursuing|executive director|\bdirector\b|counsel+or|security coordinator|economist|\bceo\b|"
    r"revenue officials",
    re.I,
)


def relevant(title):
    if re.search(r"information technology|\bIT stream|computer science", title, re.I):
        return True  # multi-stream notices that include IT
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
    m = re.search(r"\b(\d{1,2})[ -]([A-Za-z]{3})[a-z]*[ ,-]*(\d{4})\b", s or "")
    if m:
        try:
            return datetime.strptime(f"{m.group(1)} {m.group(2)[:3].title()} {m.group(3)}", "%d %b %Y").date().isoformat()
        except ValueError:
            return None
    return None


# These sites refuse connections from GitHub's US servers. When the Cloudflare
# Worker in worker/ is configured (FETCH_URL + FETCH_TOKEN env vars, set as
# GitHub secrets), their pages are fetched through it from a Cloudflare data
# centre near Mumbai.
PROXY_HOSTS = {"www.drdo.gov.in", "drdo.gov.in", "careers.bhel.in", "careers.ntpc.co.in",
               "ongcindia.com", "www.ongcindia.com"}
FETCH_URL, FETCH_TOKEN = os.environ.get("FETCH_URL"), os.environ.get("FETCH_TOKEN")


def via_worker(url, params=None):
    from urllib.parse import urlencode, urlparse
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    if not (FETCH_URL and FETCH_TOKEN and urlparse(url).hostname in PROXY_HOSTS):
        return None
    r = requests.get(f"{FETCH_URL.rstrip('/')}/fetch", params={"url": url},
                     headers={"x-token": FETCH_TOKEN}, timeout=120)
    r.raise_for_status()
    return r


def get(url, method="GET", plain=False, **kw):
    """plain=True uses python-requests (HAL's firewall rejects the browser-impersonating client)."""
    if method == "GET" and FETCH_URL:
        try:
            r = via_worker(url, kw.get("params"))
            if r is not None:
                return r
        except Exception as e:
            print(f"  (worker fetch failed for {url}: {str(e)[:100]}; trying direct)", file=sys.stderr)
    for attempt in range(3):
        try:
            if plain:
                r = requests.request(method, url, timeout=60, headers={"User-Agent": "Mozilla/5.0"}, **kw)
            else:
                r = cr.request(method, url, impersonate="chrome", timeout=90, **kw)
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


# ------------------------------------------------------------------ DRDO

def fetch_drdo():
    base = "https://www.drdo.gov.in/drdo/en/offerings/vacancies"
    s = re.sub(r"<svg.*?</svg>", "", get(base).text, flags=re.S)  # inline icons bloat each card
    out = []
    for card in re.split(r'<li class="col-lg-4 col-md-6"', s)[1:]:
        t = re.search(r'class="vacanciess-title">(.*?)</div>', card, re.S)
        u = re.search(r'<a href="([^"]+/offerings/vacancies/[^"]+)"', card)
        if not t or not u:
            continue
        title, url = text(t.group(1)), html.unescape(u.group(1)).replace("http://", "https://")
        fields = {k: text(v) for k, v in re.findall(r'class="vacanciess-([a-z-]+)-content">(.*?)</div>', card, re.S)}
        advt = fields.get("advertisment-no")
        unit = re.match(r"([A-Z][A-Za-z&-]{1,12}(?:\s*\(?[A-Z]{2,}\)?)?,\s*[A-Z][A-Za-z ]+?)\s+(?:invites|is|has|-)", title)
        n = notice("DRDO", title, url, unit=unit.group(1) if unit else None,
                   posted=dmy(fields.get("date-publish", "")), deadline=dmy(fields.get("due-date", "")),
                   links=[{"label": "Details", "url": url}])
        if advt:
            n["posts"] = None
            n["advt"] = advt
        out.append(n)
    return out


# ------------------------------------------------------------------ BHEL

def fetch_bhel():
    base = "https://careers.bhel.in/index.jsp"
    s = re.sub(r"<!--.*?-->", "", get(base, verify=False).text, flags=re.S)  # old openings are commented out
    # Only the live sections: from "Regular Recruitment" down to "Why BHEL?" (archives come later).
    i = s.find("Regular Recruitment")
    j = s.find("Why BHEL", max(i, 0))
    s = s[i if i >= 0 else 0: j if j > i else len(s)]
    out = []
    for seg in s.split("arrow3.gif")[1:]:
        seg = seg[:8000].split("arrow3.gif")[0]
        m = re.search(r"<b>(.*?)</b>", seg, re.S)
        if not m:
            continue
        title = text(m.group(1))
        links = []
        for href, inner in re.findall(r'<a[^>]+href="?([^"\s>]+(?:[^">]*\.pdf)?)"?[^>]*>(.*?)</a>', seg, re.S):
            label = text(inner)
            if href == "#" or not label or label == title:
                continue
            links.append({"label": label[:45], "url": urljoin(base, html.unescape(href))})
        main = re.search(r'<a href="([^"#][^"]*)"\s*>\s*<b>', seg)
        url = urljoin(base, main.group(1)) if main else (links[0]["url"] if links else base)
        out.append(notice("BHEL", title, url, links=links[:8] or [{"label": "Details", "url": url}]))
    return out


# ------------------------------------------------------------------ NTPC

def fetch_ntpc():
    base = "https://careers.ntpc.co.in/recruitment/"
    s = get(base).text
    out = []
    for blk in re.split(r'<div class="job-post-info">', s)[1:]:
        blk = blk[:6000]
        m = re.search(r"<h5>(.*?)</h5>", blk, re.S)
        if not m:
            continue
        title = text(m.group(1))
        if re.match(r"Advt\.? No\.?\s*[\d/]+\s*-\s*(Open|Closed)", title, re.I):
            continue  # status rows duplicating the advertisement above them
        body = text(blk)
        advt = re.search(r"Advt\.? No\.?\s*(\d+/\d+)", body)
        links = []
        for href, inner in re.findall(r'<a href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S):
            href = re.sub(r"^chrome-extension://[^/]+/", "", html.unescape(href))
            label = text(inner)
            if "hindi" in label.lower():
                continue
            links.append({"label": ("Advertisement" if re.search(r"adv", label, re.I) else label)[:40],
                          "url": urljoin(base, href)})
        start = re.search(r"Start dt:\s*([\d-]+)", body)
        end = re.search(r"End dt:\s*([\d-]+)", body)
        posted = re.search(r"Posting date\s*:\s*([\d-]+)", body)
        iso = lambda m: m.group(1) if m and re.match(r"\d{4}-\d\d-\d\d", m.group(1)) else None
        when = iso(posted) or iso(start)
        if not when or when < (NOW - timedelta(days=120)).date().isoformat():
            continue  # the page keeps years of history; recent items only
        out.append(notice("NTPC", title, links[0]["url"] if links else base,
                          unit=f"Advt {advt.group(1)}" if advt else None,
                          posted=iso(posted) or iso(start), deadline=iso(end), links=links[:6]))
    return out


# ------------------------------------------------------------------ ONGC

def fetch_ongc():
    out = []
    cutoff = (NOW - timedelta(days=400)).date().isoformat()
    for page, unit in (("recruitment-notice", None), ("apprenticeship-opportunities", "Apprenticeship")):
        base = f"https://ongcindia.com/web/eng/career/{page}"
        s = get(base).text
        for item in re.findall(r'<li class="list-group-item">(.*?)</li>', s, re.S):
            m = re.search(r'<a[^>]+href="?([^"\s>]+)"?[^>]*>\s*<(?:p|span) class="list-group-title">(.*?)</(?:p|span)>', item, re.S)
            if not m:
                continue
            d = re.search(r'list-group-subtitle[^>]*>(.*?)</p>', item, re.S)
            posted = dmy(text(d.group(1))) if d else None
            if posted and posted < cutoff:
                continue
            url = urljoin(base, html.unescape(m.group(1)))
            out.append(notice("ONGC", text(m.group(2)), url, unit=unit, posted=posted,
                              links=[{"label": "Advertisement" if url.endswith(".pdf") or "/documents/" in url else "Details",
                                      "url": url}]))
    return out


# ------------------------------------------------------------------ SEBI

def fetch_sebi():
    base = "https://www.sebi.gov.in/sebiweb/about/AboutAction.do?doVacancies=yes"
    s = get(base).text
    cutoff = (NOW - timedelta(days=400)).date().isoformat()
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", s, re.S):
        m = re.search(r'<a[^>]+href="([^"]*careerdetail[^"]*)"[^>]*>(.*?)</a>', tr, re.S)
        if not m:
            continue
        posted = dmy(text(tr))
        if not posted or posted < cutoff:
            continue
        url = urljoin("https://www.sebi.gov.in/", html.unescape(m.group(1)))
        out.append(notice("SEBI", text(m.group(2)), url, posted=posted, links=[{"label": "Details", "url": url}]))
    return out


SOURCES = {"AAI": fetch_aai, "ISRO": fetch_isro, "BEL": fetch_bel, "HAL": fetch_hal, "DRDO": fetch_drdo,
           "BHEL": fetch_bhel, "NTPC": fetch_ntpc, "ONGC": fetch_ongc, "SEBI": fetch_sebi}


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
