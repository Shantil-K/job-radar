# Job Radar

A daily-updated board of fresher / entry-level tech jobs in India.

- **Scraper**: `scraper/scrape.py` uses [JobSpy](https://github.com/speedyapply/JobSpy) to search LinkedIn, Indeed, Glassdoor and Naukri, plus company career sites on Workday (Walmart). Senior roles are filtered out.
- **Automation**: `.github/workflows/daily.yml` runs the scraper on GitHub Actions every day at 07:00 IST and commits `docs/jobs.json`.
- **UI**: `docs/index.html` is served by GitHub Pages. It has search, filters, "New since yesterday", and Save / Applied / Hide marks (stored in your browser).

## Change what it searches

Edit `scraper/config.py` (search terms, sites, skills to highlight, extra Workday companies), commit, push. To refresh right away: GitHub repo → **Actions** → **Daily job scrape** → **Run workflow**.

## Run locally

```sh
pip install -r scraper/requirements.txt
python scraper/scrape.py
python -m http.server -d docs 8000   # open http://localhost:8000
```
