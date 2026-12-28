"""Add job boards from a careers-page spreadsheet to boards.json, carefully.

For each company's careers page: one request to find the job-board link, robots.txt checked for the
API path the scanner will use, one small test request, then the board is added. Uses the scanner's
own get(): honest User-Agent, and any site that answers 429/503/403 is left alone for 24h+.

Run: python3 tools/add_boards.py ~/Documents/JobSearch/Career_Pages.xlsx [--dry-run]
"""
import json
import os
import re
import sys
import time
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlparse

D = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, D)
import sources  # noqa: E402

BOARDS = os.path.join(D, "boards.json")
PAUSE = 1.0

PATTERNS = [
    ("workday", re.compile(r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)", re.I)),
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:-api)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=|v1/boards/)?([a-z0-9_-]+)", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([a-z0-9_.-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([a-z0-9_.%-]+)", re.I)),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)", re.I)),
    ("workable", re.compile(r"apply\.workable\.com/([a-z0-9_-]+)", re.I)),
    ("oracle", re.compile(r"https?://([a-z0-9.-]+\.oraclecloud\.com)/hcmUI/CandidateExperience/[a-z-]+/sites/([A-Za-z0-9_]+)", re.I)),
]
SKIP_SLUGS = {"embed", "jobs", "job", "search", "api", "v1", "en", "en-us", "careers", "wday", "login", "static", "js", "css", "favicon.ico", "robots.txt"}
_robots = {}


def allowed(url):
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            rp.parse(sources.get(base + "/robots.txt", timeout=15).splitlines())
        except Exception:
            rp.parse([])  # no robots.txt (or unreadable): allowed, per the standard
        _robots[base] = rp
    return _robots[base].can_fetch(sources.USER_AGENT, url)


def find(text):
    out = set()
    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            g = [x for x in m.groups()]
            if kind == "workday":
                if g[2].lower() in SKIP_SLUGS or g[2].lower().startswith(("wday", "job")):
                    continue
                out.add((kind, f"{g[0].lower()}.{g[1].lower()}/{g[2]}"))
            elif kind == "oracle":
                out.add((kind, f"{g[0].lower()}/{g[1]}"))
            elif g[0].lower() not in SKIP_SLUGS:
                out.add((kind, g[0] if kind == "smartrecruiters" else g[0].lower()))
    return out


def test(kind, b):
    """One small request through the scanner's own get(). Returns a reason string if the board is not usable."""
    if kind == "workday":
        url = sources.workday_urls(b)[0] + "/jobs"
        if not allowed(url):
            return "robots.txt disallows"
        d = json.loads(sources.get(url, json.dumps({"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}).encode(), {"Content-Type": "application/json"}))
        return None if "jobPostings" in d else "no job list"
    if kind == "oracle":
        host, site = b.split("/")
        url = f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&finder=" + quote(f"findReqs;siteNumber={site},limit=1", safe="=;,")
        if not allowed(url):
            return "robots.txt disallows"
        return None if "items" in json.loads(sources.get(url)) else "no job list"
    url = {"greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs", "lever": f"https://api.lever.co/v0/postings/{b}?mode=json&limit=1",
           "ashby": f"https://api.ashbyhq.com/posting-api/job-board/{b}", "smartrecruiters": f"https://api.smartrecruiters.com/v1/companies/{b}/postings?limit=1",
           "workable": f"https://apply.workable.com/api/v1/widget/accounts/{b}"}[kind]
    json.loads(sources.get(url))
    return None


def main(xlsx, dry):
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True)
    rows = []
    for ws in wb.worksheets[1:]:
        it = ws.iter_rows(values_only=True)
        h = list(next(it))
        for r in it:
            name, url, status = r[h.index(next(x for x in h if x.startswith("Company")))], r[h.index("Careers page")], r[h.index("Check status")]
            if url and status == "verified":
                rows.append((name, url))
    boards = json.load(open(BOARDS))
    have = {(k, (v if isinstance(v, str) else v.get("board", "")).lower()) for k, vs in boards.items() for v in vs}
    have_hosts = {k.split("@")[-1].lower() for k in boards.get("oracle", [])}
    have_hosts |= {h.lower() for h in re.findall(r'"([a-z0-9.-]+\.oraclecloud\.com)", "(CX_\w+)"', open(os.path.join(D, "bigco.py")).read()) for h in ["/".join(h)]}

    def look(row):
        name, url = row
        time.sleep(PAUSE)
        found = find(url)
        if not found:
            try:
                final, text = sources.get(url, timeout=20, final_url=True)
                found = find(final + " " + text[:600_000])
            except Exception as e:
                return name, url, set(), f"page: {str(e)[:60]}"
        return name, url, found, None

    with ThreadPoolExecutor(2) as ex:
        looked = list(ex.map(look, rows))
    added, skipped, notfound = [], [], []
    for name, url, found, err in looked:
        if err or not found:
            notfound.append((name, err or "no supported job-board link on the careers page"))
            continue
        for kind, b in sorted(found):
            if (kind, b.lower()) in have or (kind == "oracle" and (b.lower() in have_hosts or b.split("/")[0].lower() in {x.split("/")[0] for x in have_hosts})):
                continue
            time.sleep(PAUSE)
            try:
                why = test(kind, b)
            except Exception as e:
                why = str(e)[:80]
            if why:
                skipped.append((name, kind, b, why))
                continue
            entry = f"{name}@{b}" if kind == "oracle" else b
            boards.setdefault(kind, []).append(entry)
            have.add((kind, b.lower()))
            added.append((name, kind, b))
    if not dry and added:
        with open(BOARDS + ".tmp", "w") as f:
            json.dump(boards, f, indent=2)
        os.replace(BOARDS + ".tmp", BOARDS)
    report = dict(checked=len(rows), added=added, skipped=skipped, not_found=notfound)
    os.makedirs(os.path.join(D, "data"), exist_ok=True)
    with open(os.path.join(D, "data", "add_boards_report.json"), "w") as f:
        json.dump(report, f, indent=1)
    by = {}
    for _, k, _ in added:
        by[k] = by.get(k, 0) + 1
    print(f"checked {len(rows)} careers pages; added {len(added)} boards {by}; failed test {len(skipped)}; no supported board {len(notfound)}" + (" (dry run, nothing saved)" if dry else ""))


if __name__ == "__main__":
    main(os.path.expanduser(sys.argv[1]), "--dry-run" in sys.argv)
