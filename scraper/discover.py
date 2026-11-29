"""Weekly: find which companies currently hire in India.

Downloads the latest company lists from feashliaa/job-board-aggregator (MIT),
asks each company's career site once whether it has India jobs, and writes
scraper/india_companies.json for the daily scraper.

Usage: python scraper/discover.py [--sample N]   (N companies per platform, for testing)
"""
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import requests

import ats

LISTS = "https://raw.githubusercontent.com/feashliaa/job-board-aggregator/main/data/{}_companies.json"
OUT = Path(__file__).resolve().parent / "india_companies.json"
WORKERS = {"workday": 16, "greenhouse": 24, "lever": 24, "ashby": 24}


def probe_one(platform, entry):
    try:
        if platform == "workday":
            return ats.workday_probe(entry)
        jobs = ats.PROBES[platform](entry)
        return {"slug": entry, "india_jobs": len(jobs)} if jobs else None
    except Exception:
        return None  # dead board, moved company, rate limit: skip this week


def main():
    sample = int(sys.argv[sys.argv.index("--sample") + 1]) if "--sample" in sys.argv else None
    result = {"generated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
              "source": "https://github.com/feashliaa/job-board-aggregator"}
    for platform in ("greenhouse", "lever", "ashby", "workday"):
        entries = requests.get(LISTS.format(platform), timeout=60).json()
        entries = sorted(set(e.strip() for e in entries if isinstance(e, str) and e.strip()))
        if sample:
            random.seed(0)
            entries = random.sample(entries, min(sample, len(entries)))
        t0, found = time.time(), []
        with ThreadPoolExecutor(WORKERS[platform]) as pool:
            futs = [pool.submit(probe_one, platform, e) for e in entries]
            for i, f in enumerate(as_completed(futs), 1):
                r = f.result()
                if r:
                    found.append(r)
                if i % 1000 == 0:
                    print(f"  {platform}: {i}/{len(entries)} checked, {len(found)} with India jobs", flush=True)
        found.sort(key=lambda r: -r["india_jobs"])
        result[platform] = found
        print(f"{platform}: {len(found)}/{len(entries)} companies hire in India "
              f"({sum(r['india_jobs'] for r in found)} India jobs) in {time.time() - t0:.0f}s", flush=True)
    OUT.write_text(json.dumps(result, indent=1))
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
