"""Daily job scraper: JobSpy (Indeed/LinkedIn/Glassdoor/Naukri) + Workday career sites.

Writes docs/jobs.json, merging with the previous run so each job keeps the
date it was first seen. Senior roles are dropped; the rest are tagged
"fresher" (clearly entry-level) or "open" (no experience stated).
"""
import json
import math
import os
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
import geo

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


# ---------------------------------------------------------------- experience
# The user has 0 years of experience: keep a job only if it accepts 0 years
# ("fresher", "0-2 years", "0+ years"...). Anything whose minimum is 1+ years is dropped.

WORDNUM = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15}
NUM = r"(\d{1,2}|" + "|".join(WORDNUM) + r")"
# "2+ years of experience", "0-2 yrs exp", "1 to 3 years' relevant experience", "minimum of 2 years experience"
YEARS_BEFORE_RE = re.compile(NUM + r"\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*" + NUM + r"\s*\+?)?\s*(?:years?|yrs?)\b"
                             r"(?:['’]s?)?(?:\s+(?:of|in|working|relevant|hands[- ]on|professional|industry|"
                             r"total|overall|prior|proven|practical|work|related|the|software|development|"
                             r"experience\s+in)){0,4}\s+(?:experience|exp\b)", re.I)
# "Experience: 0-2 years", "experience of 2+ years", "Exp - 1 to 3 Yrs", "experience required: 3 years"
YEARS_AFTER_RE = re.compile(r"\b(?:experience|exp)\b\.?\s*(?:required|level|range)?\s*(?:of|:|-|–|\(|is|at least|min(?:imum)?\.?)?\s*"
                            r"(?:of\s+)?(?:at least\s+|min(?:imum)?\s+(?:of\s+)?)?" + NUM +
                            r"\s*\+?\s*(?:(?:-|–|to)\s*" + NUM + r"\s*\+?)?\s*(?:years?|yrs?)\b", re.I)


def _n(v):
    return None if v is None else (int(v) if v.isdigit() else WORDNUM[v.lower()])


def experience_req(desc, exp_range=None):
    """(min_years, max_years) the job asks for, or None if it doesn't say.

    Naukri-style ranges ("0-2 Yrs") are trusted as-is. In descriptions only
    figures tied to the word "experience" count, and anything over 15 years is
    ignored (that's usually the company bragging, not a requirement).
    """
    if exp_range:
        m = re.search(r"(\d{1,2})\s*(?:-|–|to)?\s*(\d{1,2})?", exp_range)
        if m:
            lo = int(m.group(1))
            return lo, int(m.group(2)) if m.group(2) else lo
    if not desc:
        return None
    # "Option 2: 3 years' experience" (Workday) is an alternative to a degree, not a requirement.
    text = re.sub(r"option\s*2\s*:[^.\n]*", " ", desc, flags=re.I)
    found = []
    for rx in (YEARS_BEFORE_RE, YEARS_AFTER_RE):
        for m in rx.finditer(text):
            lo, hi = _n(m.group(1)), _n(m.group(2))
            if lo is not None and lo <= 15:
                found.append((lo, hi if hi is not None and hi >= lo else lo))
    if not found:
        return None
    return min(f[0] for f in found), max(f[1] for f in found)


FRESHER_DESC_RE = re.compile(
    r"\bfreshers?\b|entry[- ]level|no (prior |work )?experience (is )?(required|needed)|new grad|recent graduates?|"
    r"campus (hiring|recruit)|20(25|26|27) (batch|pass[- ]?outs?|graduates)|batch (of )?20(25|26|27)", re.I)
JUNIOR_LEVELS = {"entry level", "internship"}
SENIOR_LEVELS = {"mid-senior level", "director", "executive"}


def classify(title, desc, exp_range, job_level=None):
    """Return (level, experience_text). level is 'fresher', 'open' or None (= drop)."""
    if SENIOR_RE.search(title or ""):
        return None, None
    lvl = (job_level or "").lower()
    if lvl in SENIOR_LEVELS:
        return None, None
    req = experience_req(desc, exp_range)
    if req and req[0] >= 1:
        return None, None  # asks for 1+ years
    if req:  # minimum is 0
        return "fresher", exp_range or ("Fresher" if req[1] == 0 else f"0–{req[1]} yrs")
    if FRESHER_RE.search(title or "") or lvl in JUNIOR_LEVELS or FRESHER_DESC_RE.search((desc or "")[:4000]):
        return "fresher", "Fresher" if lvl != "internship" else "Internship"
    return "open", None


# ---------------------------------------------------------------- salary
FX = {"INR": 1, "USD": 85, "EUR": 92, "GBP": 108}  # rough, only used for sorting
PER_YEAR = {"yearly": 1, "monthly": 12, "weekly": 52, "daily": 260, "hourly": 2080}
AMT = r"(\d+(?:\.\d+)?)"
LPA_RE = re.compile(r"(?:₹|rs\.?|inr)?\s*" + AMT + r"\s*(?:-|–|to)\s*(?:₹|rs\.?|inr)?\s*" + AMT +
                    r"\s*(?:lpa\b|l\.p\.a|lakhs?\b|lacs?\b|lakh per annum)", re.I)
LPA1_RE = re.compile(r"(?:ctc|salary|stipend|package|pay)[^.\n]{0,25}?(?:₹|rs\.?|inr)?\s*" + AMT +
                     r"\s*(?:lpa\b|l\.p\.a|lakhs?\b|lacs?\b)", re.I)
MONTH_RE = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]{4,8})(?:\s*/-)?(?:\s*(?:-|–|to)\s*(?:₹|rs\.?|inr)?\s*([\d,]{4,8}))?"
                      r"(?:\s*/-)?\s*(?:per month|/\s*month|p\.?\s?m\b|pm\b|monthly|a month)", re.I)
YEAR_RE = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]{6,10})(?:\s*/-)?(?:\s*(?:-|–|to)\s*(?:₹|rs\.?|inr)?\s*([\d,]{6,10}))?"
                     r"(?:\s*/-)?\s*(?:per annum|p\.?\s?a\b|pa\b|/\s*year|per year|annually|ctc)", re.I)


def _num(x):
    return float(x.replace(",", "")) if x else None


def pay_from_text(text):
    """Annual INR (lo, hi) from phrases like '₹4-6 LPA', 'Rs 25,000 per month', 'CTC 3.5 LPA'."""
    if not text:
        return None
    m = LPA_RE.search(text)
    if m:
        lo, hi = _num(m.group(1)), _num(m.group(2))
        return lo * 1e5, hi * 1e5
    m = LPA1_RE.search(text)
    if m:
        v = _num(m.group(1)) * 1e5
        return v, v
    m = MONTH_RE.search(text)
    if m:
        lo = _num(m.group(1)); hi = _num(m.group(2)) or lo
        return lo * 12, hi * 12
    m = YEAR_RE.search(text)
    if m:
        lo = _num(m.group(1)); hi = _num(m.group(2)) or lo
        return lo, hi
    return None


def pay_from_fields(lo, hi, currency, interval):
    """Annual INR (lo, hi) from JobSpy's structured salary fields."""
    try:
        lo, hi = float(lo) if lo else None, float(hi) if hi else None
    except ValueError:
        return None
    if not (lo or hi):
        return None
    mult = PER_YEAR.get((interval or "yearly").lower(), 1) * FX.get((currency or "INR").upper(), 0)
    if not mult:
        return None
    lo, hi = (lo or hi) * mult, (hi or lo) * mult
    return lo, hi


def pay_text(pay):
    lo, hi = pay
    if hi < 2.4e5 and lo >= 1e4:  # small amounts read better per month (stipends)
        f = lambda v: f"₹{v / 12 / 1000:.0f}k"
        return f"{f(lo)}–{f(hi)}/month" if round(lo) != round(hi) else f"{f(lo)}/month"
    f = lambda v: f"{v / 1e5:.1f}".rstrip("0").rstrip(".")
    return f"₹{f(lo)}–{f(hi)} LPA" if round(lo) != round(hi) else f"₹{f(lo)} LPA"


def sane(pay):
    return pay if pay and 3e4 <= pay[1] <= 2e7 and pay[0] <= pay[1] else None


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
             pay=None, remote=False, require_tech=True, job_level=None):
    if require_tech and not is_tech(title):
        return None
    level, exp_text = classify(title, desc, exp_range, job_level)
    if level is None:
        return None
    pay = sane(pay) or sane(pay_from_text(f"{title}. {desc or ''}"))
    return {
        "title": title,
        "company": company or "Unknown",
        "location": location or "India",
        "url": url,
        "source": source,
        "posted": posted,
        "level": level,
        "skills": skills_in(f"{title} {desc or ''}"),
        "experience": exp_text,
        "salary": pay_text(pay) if pay else None,
        "pay_min": round(pay[0]) if pay else None,
        "pay_max": round(pay[1]) if pay else None,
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
                    linkedin_fetch_description=True,  # needed to read experience + seniority level
                    verbose=0,
                )
            except Exception as e:  # one blocked site must not kill the run
                print(f"  ! {site} / {term}: {str(e)[:150]}", file=sys.stderr)
                continue
            n = 0
            for r in df.to_dict("records"):
                pay = pay_from_fields(clean(r.get("min_amount")), clean(r.get("max_amount")),
                                      clean(r.get("currency")), clean(r.get("interval")))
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
                    pay=pay,
                    remote=r.get("is_remote") is True,
                    job_level=clean(r.get("job_level")),
                )
                if j and j["title"] and j["url"]:
                    jobs.append(j)
                    n += 1
            print(f"  {site:9} {term!r}: {len(df)} found, {n} kept")
            time.sleep(8 if site == "linkedin" else 2)  # LinkedIn returns 429 if hit too fast
    return jobs


COMPANIES = Path(__file__).resolve().parent / "india_companies.json"
MAX_WORKDAY_DETAILS = 400  # full-description fetches per Workday site per run (needed to read experience)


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
    # REBUILD=1 starts from scratch, e.g. after changing the filtering rules.
    if OUT.exists() and os.environ.get("REBUILD") != "1":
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
            for f in ("snippet", "salary", "pay_min", "pay_max", "experience", "posted"):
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
        j["cities"] = geo.cities_in(j["location"])  # for the location filter / distance in the UI
    jobs.sort(key=lambda j: (j.get("posted") or j["first_seen"], j["first_seen"]), reverse=True)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"updated": NOW.isoformat(timespec="minutes"), "jobs": jobs},
                              ensure_ascii=False, indent=0))
    new = sum(1 for j in jobs if j["first_seen"] == today and j["id"] not in old)
    print(f"Saved {len(jobs)} jobs ({new} new today) -> {OUT}")


if __name__ == "__main__":
    main()
