"""Daily job scraper: JobSpy (Indeed/LinkedIn/Glassdoor/Naukri) + Workday career sites.

Writes docs/jobs.json, merging with the previous run so each job keeps the
date it was first seen. Senior roles are dropped; the rest are tagged
"fresher" (clearly entry-level) or "open" (no experience stated).
"""
import json
import math
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor, as_completed

from jobspy import scrape_jobs

import govt
import ats
import config

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "jobs.json"
NOW = datetime.now(timezone.utc)

FRESHER_RE = re.compile(
    r"fresher|intern\b|internship|trainee|graduate|\bgrad\b|junior|\bjr\.?\b|entry[- ]level|"
    r"apprentice|campus|class of 20(25|26|27)|final[- ]year students|20(25|26|27) batch|batch 20(25|26|27)|0\s*-\s*[12]\s*y|no (work )?experience|"
    r"\bassociate (software|engineer|developer)|\bengineer i\b|\bdeveloper i\b",
    re.I,
)
SENIOR_RE = re.compile(
    r"\bsenior\b|\bsr\.?\b|\blead\b|principal|\bstaff\b|manager|director|architect|\bhead\b|"
    r"\bvp\b|vice president|distinguished|\biii\b|\biv\b|specialist ii|expert",
    re.I,
)
# A title must look like a tech job to be kept (Naukri returns lots of sales/BPO noise).
TECH_RE = re.compile(
    r"software|developer|engineer|programmer|python|java|\bweb\b|front[- ]?end|back[- ]?end|full[- ]?stack|"
    r"\bdata\b|analyst|machine learning|\bml\b|\bai\b|artificial intelligence|deep learning|computer vision|"
    r"embedded|\biot\b|firmware|electronics|devops|cloud|\bqa\b|test(ing|er)?\b|automation|\bit\b|"
    r"technical support|network|system|cyber|security|database|\bsql\b|react|node|android|\bios\b|app\b|"
    r"\bsde\b|\bget\b|technology|tech\b|coding|program",
    re.I,
)
NOISE_RE = re.compile(r"sales|tele ?call|\bbpo\b|voice process|non[- ]voice|international process|"
                      r"customer (care|support executive)|accounts?\b|nurse|technician|machine operator|\biti\b|"
                      r"\bhr\b|recruit|marketing|telesales|back office|financ|reconciliation|\bca\b|audit", re.I)


def is_tech(title):
    return bool(TECH_RE.search(title or "")) and not NOISE_RE.search(title or "")


YEARS_RE = re.compile(r"(\d{1,2})\s*(?:\+|-\s*\d{1,2}|to\s*\d{1,2})?\s*(?:years?|yrs?)", re.I)


def years_list(text):
    """All 'N years' figures in text that look like experience requirements."""
    if not text:
        return None
    vals = []
    for m in YEARS_RE.finditer(text):
        ctx = text[max(0, m.start() - 60): m.end() + 60].lower()
        if "experience" in ctx or "exp" in ctx:
            vals.append(int(m.group(1)))
    return vals


def classify(title, desc, exp_range):
    """Return 'fresher', 'open' or 'senior'."""
    # Ignore "Option 2: N years' experience" lines: an alternative to a degree, not a requirement.
    desc_req = re.sub(r"option\s*2\s*:[^.\n]*", " ", desc or "", flags=re.I)
    yrs = years_list(exp_range or "") or years_list(desc_req)
    if SENIOR_RE.search(title or ""):
        return "senior"
    if yrs and min(yrs) >= 3:
        return "senior"
    if yrs and max(yrs) >= 2:
        return "open"  # mixed or 2+ years asked: show, but don't promise it's fresher-friendly
    if FRESHER_RE.search(title or "") or yrs:
        return "fresher"
    if FRESHER_RE.search((desc or "")[:3000]):
        return "fresher"
    return "open"


def skills_in(text):
    return [name for name, pat in config.MY_SKILLS.items() if re.search(pat, text or "", re.I)]


def clean(v):
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    s = str(v).strip()
    return s or None


def snippet(desc):
    if not desc:
        return None
    t = re.sub(r"[#*_`>\[\]\\]+", " ", desc)
    t = re.sub(r"\(http[^)]*\)", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:420] + ("…" if len(t) > 420 else "")


def make_job(source, title, company, location, url, posted, desc, exp_range=None,
             salary=None, remote=False, require_tech=True):
    if require_tech and not is_tech(title):
        return None
    level = classify(title, desc, exp_range)
    if level == "senior":
        return None
    return {
        "title": title,
        "company": company or "Unknown",
        "location": location or "India",
        "url": url,
        "source": source,
        "posted": posted,
        "level": level,
        "skills": skills_in(f"{title} {desc or ''}"),
        "experience": exp_range,
        "salary": salary,
        "remote": bool(remote),
        "snippet": snippet(desc),
    }


def run_jobspy():
    jobs = []
    for term in config.SEARCH_TERMS:
        for site in config.SITES:
            try:
                df = scrape_jobs(
                    site_name=[site],
                    search_term=term,
                    location=config.LOCATION,
                    country_indeed=config.COUNTRY_INDEED,
                    results_wanted=config.RESULTS_PER_SEARCH,
                    hours_old=config.HOURS_OLD,
                    verbose=0,
                )
            except Exception as e:  # one blocked site must not kill the run
                print(f"  ! {site} / {term}: {str(e)[:150]}", file=sys.stderr)
                continue
            n = 0
            for r in df.to_dict("records"):
                salary = None
                lo, hi, cur = clean(r.get("min_amount")), clean(r.get("max_amount")), clean(r.get("currency"))
                if lo or hi:
                    salary = f"{cur or ''} {lo or ''}{'–' + hi if hi else ''} {clean(r.get('interval')) or ''}".strip()
                posted = clean(r.get("date_posted"))
                j = make_job(
                    source=site,
                    title=clean(r.get("title")),
                    company=clean(r.get("company")),
                    location=clean(r.get("location")),
                    url=clean(r.get("job_url_direct")) or clean(r.get("job_url")),
                    posted=posted[:10] if posted else None,
                    desc=clean(r.get("description")),
                    exp_range=clean(r.get("experience_range")),
                    salary=salary,
                    remote=r.get("is_remote") is True,
                )
                if j and j["title"] and j["url"]:
                    jobs.append(j)
                    n += 1
            print(f"  {site:9} {term!r}: {len(df)} found, {n} kept")
            time.sleep(8 if site == "linkedin" else 2)  # LinkedIn returns 429 if hit too fast
    return jobs


COMPANIES = Path(__file__).resolve().parent / "india_companies.json"
MAX_WORKDAY_DETAILS = 60  # full-description fetches per Workday site per run


def wants_detail(title):
    return is_tech(title) and not SENIOR_RE.search(title or "")


def scrape_company(platform, c, known_urls):
    """Return (label, raw records) for one company career site."""
    if platform == "workday":
        def want(title):
            # Hand-picked keyword searches (e.g. Walmart "intern") also keep grad/intern titles.
            ok = wants_detail(title) or (c.get("search") and FRESHER_RE.search(title or "")
                                         and not SENIOR_RE.search(title or ""))
            return bool(ok)

        recs = ats.workday_jobs(c, want, known_urls=known_urls, search=c.get("search", ""),
                                company=c.get("company"), max_details=MAX_WORKDAY_DETAILS)
        label = f"{c.get('company') or c['tenant']}/{c['site']}{' ' + c['search'] if c.get('search') else ''}"
        return label, recs
    return c["slug"], ats.FETCHERS[platform](c["slug"])


def run_companies(known_urls):
    """Company career sites: hand-picked config.WORKDAY + everything discover.py found."""
    tasks = [("workday", c) for c in config.WORKDAY]
    if COMPANIES.exists():
        found = json.loads(COMPANIES.read_text())
        hand = {(c["tenant"], c["site"].lower()) for c in config.WORKDAY}
        tasks += [("workday", c) for c in found.get("workday", [])
                  if (c["tenant"], c["site"].lower()) not in hand]
        for platform in ("greenhouse", "lever", "ashby"):
            tasks += [(platform, c) for c in found.get(platform, [])]
    else:
        print("  (no india_companies.json yet: run scraper/discover.py)")

    jobs, stats = [], {}
    with ThreadPoolExecutor(10) as pool:
        futs = {pool.submit(scrape_company, p, c, known_urls): (p, c) for p, c in tasks}
        for f in as_completed(futs):
            platform, c = futs[f]
            try:
                label, recs = f.result()
            except Exception as e:
                print(f"  ! {platform} {c.get('slug') or c.get('tenant')}: {str(e)[:120]}", file=sys.stderr)
                continue
            kept = 0
            for r in recs:
                j = make_job(source="careers", title=r["title"], company=r["company"],
                             location=r["location"], url=r["url"], posted=r["posted"], desc=r["desc"],
                             require_tech=not (c.get("search") and FRESHER_RE.search(r["title"] or "")))
                if j and j["url"]:
                    j["platform"] = platform
                    jobs.append(j)
                    kept += 1
            s = stats.setdefault(platform, [0, 0, 0])
            s[0] += 1; s[1] += len(recs); s[2] += kept
    for platform, (n, seen, kept) in stats.items():
        print(f"  {platform:10} {n} companies, {seen} India roles checked, {kept} kept")
    return jobs


def key(j):
    norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
    return f"{norm(j['title'])}|{norm(j['company'])}"


def main():
    govt.main()  # AAI / ISRO / BEL / HAL notices -> docs/govt.json (Govt / PSU tab in the UI)
    old = {}
    if OUT.exists():
        for j in json.loads(OUT.read_text()).get("jobs", []):
            if is_tech(j["title"]) and not SENIOR_RE.search(j["title"]):
                for l in j.get("links", []):  # older runs labelled Walmart links "walmart"
                    if l["source"] == "walmart":
                        l["source"] = "careers"
                old[j["id"]] = j

    known_urls = {l["url"] for j in old.values() for l in j.get("links", [])}
    fresh = ([] if "--companies-only" in sys.argv else run_jobspy()) + run_companies(known_urls)
    today = NOW.date().isoformat()
    merged = dict(old)
    for j in fresh:
        k = key(j)
        if k in merged:
            prev = merged[k]
            links, urls = {}, set()
            for l in prev.get("links", []) + [{"source": j["source"], "url": j["url"]}]:
                if l["source"] not in links and l["url"] not in urls:
                    links[l["source"]] = l["url"]
                    urls.add(l["url"])
            prev["links"] = [{"source": s, "url": u} for s, u in links.items()]
            prev["skills"] = sorted(set(prev["skills"]) | set(j["skills"]))
            prev["last_seen"] = today
            # Re-classify with the latest rules; any source calling it fresher wins.
            # Without a description this run (not re-fetched), keep the earlier verdict.
            new_level = j["level"] if j["snippet"] else prev["level"]
            prev["level"] = "fresher" if "fresher" in (new_level, prev.get("_run_level")) else new_level
            prev["_run_level"] = prev["level"]
            for f in ("snippet", "salary", "experience", "posted"):
                prev[f] = prev.get(f) or j[f]
        else:
            j["id"] = k
            j["first_seen"] = today
            j["last_seen"] = today
            j["links"] = [{"source": j["source"], "url": j["url"]}]
            merged[k] = j

    cutoff = (NOW - timedelta(days=config.KEEP_DAYS)).date().isoformat()
    jobs = [j for j in merged.values() if j["first_seen"] >= cutoff]
    for j in jobs:
        j.pop("_run_level", None)
    jobs.sort(key=lambda j: (j.get("posted") or j["first_seen"], j["first_seen"]), reverse=True)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"updated": NOW.isoformat(timespec="minutes"), "jobs": jobs},
                              ensure_ascii=False, indent=0))
    new = sum(1 for j in jobs if j["first_seen"] == today and j["id"] not in old)
    print(f"Saved {len(jobs)} jobs ({new} new today) -> {OUT}")


if __name__ == "__main__":
    main()
