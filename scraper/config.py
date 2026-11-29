"""Edit this file to change what the daily scraper looks for."""

# Search terms sent to every job site. Keep the list short: each term x site
# is one request, and job sites rate-limit aggressive scrapers.
SEARCH_TERMS = [
    "software engineer fresher",
    "graduate engineer trainee",
    "associate software engineer",
    "junior software developer",
    "python developer fresher",
    "machine learning intern",
    "embedded engineer fresher",
    "data analyst fresher",
]

SITES = ["indeed", "linkedin", "glassdoor", "naukri"]
LOCATION = "India"
COUNTRY_INDEED = "India"
RESULTS_PER_SEARCH = 25
HOURS_OLD = 72            # only fetch jobs posted in the last 3 days
KEEP_DAYS = 30            # drop jobs first seen more than this many days ago

# Skills from the CV. Jobs mentioning these get "match" chips in the UI.
MY_SKILLS = {
    "Python": r"\bpython\b",
    "Java": r"\bjava\b(?!script)",
    "JavaScript": r"\bjavascript\b|\bjs\b",
    "React": r"\breact",
    "SQL": r"\bsql\b|mysql|postgres",
    "HTML/CSS": r"\bhtml\b|\bcss\b",
    "Embedded C": r"embedded|microcontroller|\bfirmware\b",
    "Arduino/IoT": r"arduino|\biot\b|raspberry",
    "AI/ML": r"machine learning|\bml\b|\bai\b|deep learning|computer vision|\bocr\b",
    "AutoCAD": r"autocad",
}

# Companies whose career sites run on Workday. Copy the URL from the
# company's careers page: https://<tenant>.<wdN>.myworkdayjobs.com/<site>
# "facets" are the filters from the URL query string (optional).
WORKDAY = [
    {
        "company": "Walmart",
        "host": "walmart.wd504.myworkdayjobs.com",
        "tenant": "walmart",
        "site": "WalmartExternal",
        "facets": {
            "locationCountry": ["c4f78be1a8f14da0ab49ce1162348a5e"],  # India
            "jobFamilyGroup": [
                "e83ebdbd2a0a01e7e1477a8948e904c6",
                "e83ebdbd2a0a01af0185848948e94dc6",
            ],
        },
    },
    # Keyword searches across all Walmart India job families (catches grad/intern roles
    # filed outside tech). Titles must look like tech jobs to be kept.
    {"company": "Walmart", "host": "walmart.wd504.myworkdayjobs.com", "tenant": "walmart",
     "site": "WalmartExternal", "search": "intern",
     "facets": {"locationCountry": ["c4f78be1a8f14da0ab49ce1162348a5e"]}},
    {"company": "Walmart", "host": "walmart.wd504.myworkdayjobs.com", "tenant": "walmart",
     "site": "WalmartExternal", "search": "graduate",
     "facets": {"locationCountry": ["c4f78be1a8f14da0ab49ce1162348a5e"]}},
]
