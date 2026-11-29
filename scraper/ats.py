"""Fetchers for company career sites on Workday, Greenhouse, Lever and Ashby.

Each fetcher returns raw records: {title, company, location, url, posted, desc}
for India-based roles only. Company lists come from
https://github.com/feashliaa/job-board-aggregator (MIT), probed weekly by
discover.py to keep only companies that currently have jobs in India.
"""
import html
import re
import time
from datetime import datetime, timedelta, timezone

from curl_cffi import requests as cr  # installed with python-jobspy

INDIA_RE = re.compile(
    r"\bindia\b|bengaluru|bangalore|hyderabad|\bpune\b|mumbai|chennai|gurgaon|gurugram|noida|"
    r"new delhi|\bdelhi\b|kolkata|ahmedabad|\bkochi\b|jaipur|chandigarh|indore|coimbatore|"
    r"thiruvananthapuram|trivandrum|mysore|mysuru|vadodara|nagpur|bhubaneswar|visakhapatnam|"
    r"karnataka|maharashtra|tamil nadu|telangana|haryana|uttar pradesh|kerala|gujarat|west bengal",
    re.I,
)

# Workday sits behind Cloudflare, which answers plain python-requests (HTTP/1.1)
# with 429s after a handful of calls but serves a browser-like HTTP/2 client
# normally. curl_cffi with impersonate="chrome" provides that. No shared session,
# so no cookies are carried between companies.


def http(method, url, retries=4, **kw):
    """Request with polite retries on rate limits and server errors. Returns parsed JSON."""
    for attempt in range(retries + 1):
        try:
            r = cr.request(method, url, timeout=25, impersonate="chrome", **kw)
        except Exception:
            if attempt == retries:
                raise
            time.sleep(3 * (attempt + 1))
            continue
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            time.sleep(int(r.headers.get("Retry-After", 0) or 0) or 10 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()


def strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def pretty(slug):
    return re.sub(r"[-_]+", " ", slug).strip().title()


# ---------------------------------------------------------------- Workday

def _workday_api(tenant, shard, site):
    return f"https://{tenant}.{shard}.myworkdayjobs.com/wday/cxs/{tenant}/{site}"


def _find_india(facets, parent=None):
    """Find {facetParameter: [ids]} that selects India in a Workday facet tree."""
    for f in facets or []:
        param = f.get("facetParameter") or parent
        vals = f.get("values") or []
        if vals and "values" in vals[0]:  # nested group, e.g. locationMainGroup
            hit = _find_india(vals, param)
            if hit:
                return hit
            continue
        exact = [v for v in vals if (v.get("descriptor") or "").strip().lower() == "india"]
        if exact and param:
            return {param: [exact[0]["id"]]}, exact[0].get("count", 0)
    # No country facet: fall back to every location value that names an Indian place.
    for f in facets or []:
        vals = f.get("values") or []
        if vals and "values" in vals[0]:
            continue
        param = f.get("facetParameter") or ""
        if "location" in param.lower():
            hits = [v for v in vals if INDIA_RE.search(v.get("descriptor") or "")]
            if hits:
                return {param: [v["id"] for v in hits]}, sum(v.get("count", 0) for v in hits)
    return None


def workday_probe(entry):
    """entry 'tenant|shard|site' -> dict with India facet, or None."""
    tenant, shard, site = entry.split("|")
    data = http("POST", _workday_api(tenant, shard, site) + "/jobs", retries=1,
                json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""})
    hit = _find_india(data.get("facets"))
    if not hit:
        return None
    facets, count = hit
    return {"tenant": tenant, "shard": shard, "site": site, "facets": facets, "india_jobs": count}


POSTED_RE = re.compile(r"(\d+)\+? Days? Ago", re.I)


def _workday_posted(text, now):
    t = (text or "").lower()
    if "today" in t:
        return now.date().isoformat()
    if "yesterday" in t:
        return (now - timedelta(days=1)).date().isoformat()
    m = POSTED_RE.search(text or "")
    return (now - timedelta(days=int(m.group(1)))).date().isoformat() if m else None


def workday_jobs(c, want_detail, known_urls=(), search="", max_pages=15, company=None, max_details=60):
    """Page through a Workday site's India jobs.

    want_detail(title) decides whether a posting is worth fetching in full
    (only possibly-junior tech titles are). Postings already in known_urls
    are not fetched again.
    """
    now = datetime.now(timezone.utc)
    host = c.get("host") or f"{c['tenant']}.{c['shard']}.myworkdayjobs.com"
    api = f"https://{host}/wday/cxs/{c['tenant']}/{c['site']}"
    name = company or c.get("company") or pretty(c["tenant"])
    out, offset, total = [], 0, None
    for _ in range(max_pages):
        data = http("POST", f"{api}/jobs", json={
            "appliedFacets": c.get("facets", {}), "limit": 20, "offset": offset, "searchText": search})
        posts = data.get("jobPostings", [])
        if total is None:
            total = data.get("total", 0)  # only reported on the first page
        for p in posts:
            title = p.get("title", "")
            url = f"https://{host}/{c['site']}{p['externalPath']}"
            if not want_detail(title):
                continue
            desc = None
            if url not in known_urls and max_details > 0:
                max_details -= 1
                try:
                    time.sleep(0.7)
                    d = http("GET", api + p["externalPath"], retries=2)
                    desc = strip_html(d["jobPostingInfo"].get("jobDescription", ""))
                except Exception:
                    pass
            out.append({"title": title, "company": name, "location": p.get("locationsText"),
                        "url": url, "posted": _workday_posted(p.get("postedOn"), now), "desc": desc})
        offset += 20
        if not posts or offset >= total:
            break
        time.sleep(0.7)
    return out


# ---------------------------------------------------------------- Greenhouse

def greenhouse_jobs(slug, content=False):
    data = http("GET", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
                params={"content": "true"} if content else None, retries=1)
    out = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name") or ""
        if not INDIA_RE.search(loc):
            continue
        out.append({"title": j.get("title"), "company": j.get("company_name") or pretty(slug),
                    "location": loc, "url": j.get("absolute_url"),
                    "posted": (j.get("first_published") or j.get("updated_at") or "")[:10] or None,
                    "desc": strip_html(html.unescape(j.get("content") or "")) or None})
    return out


# ---------------------------------------------------------------- Lever

def lever_jobs(slug):
    data = http("GET", f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"}, retries=1)
    out = []
    for j in data if isinstance(data, list) else []:
        cat = j.get("categories") or {}
        locs = " / ".join(cat.get("allLocations") or [cat.get("location") or ""])
        if j.get("country") != "IN" and not INDIA_RE.search(locs):
            continue
        ts = j.get("createdAt")
        out.append({"title": j.get("text"), "company": pretty(slug), "location": locs or "India",
                    "url": j.get("hostedUrl"),
                    "posted": datetime.fromtimestamp(ts / 1000, timezone.utc).date().isoformat() if ts else None,
                    "desc": " ".join(filter(None, [j.get("openingPlain"), j.get("descriptionPlain"),
                                                   j.get("additionalPlain")])) or None})
    return out


# ---------------------------------------------------------------- Ashby

def ashby_jobs(slug):
    data = http("GET", f"https://api.ashbyhq.com/posting-api/job-board/{slug}", retries=1)
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""] + [s.get("location") or "" for s in j.get("secondaryLocations") or []]
        country = (((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or "")
        india = [l for l in locs if INDIA_RE.search(l)]
        if not india and country.lower() != "india":
            continue
        out.append({"title": j.get("title"), "company": pretty(slug),
                    "location": ", ".join(india) or j.get("location") or "India",
                    "url": j.get("jobUrl"), "posted": (j.get("publishedAt") or "")[:10] or None,
                    "desc": j.get("descriptionPlain")})
    return out


FETCHERS = {"greenhouse": lambda s: greenhouse_jobs(s, content=True),
            "lever": lever_jobs, "ashby": ashby_jobs}
PROBES = {"greenhouse": greenhouse_jobs, "lever": lever_jobs, "ashby": ashby_jobs}
