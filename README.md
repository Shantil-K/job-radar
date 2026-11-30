# Job Radar

A daily-updated board of fresher / entry-level tech jobs in India.

- **Job sites**: `scraper/scrape.py` uses [JobSpy](https://github.com/speedyapply/JobSpy) to search LinkedIn, Indeed, Glassdoor and Naukri.
- **Company career sites**: `scraper/discover.py` takes the company lists (~28,000 Workday, Greenhouse, Lever and Ashby boards) from [feashliaa/job-board-aggregator](https://github.com/feashliaa/job-board-aggregator) (MIT), checks each one for jobs in India, and saves the hits to `scraper/india_companies.json`. The daily scrape then reads every India role from those companies. Walmart plus any companies you add in `config.py` are always included.
- **Govt / PSU notices**: `scraper/govt.py` reads the recruitment pages of AAI, ISRO, BEL, HAL, DRDO, BHEL, NTPC, ONGC and SEBI into `docs/govt.json` (own tab in the UI). Add another organisation by writing a `fetch_<org>()` function and adding it to `SOURCES`.
- **Cloudflare Worker** (`worker/`): DRDO, BHEL, NTPC and ONGC refuse connections from GitHub's US servers, so the daily run fetches them through a small free Worker placed near Mumbai (`placement.region = aws:ap-south-1`). It only fetches those four sites and requires a token. GitHub secrets `FETCH_URL` and `FETCH_TOKEN` connect it; redeploy with `python worker/deploy.py` (uses your `cf auth login`, token in the git-ignored `worker/.secrets.env`).
- **Filtering**: non-tech and senior roles are dropped, and so is any job whose minimum experience is 1+ year (from Naukri's range, LinkedIn's seniority level, or "N years of experience" in the description). The rest are tagged *0 yrs OK* (explicitly accepts freshers / 0 years) or *Experience not mentioned*.
- **Salary**: read from structured fields (Naukri/Indeed) or phrases like "₹4–6 LPA", "Rs 25,000 per month" in the posting, normalised to annual INR so the UI can sort by pay.
- **Automation**: GitHub Actions runs discovery weekly (Sunday 01:30 IST, `.github/workflows/discover.yml`) and the scrape daily (07:00 IST, `.github/workflows/daily.yml`), committing the results.
- **Location**: `scraper/geo.py` tags each job with cities from `docs/cities.json` (~115 Indian cities/areas with coordinates and spellings). The UI can filter by city, by distance from a typed place or PIN code (looked up on OpenStreetMap from the browser), or from the device's location; nothing about your location leaves your browser except that lookup.
- **UI**: `docs/index.html` is served by GitHub Pages. It has search, filters, "New since yesterday", and Save / Applied / Hide marks (stored in your browser).

## Change what it searches

Edit `scraper/config.py` (search terms, sites, skills to highlight, extra Workday companies), commit, push. To refresh right away: GitHub repo → **Actions** → **Daily job scrape** → **Run workflow**.

## Run locally

```sh
pip install -r scraper/requirements.txt
python scraper/discover.py --sample 200   # optional: quick India company list
python scraper/scrape.py
python -m http.server -d docs 8000   # open http://localhost:8000
```
