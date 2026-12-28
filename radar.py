#!/usr/bin/env python3
"""Job Radar. usage: radar.py scan [--no-notify] | radar.py serve [port] | radar.py top [n]"""
import base64, csv, datetime as dt, fcntl, functools, hashlib, hmac, itertools, json, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

D = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, D)
import inbox, learn, outreach, scoring, sources  # noqa: E402

# Sources that carry the full job description; their row wins when the same job comes from several places.
FULL_TEXT_SOURCES = ("Greenhouse", "Ashby", "Lever", "Workday", "SmartRecruiters", "Workable", "Career sites")

DB = os.path.join(D, "radar.db")
BOARDS = os.path.join(D, "boards.json")
LOCK = os.path.join(D, ".scan.lock")
TRACKER = os.path.join(scoring.JOBSEARCH, "tracker.py")
RESUME = os.path.join(scoring.JOBSEARCH, "resume_A_v2.html")
# Tailored resumes live in data/output_dir when it names a folder (e.g. a Google Drive folder), else radar/output.
_OUT_CFG = os.path.join(D, "data", "output_dir")
OUTPUT = (open(_OUT_CFG).read().strip() if os.path.exists(_OUT_CFG) else "") or os.path.join(D, "output")
FILL_LOCK = os.path.join(D, ".fill.lock")
CLOSED_AFTER_DAYS = 3
PORT = 8765
MIN_HOURS_BETWEEN_SCANS = 6


NODE = os.path.expanduser("~/.local/node/bin/node")
PREPARING = {}
SUBMIT_CLICK = re.compile(r"""name:\s*/?['"]?submit[^)]*\)\s*\.click|\.submit\(\)""", re.I)


def db():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, company TEXT, title TEXT, location TEXT, url TEXT, sources TEXT,
      applicants INT, tags TEXT, text TEXT, eval TEXT, score REAL, first_seen TEXT, last_seen TEXT,
      state TEXT DEFAULT 'new', notified INT DEFAULT 0);
    CREATE TABLE IF NOT EXISTS scans(at TEXT, status TEXT, total INT, new INT);
    CREATE INDEX IF NOT EXISTS jobs_score ON jobs(score);
    CREATE TABLE IF NOT EXISTS study(id TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS study_quiz(id TEXT PRIMARY KEY, data TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS brand_notes(company TEXT PRIMARY KEY, wlb TEXT, note TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS referrals(company TEXT, role TEXT, at TEXT, PRIMARY KEY(company, role));
    CREATE TABLE IF NOT EXISTS referral_contacts(name TEXT PRIMARY KEY, company TEXT, phone TEXT, source TEXT, last_chat TEXT, last_msg TEXT, note TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS followups(company TEXT, role TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS outcomes(company TEXT, role TEXT, outcome TEXT, at TEXT, PRIMARY KEY(company, role));
    CREATE TABLE IF NOT EXISTS visa_checks(id TEXT PRIMARY KEY, at TEXT, result TEXT);
    CREATE TABLE IF NOT EXISTS apply_scores(company TEXT, role TEXT, score REAL, at TEXT, PRIMARY KEY(company, role));
    CREATE TABLE IF NOT EXISTS job_urls(id TEXT, url TEXT, host TEXT, first_seen TEXT, PRIMARY KEY(id, url));
    CREATE TABLE IF NOT EXISTS skips(job_id TEXT PRIMARY KEY, prev_status TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS posts(id TEXT PRIMARY KEY, url TEXT, author TEXT, headline TEXT, text TEXT, links TEXT, company TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS fill_issues(key TEXT PRIMARY KEY, company TEXT, role TEXT, url TEXT, kind TEXT, note TEXT, at TEXT, log TEXT);
    """)
    c.executescript(outreach.SCHEMA)
    c.executescript(learn.SCHEMA)
    outreach.migrate(c)
    inbox.migrate(c)
    if "raw" not in [r["name"] for r in c.execute("PRAGMA table_info(jobs)")]:
        c.execute("ALTER TABLE jobs ADD COLUMN raw TEXT")
    have = [r["name"] for r in c.execute("PRAGMA table_info(referrals)")]
    for col in ("person", "link", "status", "note"):
        if col not in have:
            c.execute(f"ALTER TABLE referrals ADD COLUMN {col} TEXT DEFAULT ''")
    return c


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def merge(raw):
    """Same job from several sources becomes one row: ATS text wins, Jobright adds competition signals."""
    by_ats, merged = {}, {}
    for j in sorted(raw, key=lambda x: 0 if x["source"] in FULL_TEXT_SOURCES else 1):
        key = (scoring.company_key(j["company"]), scoring.norm(re.sub(r"\(.*?\)", "", j["title"])))
        hit = by_ats.get(j.get("ats")) if j.get("ats") else None
        hit = hit or merged.get(key)
        if not hit:
            hit = dict(j, sources=[j["source"]], id="|".join(key))
            merged[key] = hit
        else:
            if j["source"] not in hit["sources"]:
                hit["sources"].append(j["source"])
            if j.get("location") and j["location"] not in (hit.get("location") or ""):
                hit["location"] = (hit.get("location", "") + "; " + j["location"]).strip("; ")[:80]
            if len(j.get("text") or "") > len(hit.get("text") or ""):
                hit["text"] = j["text"]
            for k in ("applicants", "tags", "skill", "seniority", "years", "salary", "jobright", "applied", "jobright_id", "simplify_id"):
                if j.get(k) not in (None, "", []) and hit.get(k) in (None, "", []):
                    hit[k] = j[k]
        if j.get("ats"):
            by_ats[j["ats"]] = hit
    return list(merged.values())


def add_alert_jobs(fetch=None):
    """Put the roles from job-alert emails into the list now, without a scan of any site. Only roles Radar doesn't
    have yet are added: a role it already reads from the company's own board keeps that fuller posting."""
    import alerts
    raw = [dict(j, source="LinkedIn alerts") for j in (fetch or alerts.linkedin)()]
    resume, tracker = scoring.text_of(RESUME), scoring.load_tracker()
    c, ts, new, known = db(), now(), 0, 0
    for j in merge(raw):
        if c.execute("SELECT 1 FROM jobs WHERE id=?", (j["id"],)).fetchone():
            known += 1
            continue
        e = scoring.evaluate(j, resume, tracker)
        c.execute("INSERT INTO jobs(id,company,title,location,url,sources,applicants,tags,text,eval,score,first_seen,last_seen,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (j["id"], j["company"], j["title"], j.get("location"), j["url"], json.dumps(j["sources"]), j.get("applicants"), json.dumps(j.get("tags") or []), "", json.dumps(e), e["score"], ts, ts, json.dumps(j)))
        c.execute("INSERT OR IGNORE INTO job_urls VALUES(?,?,?,?)", (j["id"], j["url"], urlparse(j["url"]).hostname, ts))
        new += 1
    c.commit()
    return dict(found=len(raw), added=new, already=known)


def notify(rows):
    if not rows:
        return
    head = f"{len(rows)} new high-chance opening{'s' if len(rows) > 1 else ''}"
    body = " · ".join(f"{r['company']}: {r['title']}" for r in rows[:3])[:220]
    script = f'display notification {json.dumps(body)} with title "Job Radar" subtitle {json.dumps(head)} sound name "Glass"'
    subprocess.run(["osascript", "-e", script], capture_output=True, timeout=20)


# ---- Health check: is every way of finding jobs still being read? -------------------------------------------------
# (group, name in the scan record, name shown, what it is)
HEALTH_SOURCES = (
    ("LinkedIn", "LinkedIn alerts", "LinkedIn job alerts", "Jobs in the alert emails LinkedIn sends you. Radar never opens LinkedIn itself."),
    ("Jobright", "Jobright", "Jobright account", "Recommendations from your Jobright account, kept to 5 searches a day."),
    ("GitHub lists", "SimplifyJobs", "SimplifyJobs list", "SimplifyJobs' public new-grad list on GitHub."),
    ("GitHub lists", "Jobright GitHub", "Jobright lists", "Jobright's public lists on GitHub."),
    ("Company career pages", "Career sites", "Big-company sites", "Google, Amazon, Apple, Meta and other big companies, read from their own sites."),
    ("Company career pages", "Greenhouse", "Greenhouse boards", "Companies whose job board runs on Greenhouse."),
    ("Company career pages", "Ashby", "Ashby boards", "Companies whose job board runs on Ashby."),
    ("Company career pages", "Lever", "Lever boards", "Companies whose job board runs on Lever."),
    ("Company career pages", "Workday", "Workday boards", "Companies whose job board runs on Workday."),
    ("Company career pages", "Oracle HCM", "Oracle boards", "Companies whose job board runs on Oracle."),
    ("Company career pages", "SmartRecruiters", "SmartRecruiters boards", "Companies whose job board runs on SmartRecruiters."),
    ("Company career pages", "Workable", "Workable boards", "Companies whose job board runs on Workable."),
    ("Company career pages", "Career pages", "Companies' own careers sites", "Other companies, read from their own careers site."),
    ("Other", "Hacker News", "Hacker News", "The monthly Who is hiring thread."),
    ("Other", "Adzuna", "Adzuna", "A job search service. It needs a free key."),
    ("Other", "JSearch", "JSearch", "A job search service on a small free plan, read every 3 days."),
)
HEALTH_STALE_HOURS = 30   # the scan runs once a day; older than this means a day was missed
HEALTH_PARTIAL = 0.8      # under this share of a source's boards read = "partly read"
HEALTH_LOW = 0.5          # under this share of the usual number of jobs = "fewer than usual"


def health_rows(scans):
    """scans: [{at, status}] newest first -> one row per source, judged on the newest scan against the ten before it."""
    if not scans:
        return []
    rec = lambda s, label: s["status"].get(label) if isinstance(s["status"].get(label), dict) else None
    rows = []
    for group, label, name, what in HEALTH_SOURCES:
        cur = rec(scans[0], label)
        past = sorted(rec(s, label)["jobs"] for s in scans[1:11] if rec(s, label) and rec(s, label).get("ok"))
        usual = past[len(past) // 2] if len(past) >= 3 else None
        last_good = next((s["at"] for s in scans if rec(s, label) and rec(s, label).get("ok") and rec(s, label).get("jobs")), None)
        row = dict(group=group, source=label, name=name, what=what, usual=usual, last_good=last_good, failed=[])
        if not cur:
            row.update(state="unknown", note="The last scan has no record of this source.")
            rows.append(row)
            continue
        jobs, err, failed, why = cur.get("jobs", 0), cur.get("error") or "", cur.get("failed") or [], cur.get("why") or {}
        read = cur.get("boards")
        total = read + len(failed) if read is not None else None
        row.update(jobs=jobs, read=read, total=total, failed=[dict(board=b, why=why.get(b, "")) for b in failed])
        if "Not set up" in err or "needs an API key" in err:
            state, note = "off", "Not set up."
        elif not cur.get("ok"):
            state, note = "down", err or "Nothing could be read."
        elif total and read < HEALTH_PARTIAL * total:
            state, note = "partial", f"{total - read} of {total} could not be read."
        elif usual and usual >= 10 and jobs < HEALTH_LOW * usual:
            state, note = "low", f"{jobs} jobs this scan, where about {usual} is usual."
        else:
            state, note = "good", (f"{len(failed)} of {total} could not be read." if failed and total else "")
        extra = []
        if cur.get("second_address"):
            extra.append(f"{cur['second_address']} read at Workday's second address.")
        if cur.get("refused_centres"):
            extra.append("Refusing at the usual address: " + ", ".join(c for c in cur["refused_centres"] if not c.endswith("@")) + ".")
        row.update(state=state, note=" ".join([note] + extra).strip())
        rows.append(row)
    return rows


def health():
    scans = [dict(at=r["at"], status=json.loads(r["status"]), total=r["total"], new=r["new"])
             for r in db().execute("SELECT at,status,total,new FROM scans ORDER BY at DESC LIMIT 11")]
    if not scans:
        return dict(rows=[], scan_at=None, scanning=scanning())
    age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(scans[0]["at"])).total_seconds() / 3600
    rows = health_rows(scans)
    for r in rows:
        extra = health_detail(r["source"])
        if extra:
            r["note"] = (r.get("note") + " " if r.get("note") else "") + extra["note"]
            if extra.get("partial") and r["state"] == "good":
                r["state"] = "partial"
    return dict(rows=rows, scan_at=scans[0]["at"], total=scans[0]["total"], new=scans[0]["new"], scanning=scanning(),
                age_hours=round(age), stale=age > HEALTH_STALE_HOURS, compared=len(scans) - 1)


JOBRIGHT_SEARCHES = 5  # what jobright_fetch.cjs sends on a full day


def jobright_account_note(data, age_hours, last=None):
    """What the last finished Jobright account fetch really got: a run that lost searches still reports jobs."""
    queries, failed = data.get("queries") or 0, data.get("failed") or 0
    if not queries:
        return None
    answered = queries - failed
    note = f"Last finished fetch: {answered} of {JOBRIGHT_SEARCHES} searches answered, {len(data.get('jobs') or [])} jobs, {round(age_hours)} hours ago."
    last = last or {}
    if last.get("state") in ("stopped", "restricted", "not_started") and last.get("why"):
        note += f" It ended early: {last['why']}."
    elif last.get("state") == "running":
        note += " Today's fetch is running now (about two hours)."
    return dict(note=note, partial=answered < JOBRIGHT_SEARCHES or age_hours > 36)


def thin_listing_note(total, link_only, no_text):
    """Listings that came with a Jobright link and no description are scored on the title alone."""
    if not total or not (link_only or no_text):
        return None
    return dict(note=f"Of {total} listings from the last scan, {link_only} have only a Jobright link and {no_text} have no job description, so those are scored on title, company and location alone.",
                partial=False)


def health_detail(source):
    try:
        if source == "Jobright":
            p = os.path.join(D, ".jobright.json")
            return jobright_account_note(json.load(open(p)), (time.time() - os.path.getmtime(p)) / 3600,
                                         sources.jobright_status(os.path.join(D, "data", "jobright_status.json")))
        if source == "Jobright GitHub":
            day = db().execute("SELECT max(last_seen) m FROM jobs WHERE sources LIKE '%Jobright GitHub%'").fetchone()["m"]
            if not day:
                return None
            q = "SELECT count(*) n, sum(url LIKE '%jobright.ai%') l, sum(length(coalesce(text,'')) < 300) t FROM jobs WHERE sources LIKE '%Jobright GitHub%' AND last_seen >= ?"
            r = db().execute(q, (day[:10],)).fetchone()
            return thin_listing_note(r["n"], r["l"] or 0, r["t"] or 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def hours_until_next_scan():
    row = db().execute("SELECT max(at) AS at FROM scans").fetchone()
    if not row["at"]:
        return 0
    age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(row["at"])).total_seconds() / 3600
    return max(0, MIN_HOURS_BETWEEN_SCANS - age)


AUTO_SCAN_SETTLE_SECONDS = 180
AUTO_SCAN_FROM_HOUR = 5  # the server's own daily scan never starts before 5 AM local time


def auto_scan_due(now, last_at, wait, busy):
    """Should the running server start today's scan by itself? Yes when it's past 5 AM local time, no scan has started
    today, the 6-hour gap since the last scan has passed and no scan is running. `now` is local time with a timezone;
    `last_at` is the last scan's start, or None. So opening the Mac in the morning is enough: no button, no schedule."""
    if busy or wait or now.hour < AUTO_SCAN_FROM_HOUR:
        return False
    return last_at is None or last_at.astimezone(now.tzinfo).date() < now.date()


def auto_scan_loop(sleep=time.sleep, every=300):
    """Checks every five minutes. A sleeping Mac runs nothing, so the first check after it wakes starts the scan."""
    while True:
        sleep(every)
        try:
            row = db().execute("SELECT max(at) AS at FROM scans").fetchone()
            last = dt.datetime.fromisoformat(row["at"]) if row["at"] else None
            if auto_scan_due(dt.datetime.now().astimezone(), last, hours_until_next_scan(), scanning()):
                # This check often runs seconds after the lid opens, before Wi-Fi is back: on 2026-12-12 that cost
                # 7 of 12 big-company sites (timeouts and resets). Give the network three minutes, then check again.
                sleep(AUTO_SCAN_SETTLE_SECONDS)
                if scanning() or hours_until_next_scan():
                    continue
                subprocess.Popen([sys.executable, os.path.abspath(__file__), "scan", "--no-notify", "--keep-awake"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                sleep(600)  # the scan writes its row when it ends; don't start a second one meanwhile
        except Exception as e:  # the checker must outlive a bad read
            print("auto scan check failed:", e, flush=True)


DAILY_SCAN_WAITS_UP_TO_HOURS = 1


def scan_start(wait, daily):
    """What a scan does when the last one was `wait` hours short of the 6-hour gap: 'go', 'skip', or seconds to wait.
    The daily scheduled scan waits out a short remainder (so a late scan the evening before doesn't cost the whole day);
    every other scan is skipped, and the gap between scans is never shortened."""
    if not wait:
        return "go"
    return wait * 3600 + 5 if daily and wait <= DAILY_SCAN_WAITS_UP_TO_HOURS else "skip"


def scan(send_notification=True):
    wait = hours_until_next_scan()
    start = "go" if "--force" in sys.argv else scan_start(wait, "--keep-awake" in sys.argv)
    if start == "skip":
        print(f"last scan was recent; next one allowed in {wait:.1f} hours")
        return
    if start != "go":
        print(f"last scan was recent; waiting {wait * 60:.0f} minutes for the 6-hour gap, then scanning")
        time.sleep(start)
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("scan already running")
        return
    boards = json.load(open(BOARDS))
    raw, status = sources.scan_all(boards)
    json.dump(boards, open(BOARDS, "w"), indent=0)
    resume, tracker = scoring.text_of(RESUME), scoring.load_tracker()
    jobs, ts, c, new = merge(raw), now(), db(), 0
    for j in jobs:
        e = scoring.evaluate(j, resume, tracker)
        old = c.execute("SELECT state,first_seen FROM jobs WHERE id=?", (j["id"],)).fetchone()
        new += old is None
        c.execute("""INSERT INTO jobs(id,company,title,location,url,sources,applicants,tags,text,eval,score,first_seen,last_seen,raw)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET company=excluded.company,title=excluded.title,
            location=excluded.location,url=excluded.url,sources=excluded.sources,applicants=excluded.applicants,tags=excluded.tags,
            text=excluded.text,eval=excluded.eval,score=excluded.score,last_seen=excluded.last_seen,raw=excluded.raw""",
            (j["id"], j["company"], j["title"], j.get("location"), j["url"], json.dumps(j["sources"]), j.get("applicants"), json.dumps(j.get("tags") or []), j.get("text") or "", json.dumps(e), e["score"], ts, ts, json.dumps({k: v for k, v in j.items() if k != "text"})))
        c.execute("INSERT OR IGNORE INTO job_urls VALUES(?,?,?,?)", (j["id"], j["url"], urlparse(j["url"]).hostname, ts))
    # Rows missing from this scan stay visible for a few days; rescore them so aging and rule changes reach them too.
    for r in c.execute("SELECT id,text,raw FROM jobs WHERE last_seen<>? AND raw IS NOT NULL", (ts,)).fetchall():
        e = scoring.evaluate(dict(json.loads(r["raw"]), text=r["text"]), resume, tracker)
        c.execute("UPDATE jobs SET eval=?,score=? WHERE id=?", (json.dumps(e), e["score"], r["id"]))
    c.execute("INSERT INTO scans VALUES(?,?,?,?)", (ts, json.dumps(status), len(jobs), new))
    c.commit()
    first_scan = c.execute("SELECT count(*) FROM scans").fetchone()[0] == 1
    picks = [r for r in visible(c) if r["bucket"] == "now" and not r["notified"] and r["state"] == "new"]
    c.executemany("UPDATE jobs SET notified=1 WHERE id=?", [(r["id"],) for r in picks])
    c.commit()
    if send_notification and not first_scan:
        notify(picks)
    print(f"{len(jobs)} roles, {new} new, {len(picks)} top picks; sources: " + ", ".join(f"{k}={v['jobs']}" + ("" if v["ok"] else " FAILED") for k, v in status.items() if k[0] != "_"))


FILLED_STATUSES = ("FILLED - TAB OPEN", "NEEDS YOU")
APPLIED_STATUSES = ("SUBMITTED", "SUBMITTED?", "LIKELY SUBMITTED")


def visible(c):
    rows = scoring.tracker_rows()
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=CLOSED_AFTER_DAYS)).isoformat()
    out, reposts = [], reposted(c)
    skipped = dict(c.execute("SELECT job_id, at FROM skips").fetchall())
    issues = {r["key"]: dict(kind=r["kind"], note=r["note"], at=r["at"]) for r in c.execute("SELECT key,kind,note,at FROM fill_issues")}
    for r in c.execute("SELECT id,company,title,location,url,sources,applicants,tags,eval,score,first_seen,last_seen,state,notified,json_extract(raw,'$.jobright_id') AS jobright_id,json_extract(raw,'$.simplify_id') AS simplify_id FROM jobs WHERE last_seen>=? AND state<>'closed' ORDER BY score DESC", (cutoff,)):
        d = dict(r)
        d["reposted"] = reposts.get(d["id"], 0)
        d["skipped_at"] = skipped.get(d["id"])
        d["issue"] = issues.get(d["id"])
        d.update(eval=json.loads(d["eval"]), sources=json.loads(d["sources"]), tags=json.loads(d["tags"]))
        e = d["eval"]
        row = scoring.tracker_row(d["company"], d["title"], rows)
        status = row["status"] if row else ""
        d["tracker_i"] = row["i"] if row else None
        d["prepared"] = os.path.exists(prep_paths(d)[2])
        d["fill_kind"] = (fill_target_for(d, resolve=False) or (None,))[0]
        d["fillable"] = bool(d["fill_kind"])
        d["bucket"] = "filled" if status in FILLED_STATUSES else "applied" if status in APPLIED_STATUSES or e["applied"] or d["state"] == "applied" else "skipped" if status == "SKIPPED" else "blocked" if e["block"] else "now" if d["score"] >= scoring.APPLY_NOW and e["parts"]["timing"] >= 45 and e["parts"]["fit"] >= 70 and e["parts"]["level"] >= 60 and not e["thin_jd"] else "strong" if d["score"] >= scoring.STRONG else "other"
        out.append(d)
    return out


REPOST_MIN_DAYS = 7


def reposted(c):
    """Times each role came back under a new URL on the same site, a week or more after an earlier listing.
    URLs first seen in one scan are parallel openings, not reposts (rule from career-ops' detect-reposts)."""
    out = {}
    rows = c.execute("SELECT id,host,first_seen FROM job_urls WHERE id IN (SELECT id FROM job_urls GROUP BY id HAVING count(*)>1) ORDER BY first_seen").fetchall()
    for (jid, host), grp in itertools.groupby(sorted(rows, key=lambda r: (r["id"], r["host"] or "", r["first_seen"])), key=lambda r: (r["id"], r["host"])):
        seen = [dt.datetime.fromisoformat(r["first_seen"]) for r in grp]
        n = sum((b - a).days >= REPOST_MIN_DAYS for a, b in zip(seen, seen[1:]))
        if n:
            out[jid] = out.get(jid, 0) + n
    return out


# Closure wording on posting pages, the English part of career-ops' liveness-core patterns.
CLOSED_TEXT = re.compile(
    r"job (is )?no longer available|job.{0,40}no longer open|this job has expired|job posting has expired"
    r"|no longer accepting applications|this (position|role|job) (is )?no longer|this (job|role|position)( listing)? is closed\b(?!-)"
    r"|job (listing )?not found|the page you are looking for doesn.t exist|applications? (have |are |is )?closed"
    r"|\b(job|position|role|posting|opening|requisition)\b.{0,60}?(?<!application )(?<!form )has been filled\b(?! out)", re.I)


def liveness(job):
    """One request to the posting before spending a resume or a form fill on it.
    Returns 'closed', 'unsure', 'open' or 'unknown'. 'closed' needs hard proof: the page is gone (404/410), the board's
    own list no longer has the job, or the link redirects away. Words on the page are only a hint ('unsure'), because
    some sites carry "this job has been filled" text on every page. A blocked or unclear answer never counts as closed."""
    url = job["url"]
    if re.match(r"https?://([\w-]+\.)?linkedin\.com/", url):  # Radar never opens LinkedIn; those roles come from alert emails only
        return "unknown"
    try:
        m = re.match(r"https://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)/job/([^?#]+)", url)
        if m:
            t, wd, site, path = m.groups()
            sources.get(f"https://{t}.{wd}.myworkdayjobs.com/wday/cxs/{t}/{site}/job/{path}")
            return "open"
        m = re.match(r"https://jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", url)
        if m:
            ids = {j["id"] for j in json.loads(sources.get(f"https://api.ashbyhq.com/posting-api/job-board/{m[1]}"))["jobs"]}
            return "open" if m[2] in ids else "closed"
        m = re.match(r"https://(?:job-)?boards(?:\.eu)?\.greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)(?:/jobs/|&token=)(\d+)", url)
        if m:
            sources.get(f"https://boards-api.greenhouse.io/v1/boards/{m[1]}/jobs/{m[2]}")
            return "open"
        final, text = sources.get(url, final_url=True)
        # A closed Greenhouse job on a company site redirects to the general careers page, dropping its gh_jid.
        jid = re.search(r"gh_jid=(\d+)", url)
        if re.search(r"[?&]error=true", final) or (jid and jid[1] not in final):
            return "closed"
        if CLOSED_TEXT.search(sources.clean(text)[:20000]):
            # Some career sites (Chewy's, for one) carry a hidden "this job has been filled" notice on every job page.
            # A page that still publishes its own live job data is open, whatever spare text it holds.
            return "open" if live_posting(text) else "unsure"
        return "open"
    except urllib.error.HTTPError as e:
        return "closed" if e.code in (404, 410) else "unknown"
    except Exception:
        return "unknown"


def live_posting(page, today=None):
    """True when the page publishes its job as data (schema.org JobPosting) that hasn't run past its end date."""
    import sitemap_jobs
    try:
        p = sitemap_jobs.posting(page)
    except Exception:
        return False
    until = str((p or {}).get("until") or "")[:10]
    return bool(p) and not (until and until < (today or dt.date.today().isoformat()))


MAYBE_CLOSED = ("Radar found words on this page that suggest the posting has closed, but it can't be sure. "
                "Open the posting and look. If it is still open, press \"It's open, continue\".")


def close_if_gone(job, he_says_open=False):
    """Returns an error message when the posting is gone or looks gone, else None. Only hard proof marks the job
    closed; a hint from the page's words changes nothing and Skanda can overrule it (`he_says_open`)."""
    if he_says_open:
        return None
    state = liveness(job)
    if state == "unsure":
        return MAYBE_CLOSED
    if state != "closed":
        return None
    c = db()
    c.execute("UPDATE jobs SET state='closed' WHERE id=?", (job["id"],))
    c.commit()
    return "This posting has closed, so it was taken off your list. Pick another job."


FOLLOWUP_FIRST_DAYS, FOLLOWUP_EVERY_DAYS, FOLLOWUP_MAX = 7, 7, 2  # career-ops' default cadence for applied roles
REFERRAL_NUDGE_DAYS = 5


def followups():
    """Applications with no reply that are due a follow-up, and referral asks that have gone quiet."""
    c, today = db(), dt.date.today()
    done = {}
    for r in c.execute("SELECT company,role,at FROM followups ORDER BY at"):
        done.setdefault((r["company"], r["role"]), []).append(r["at"][:10])
    due = []
    for r in tracker_list():
        if r["status"] not in APPLIED_STATUSES or not re.match(r"\d{4}-\d{2}-\d{2}$", r["date"] or ""):
            continue
        past = done.get((r["company"], r["role"]), [])
        if len(past) >= FOLLOWUP_MAX:
            continue
        last = dt.date.fromisoformat(past[-1] if past else r["date"])
        wait = FOLLOWUP_EVERY_DAYS if past else FOLLOWUP_FIRST_DAYS
        if (today - last).days >= wait:
            due.append(dict(kind="application", company=r["company"], role=r["role"], applied=r["date"], days=(today - dt.date.fromisoformat(r["date"])).days, count=len(past)))
    for r in c.execute("SELECT company,role,at FROM referrals WHERE status IN ('', 'asked')"):
        if (r["company"], r["role"]) in done or not r["at"]:
            continue
        days = (today - dt.date.fromisoformat(r["at"][:10])).days
        if days >= REFERRAL_NUDGE_DAYS:
            due.append(dict(kind="referral", company=r["company"], role=r["role"], applied=r["at"][:10], days=days, count=0))
    due += [dict(f, applied=f["at"][:10], count=0) for f in outreach.due_followups(c, today)]
    return sorted(due, key=lambda x: -x["days"])


CAREER_SITES = os.path.join(D, "data", "career_sites.json")


def career_sites(watch_file=None):
    """Every company on the careers sheet: how many Radar reads from their own job site, and the ones left to visit by hand
    (written by tools/sheet_sites.py). A company named in one of his active LinkedIn alerts (alerts.py records each
    alert's search from the emails it sends) is watched by that alert, so it leaves the by-hand list. {} until the file exists."""
    try:
        d = json.load(open(CAREER_SITES))
    except Exception:
        return {}
    try:
        w = json.load(open(watch_file or os.path.join(D, "data", "alert_watch.json")))
        queries = [q.lower() for q in w.get("queries", [])] if time.time() - w.get("at", 0) < 86400 * 10 else []
    except Exception:
        queries = []
    named = lambda name: any(f'"{name.lower()}"' in q for q in queries)
    hand = [h for h in d["by_hand"] if not named(h.get("search") or h["name"])]
    links = [dict(l, on=all(named(c) for c in l["companies"])) for l in d.get("alert_links") or []]
    return dict(total=d["total"], read=d["read"], covered=d.get("covered", 0), no_site=d.get("no_site", 0), watched=len(d["by_hand"]) - len(hand),
                updated=d.get("updated"), by_hand=hand, alert_links=links)


def sponsor_companies(jobs):
    """US H-1B sponsors for software/ML roles (us_companies.json, by worksite city) with the roles the
    last scans found for each, and whether the app reads the company's careers site.
    Employer variants that match the same job-board company (Amazon.com Services, Amazon Web Services) are merged."""
    path = os.path.join(D, "us_companies.json")
    if not os.path.exists(path):
        return []
    by_co = {}
    for j in jobs:
        if j["state"] != "dismissed" and j["bucket"] != "blocked":
            by_co.setdefault(scoring.norm_company(j["company"]), []).append(j)
    names = sorted((n for n in by_co if len(n) >= 4), key=len, reverse=True)
    # Boards the app scans: ATS slugs, Workday tenants, custom career sites, plus the Bay Area probe's matches.
    b = json.load(open(os.path.join(D, "boards.json")))
    slugs = {str(x).lower().split(".")[0] for v in b.values() for x in v}
    import bigco
    slugs |= {scoring.norm_company(n).replace(" ", "") for n in bigco.BIGCO}
    probed = {}
    if os.path.exists(os.path.join(D, "bay_area.json")):
        probed = {e["employer"]: e["board"] for e in json.load(open(os.path.join(D, "bay_area.json"))) if e.get("board")}
    fix = {"San J Ose": "San Jose", "San Francsico": "San Francisco", "San Franciso": "San Francisco", "South  San Francisco": "South San Francisco"}
    groups = {}
    for e in json.load(open(path)):
        k = scoring.norm_company(e["employer"])
        k = next((n for n in names if k == n or k.startswith(n + " ")), k)
        g = groups.setdefault(k, dict(name=e["employer"], filings=0, wage=e.get("median_wage"), cities={}, board=None, roles=[]))
        g["filings"] += e["count"]
        first = k.split(" ")[0]
        g["board"] = g["board"] or probed.get(e["employer"]) or (k.replace(" ", "") in slugs or (len(first) >= 4 and first in slugs)) or None
        for city, n in e["cities"].items():
            c, _, st = city.rpartition(", ")
            city = f"{fix.get(c, c)}, {st}"
            g["cities"][city] = g["cities"].get(city, 0) + n
    for k, g in groups.items():
        js = by_co.get(k, [])
        if js:
            g["name"] = js[0]["company"]
        g["open"] = len(js)
        g["roles"] = [dict(id=j["id"], title=j["title"], score=round(j["score"]), bucket=j["bucket"]) for j in sorted(js, key=lambda j: -j["score"])[:5]]
    return sorted(groups.values(), key=lambda g: -g["filings"])


OUTCOMES = ("interview", "assessment", "rejected", "offer")
REFERRAL_STATUSES = ("asked", "replied", "referred", "declined")


def referral_contacts(c):
    """The user's own contacts at companies, with how many open jobs (60%+) each company has now."""
    import re as _re
    key = lambda t: _re.sub(r"[^a-z0-9]", "", (t or "").lower())
    ALIAS = {"goldmansachs": "goldmansachsgroup", "jhonsonjohnson": "johnsonjohnson"}
    jobs = {}
    for r in sorted(visible(c), key=lambda j: -(j["score"] or 0)):
        if r["state"] == "new" and r["bucket"] in ("now", "strong", "other") and (r["score"] or 0) >= 60:
            jobs.setdefault(key(r["company"]), []).append(dict(title=r["title"], score=round(r["score"], 1), url=r["url"], company=r["company"]))
    out = []
    for r in c.execute("SELECT name,company,phone,source,last_chat,last_msg,note,at FROM referral_contacts ORDER BY company, name"):
        k = ALIAS.get(key(r["company"]), key(r["company"]))
        js = jobs.get(k) if k else None
        if js is None and k and len(k) >= 4:
            js = next((v for j, v in jobs.items() if j.startswith(k) and len(j) <= len(k) + 6), None)
        js = js or []
        out.append(dict(r, open_jobs=len(js), top=js[:3]))
    return out


def report(today=None):
    """Totals behind the Report page, from the tracker plus what the app records (referrals, cold emails, outcomes)."""
    c, today = db(), today or dt.date.today()
    rows = tracker_list()
    out = {(r["company"], r["role"]): r["outcome"] for r in c.execute("SELECT company,role,outcome FROM outcomes")}
    refs = {(r["company"], r["role"]): r["status"] or "asked" for r in c.execute("SELECT company,role,status FROM referrals")}
    mailed = {outreach.company_key(r["company"]) for r in c.execute("SELECT company FROM outreach")}
    dated = lambda r: re.match(r"\d{4}-\d{2}-\d{2}$", r["date"] or "")
    applied = [r for r in rows if r["status"] in APPLIED_STATUSES]
    days = [(today - dt.timedelta(days=i)).isoformat() for i in range(27, -1, -1)]
    per_day = {d: dict(day=d, submitted=0, filled=0) for d in days}
    for r in rows:
        if dated(r) and r["date"] in per_day:
            k = "submitted" if r["status"] in APPLIED_STATUSES else "filled" if r["status"] in ("FILLED - TAB OPEN", "NEEDS YOU") else None
            if k:
                per_day[r["date"]][k] += 1
    waiting = [r for r in rows if r["status"] in ("FILLED - TAB OPEN", "NEEDS YOU") and dated(r)]
    age = lambda r: (today - dt.date.fromisoformat(r["date"])).days
    ages = sorted(age(r) for r in applied if dated(r))
    apps = [dict(company=r["company"], role=r["role"], date=r["date"], days=age(r) if dated(r) else None,
                 outcome=out.get((r["company"], r["role"]), ""), referral=refs.get((r["company"], r["role"]), ""),
                 emailed=outreach.company_key(r["company"]) in mailed) for r in applied]
    sends = c.execute("SELECT via, COUNT(*) n FROM outreach GROUP BY via").fetchall()
    calib = calibration(c, apps)
    return dict(calibration=calib, lessons=lessons_view(),
        submitted=len(applied), companies=len({scoring.company_key(r["company"]) for r in applied}),
        waiting=len(waiting), stale=sum(age(r) > 7 for r in waiting), needs_you=sum(r["status"] == "NEEDS YOU" for r in rows),
        median_age=ages[len(ages) // 2] if ages else None,
        outcomes={o: sum(a["outcome"] == o for a in apps) for o in OUTCOMES},
        referrals={s: sum(v == s for v in refs.values()) for s in REFERRAL_STATUSES},
        emails={(r["via"] or "smtp"): r["n"] for r in sends},
        per_day=list(per_day.values()), applications=sorted(apps, key=lambda a: a["date"] or "", reverse=True))


CALIB_BANDS = (("80 and up", 80, 1000), ("70 to 79", 70, 80), ("under 70", -1, 70))
CALIB_MIN = 20  # outcomes needed before the comparison means anything


ABBREV = {"swe": "software engineer", "sde": "software development engineer", "mle": "machine learning engineer", "fde": "forward deployed engineer",
          "ml": "machine learning", "ai": "ai", "sr": "senior", "eng": "engineer"}


def _title_words(t):
    words = re.findall(r"[a-z0-9]+", (t or "").lower())
    return set(" ".join(ABBREV.get(w, w) for w in words).split()) - {"the", "and", "of", "for", "a", "an", "-"}


def match_score(e):
    """Radar's score without posting age, so an old application isn't marked down for how long ago it was posted."""
    parts = e.get("parts") or {}
    w = {k: v for k, v in scoring.WEIGHTS.items() if k != "timing"}
    return round(sum(w[k] * parts.get(k, 0) / 100 for k in w) * 100 / sum(w.values()), 1)


def calibration(c, apps):
    """Do higher Radar scores get more replies? Each application's match score (no posting age) is frozen the first
    time it's seen here, so rescoring later doesn't rewrite history. Positive = interview, assessment or offer.
    Hand-entered tracker titles ("SWE II", "FDE") are matched to Radar jobs at the same company by shared words."""
    frozen = {(r["company"], r["role"]): r["score"] for r in c.execute("SELECT company, role, score FROM apply_scores")}
    by_co = {}
    for r in c.execute("SELECT company, title, eval FROM jobs"):
        by_co.setdefault(scoring.company_key(r["company"]), []).append((_title_words(r["title"]), r["eval"]))
    for a in apps:
        k = (a["company"], a["role"])
        if k in frozen:
            continue
        want, best, ev = _title_words(a["role"]), 0, None
        for words, e in by_co.get(scoring.company_key(a["company"]), []):
            sim = len(want & words) / max(1, len(want | words))
            if sim > best:
                best, ev = sim, e
        if ev and best >= 0.5:
            frozen[k] = match_score(json.loads(ev))
            c.execute("INSERT OR IGNORE INTO apply_scores VALUES(?,?,?,?)", (*k, frozen[k], now()))
    c.commit()
    rows = []
    for label, lo, hi in CALIB_BANDS + (("not scored by Radar", None, None),):
        group = [a for a in apps if (frozen.get((a["company"], a["role"])) is None if lo is None else lo <= (frozen.get((a["company"], a["role"])) or -2) < hi)]
        pos = sum(a["outcome"] in ("interview", "assessment", "offer") for a in group)
        rej = sum(a["outcome"] == "rejected" for a in group)
        rows.append(dict(band=label, applied=len(group), positive=pos, rejected=rej, waiting=len(group) - pos - rej,
                         rate=round(100 * pos / len(group)) if group else None))
    heard = sum(r["positive"] + r["rejected"] for r in rows)
    return dict(rows=rows, heard=heard, enough=heard >= CALIB_MIN, need=CALIB_MIN)


def focus_tab(url, company, port=9333, opener=None):
    """Brings a job's open form to the front in the job-search Chrome (CDP on :9333).
    Matches the posting's id (Greenhouse/Workday number, Ashby uuid) in the tab URL, then the company name."""
    import urllib.request
    opener = opener or (lambda u: urllib.request.urlopen(u, timeout=5).read())
    try:
        tabs = [t for t in json.loads(opener(f"http://127.0.0.1:{port}/json")) if t.get("type") == "page"]
    except (OSError, ValueError):
        return {"error": "The job-search Chrome isn't running, so there's no open form to show."}
    ids = set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d{5,}", url or ""))
    key = re.sub(r"[^a-z0-9]", "", (company or "").lower())
    flat = lambda t: re.sub(r"[^a-z0-9]", "", t["url"].lower())
    hits = [t for t in tabs if ids and any(i in t["url"] for i in ids)] or [t for t in tabs if len(key) >= 4 and key in flat(t)]
    if not hits:
        return {"error": f"No open tab for {company} in the job-search Chrome. The form may have been closed."}
    opener(f"http://127.0.0.1:{port}/json/activate/{hits[0]['id']}")
    return {"ok": True, "title": hits[0].get("title", ""), "matches": len(hits)}


def tracker_list():
    with open(os.path.join(scoring.JOBSEARCH, "applications.csv")) as f:
        return [dict(r, i=i) for i, r in enumerate(csv.DictReader(f))]


INBOX_LOCK = threading.Lock()
INBOX_EVERY_HOURS = 48  # Skanda: check every two days
OPEN_STATUSES = ("FILLED - TAB OPEN", "NEEDS YOU", "LIKELY SUBMITTED", "SUBMITTED?")


def inbox_record(c, row, company, role, kind):
    """Writes one email's meaning to the tracker/outcomes. Returns what was changed, for Undo."""
    changed = {}
    if kind == "applied":
        t = next((r for r in tracker_list() if r["company"] == company and r["role"] == role), None)
        if t and t["status"] in OPEN_STATUSES:
            subprocess.run([sys.executable, TRACKER, "set", company, "=" + role, "SUBMITTED", "confirmed by email"], capture_output=True, timeout=20)
            changed["tracker"] = [company, role, t["status"]]
    elif kind in OUTCOMES:
        prev = c.execute("SELECT outcome FROM outcomes WHERE company=? AND role=?", (company, role)).fetchone()
        c.execute("INSERT OR REPLACE INTO outcomes VALUES(?,?,?,?)", (company, role, kind, now()))
        changed["outcome"] = [company, role, prev["outcome"] if prev else ""]
    return changed


def inbox_undo(c, msg_id):
    r = c.execute("SELECT applied FROM inbox WHERE msg_id=?", (msg_id,)).fetchone()
    ch = json.loads(r["applied"] or "{}") if r else {}
    if ch.get("tracker"):
        co, role, prev = ch["tracker"]
        subprocess.run([sys.executable, TRACKER, "set", co, "=" + role, prev], capture_output=True, timeout=20)
    if ch.get("outcome"):
        co, role, prev = ch["outcome"]
        if prev:
            c.execute("INSERT OR REPLACE INTO outcomes VALUES(?,?,?,?)", (co, role, prev, now()))
        else:
            c.execute("DELETE FROM outcomes WHERE company=? AND role=?", (co, role))
    c.execute("UPDATE inbox SET state='undone', applied='' WHERE msg_id=?", (msg_id,))
    c.commit()


def inbox_sync():
    """Reads new job mail from the application inbox (read-only) and records clear outcomes. Unclear ones wait for the user."""
    if not INBOX_LOCK.acquire(blocking=False):
        return dict(error="Already checking the inbox")
    c = db()
    try:
        account, password = outreach.keychain(inbox.SERVICE)
        if not password:
            return dict(error="Not connected. Save a Gmail app password as job-radar-inbox (see the Report page).")
        rows = tracker_list()
        keys = {scoring.company_key(r["company"]) for r in rows}
        seen = {r["msg_id"] for r in c.execute("SELECT msg_id FROM inbox")}
        msgs, checked = [], 0
        for mid, when, sender, subject, body in inbox.fetch(account, password, seen=seen):
            checked += 1
            if inbox.job_related(sender, subject, body, keys):
                msgs.append(dict(id=mid, date=when, **{"from": sender}, subject=subject, text=body))
            else:
                c.execute("INSERT OR IGNORE INTO inbox(msg_id,received,state,at) VALUES(?,?,'skipped',?)", (mid, when, now()))
        c.commit()
        recorded = 0
        msgs.sort(key=lambda m: m["date"])  # oldest first, so a later rejection wins over an earlier interview
        for i in range(0, len(msgs), 15):
            batch = msgs[i:i + 15]
            labels = inbox.classify([dict(m, text=m["text"][:2500]) for m in batch])
            for m in sorted(batch, key=lambda m: m["date"]):
                lab = labels.get(m["id"]) or dict(company="", role="", kind="other", confidence="low", evidence="")
                kind = lab["kind"] if lab["kind"] in inbox.KINDS else "other"
                t = inbox.match(lab["company"], lab["role"], rows) if kind != "other" else None
                if kind == "other":
                    state = "skipped"
                elif kind == "recruiter":
                    state = "info"
                elif t and lab["confidence"] == "high":
                    state = "recorded"
                else:
                    state = "pending"
                ch = inbox_record(c, m, t["company"], t["role"], kind) if state == "recorded" else {}
                recorded += state == "recorded"
                keep = state != "skipped"
                c.execute("INSERT OR REPLACE INTO inbox VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (m["id"], m["date"], m["from"][:200] if keep else "", m["subject"][:300] if keep else "", lab["company"][:120], lab["role"][:200], kind,
                           lab["evidence"][:400] if keep else "", lab["confidence"], t["company"] if t else "", t["role"] if t else "", state, json.dumps(ch), now()))
            c.commit()
        c.execute("INSERT INTO inbox_runs VALUES(?,?,?,?,?)", (now(), checked, len(msgs), recorded, ""))
        c.commit()
        return dict(ok=True, checked=checked, job_mail=len(msgs), recorded=recorded)
    except Exception as e:
        c.execute("INSERT INTO inbox_runs VALUES(?,?,?,?,?)", (now(), 0, 0, 0, str(e)[:300]))
        c.commit()
        msg = str(e)
        if "AUTHENTICATIONFAILED" in msg or "Invalid credentials" in msg:
            msg = "Gmail rejected the app password saved as job-radar-inbox. Make a new one and save it again."
        return dict(error=msg[:300])
    finally:
        INBOX_LOCK.release()


def inbox_state():
    c = db()
    rows = [dict(r) for r in c.execute("SELECT msg_id,received,sender,subject,company,role,kind,evidence,confidence,match_company,match_role,state FROM inbox "
                                        "WHERE state IN ('recorded','pending','info','undone') ORDER BY received DESC")]
    last = c.execute("SELECT * FROM inbox_runs ORDER BY at DESC LIMIT 1").fetchone()
    acct, pw = outreach.keychain(inbox.SERVICE)
    return dict(connected=bool(pw), account=acct or "", last=dict(last) if last else None, items=rows, running=INBOX_LOCK.locked())


def inbox_timer():
    """While the inbox is connected, check it every INBOX_EVERY_HOURS."""
    import time as _t
    while True:
        try:
            if outreach.keychain(inbox.SERVICE)[1]:
                last = db().execute("SELECT at FROM inbox_runs ORDER BY at DESC LIMIT 1").fetchone()
                due = not last or dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last["at"]) > dt.timedelta(hours=INBOX_EVERY_HOURS)
                if due:
                    inbox_sync()
        except Exception:
            pass
        _t.sleep(600)


WLB = ("good", "ok", "hard")


def brands(c=None):
    """Companies worth targeting for brand and pay: brand tier 1-2 or a high median H-1B wage, with their open roles.
    Pay comes from Labor Dept H-1B filings (median wage for software/ML roles) and salary ranges in the postings.
    Work-life balance is only what the user recorded; there is no reliable public data to fill it in."""
    c = c or db()
    wage = {}
    path = os.path.join(D, "us_companies.json")
    if os.path.exists(path):
        for e in json.load(open(path)):
            k = scoring.company_key(e["employer"])
            if e.get("median_wage") and e.get("count", 0) >= 3:
                wage.setdefault(k, (e["median_wage"], e["count"], e["employer"]))
    wkeys = sorted(wage, key=len, reverse=True)
    notes = {r["company"]: dict(wlb=r["wlb"] or "", note=r["note"] or "") for r in c.execute("SELECT * FROM brand_notes")}
    groups = {}
    for j in visible(c):
        if j["state"] == "dismissed" or j["bucket"] == "blocked":
            continue
        k = scoring.company_key(j["company"])
        g = groups.get(k)
        if not g:
            wk = k if k in wage else next((w for w in wkeys if len(w) >= 6 and len(k) >= 6 and (k.startswith(w) or w.startswith(k))), None)
            wg = wage.get(wk) if wk else None
            tier = j["eval"].get("tier", 3)
            g = groups[k] = dict(key=k, name=j["company"], tier=tier, wage=wg[0] if wg else None, filings=wg[1] if wg else 0, employer=wg[2] if wg else "",
                                 roles=[], pay_max=0)
        sal = j["eval"].get("salary") or ""
        hi = max([int(x) for x in re.findall(r"\$(\d{2,3})k", sal)] or [0]) * 1000
        g["pay_max"] = max(g["pay_max"], hi)
        g["roles"].append(dict(id=j["id"], title=j["title"], score=round(j["score"]), salary=sal, location=(j.get("location") or "")[:60]))
    out = []
    for g in groups.values():
        best = max((r["score"] for r in g["roles"]), default=0)
        if re.match(r"^[0-9a-f]{8} [0-9a-f]{4}", g["name"].lower()):
            continue  # a board id, not a company name
        if g["tier"] <= 2 or (g["wage"] or 0) >= 190000 or (g["pay_max"] >= 250000 and best >= scoring.STRONG):
            g.update(notes.get(g["name"], dict(wlb="", note="")))
            g["roles"] = sorted(g["roles"], key=lambda r: -r["score"])[:8]
            g["best"] = g["roles"][0]["score"] if g["roles"] else 0
            out.append(g)
    return sorted(out, key=lambda g: (g["tier"], -(g["wage"] or g["pay_max"] or 0)))


def pipeline():
    rows = list(csv.DictReader(open(os.path.join(scoring.JOBSEARCH, "applications.csv"))))
    count = lambda *s: sum(r["status"] in s for r in rows)
    return dict(applied=count("SUBMITTED", "SUBMITTED?", "LIKELY SUBMITTED"), waiting=count("FILLED - TAB OPEN"), needs_you=count("NEEDS YOU"))


def slug(company, title):
    return re.sub(r"[^A-Za-z0-9]", "", company)[:14] + re.sub(r"[^A-Za-z0-9]", "", title)[:22]


def job_row(job_id):
    r = db().execute("SELECT id,company,title,url,text,raw FROM jobs WHERE id=?", (job_id,)).fetchone()
    return dict(r) if r else None


def prep_paths(job):
    name = slug(job["company"], job["title"])
    out = os.path.join(OUTPUT, name)
    # Long titles can share a slug; a folder prepared for another role gets a suffix from the job id.
    try:
        with open(os.path.join(out, name + ".report.json")) as f:
            taken = json.load(f).get("role") != job["title"]
    except (OSError, ValueError):
        taken = False
    if taken:
        name += hashlib.sha1(job["id"].encode()).hexdigest()[:6]
        out = os.path.join(OUTPUT, name)
    return name, out, os.path.join(out, name + ".report.json")


def prep_files(name, out):
    """Tailored resume HTML, resume PDF and cover letter PDF that apply/prepare.mjs writes for a job."""
    return os.path.join(out, name + ".html"), os.path.join(out, f"{APPLICANT}_Resume_{name}.pdf"), os.path.join(out, f"{APPLICANT}_CoverLetter_{name}.pdf")


ATS_GATE = 85  # keep in step with apply/prepare.mjs


def prep_status(job):
    name, out, report = prep_paths(job)
    if job["id"] in PREPARING:
        if PREPARING[job["id"]].poll() is None:
            return dict(state="running")
        code = PREPARING.pop(job["id"]).returncode
        if code:
            return dict(state="failed", error=f"Resume step failed (exit {code}). See {out}/prepare.log")
    if os.path.exists(report):
        r = json.load(open(report))
        if isinstance(r.get("ats_after"), (int, float)):  # judge saved resumes by today's gate, not the one they were made under
            r["passed"] = r["ats_after"] >= ATS_GATE and r.get("pages") == 1
        return dict(r, state="ready", visa=last_visa_check(job["id"]))
    return dict(state="none")


def start_prepare(job, he_says_open=False):
    name, out, _ = prep_paths(job)
    if len(job["text"] or "") < 150:
        return dict(state="failed", error="This source has no full job description. Open the posting instead.")
    gone = close_if_gone(job, he_says_open)
    if gone:
        return dict(state="failed", error=gone, unsure=gone == MAYBE_CLOSED)
    os.makedirs(out, exist_ok=True)
    jd = os.path.join(out, name + ".jd.txt")
    with open(jd, "w") as f:
        f.write(job["text"])
    log = open(os.path.join(out, "prepare.log"), "w")
    PREPARING[job["id"]] = subprocess.Popen([NODE, os.path.join(D, "apply", "prepare.mjs"), name, job["company"], job["title"], jd, out], stdout=log, stderr=log, cwd=D)
    return dict(state="running")


def fill_target(url):
    """Which filler handles this posting, and the URL it expects. None means fill by hand."""
    if re.search(r"[?&]for=[^&]+&token=\d+|greenhouse\.io/[^/]+/jobs/\d+", url):
        return "greenhouse", url.split("?")[0] if "/jobs/" in url else url
    m = re.match(r"(https://jobs\.ashbyhq\.com/[^/]+/[0-9a-f-]{36})", url)
    if m:
        return "ashby", m.group(1) + "/application"
    m = re.match(r"(https://jobs\.lever\.co/[^/]+/[0-9a-f-]{36})", url)
    if m:
        return "lever", m.group(1) + "/apply"
    m = re.match(r"(https://[\w-]+\.wd\d+\.myworkdayjobs\.com/.+/job/[^?#]+)", url)
    if m:
        return "workday", m.group(1)
    # Everything else goes to the general filler, except links that only lead back to an aggregator.
    if not re.search(r"//([\w-]+\.)*(jobright\.ai|ycombinator\.com|linkedin\.com)/", url):
        return "generic", url
    return None


@functools.lru_cache(maxsize=1)
def greenhouse_boards():
    with open(os.path.join(D, "boards.json")) as f:
        return frozenset(json.load(f).get("greenhouse", []))


# Ashby boards whose hosted pages are switched off ("Page not found"); the company's own site carries the form.
ASHBY_OWN_SITE = {"cursor": "https://cursor.com/careers/"}


def urlparse_board(url):
    m = re.match(r"https://jobs\.ashbyhq\.com/([^/]+)/", url)
    return m.group(1).lower() if m else None


def own_site_url(job, fetch=None):
    """The company-site page for an Ashby job on a board in ASHBY_OWN_SITE, checked to name the same Ashby posting."""
    m = re.match(r"https://jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", job["url"])
    if not m or m.group(1).lower() not in ASHBY_OWN_SITE:
        return None
    url = ASHBY_OWN_SITE[m.group(1).lower()] + re.sub(r"[^a-z0-9]+", "-", job["title"].lower().replace("&", " ")).strip("-")
    fetch = fetch or (lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "JobRadar/1.0 (personal job search)"}), timeout=20).read().decode("utf-8", "replace"))
    try:
        return url if m.group(2) in fetch(url) else None
    except Exception:
        return None


def fill_target_for(job, resolve=True):
    """fill_target, plus Greenhouse forms embedded on company sites (?gh_jid=), which go to the Greenhouse filler,
    and Ashby jobs whose company takes applications on its own site, which go to the general filler."""
    target = fill_target(job["url"])
    if target and target[0] == "ashby" and urlparse_board(job["url"]) in ASHBY_OWN_SITE:
        if not resolve:  # listing many jobs: don't fetch each company page
            return "generic", ASHBY_OWN_SITE[urlparse_board(job["url"])]
        own = own_site_url(job)
        return ("generic", own) if own else None
    jid = re.search(r"[?&]gh_jid=(\d+)", job["url"])
    if target and target[0] == "generic" and jid:
        try:
            board = json.loads(job.get("raw") or "{}").get("board")
        except ValueError:
            board = None
        board = board or next((b for b in greenhouse_boards() if b == re.sub(r"[^a-z0-9]", "", job["company"].lower())), None)
        if board:
            return "greenhouse", f"https://job-boards.greenhouse.io/embed/job_app?for={board}&token={jid.group(1)}"
    return target


def workday_tab_for(job, tabs=None, port=9333):
    """A company careers page often opens its Apply link in a new tab on Workday. Returns that tab's Workday job URL
    when one is open for this posting (same requisition number), so the Workday filler takes over; else None."""
    ids = re.findall(r"(?<![A-Za-z0-9])(?:[A-Z]{1,3}-?)?\d{5,}(?![A-Za-z0-9])", job["url"])
    if not ids or "myworkdayjobs.com" in job["url"]:
        return None
    if tabs is None:
        try:
            tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5).read())
        except (OSError, ValueError):
            return None
    for t in tabs:
        m = re.match(r"(https://[\w-]+\.wd\d+\.myworkdayjobs\.com/.+/job/[^?#]+)", t.get("url", "")) if t.get("type") == "page" else None
        if m and any(i in m.group(1) for i in ids):
            return re.sub(r"/apply(/[A-Za-z]+)?/?$", "", m.group(1))
    return None


WATCHING = {}  # job id -> thread waiting for the user to get a stuck Workday form past its current step
WATCH_MINUTES = 20


def wd_key(url):
    """The job's own slug in a Workday URL, which also names its application tab."""
    return re.sub(r"/apply(/[A-Za-z]+)?/?$", "", url.split("?")[0]).rstrip("/").rsplit("/", 1)[-1]


def wd_step(url):
    """The step the job's Workday tab shows now ("current step 3 of 6 ..."), or NO_TAB / NO_BROWSER / TIMEOUT."""
    try:
        p = subprocess.run([NODE, os.path.join(D, "apply", "wd_step.mjs"), wd_key(url)], capture_output=True, text=True, timeout=20)
        return p.stdout.strip() or "TIMEOUT"
    except subprocess.TimeoutExpired:
        return "TIMEOUT"


def watch_workday(job, minutes=WATCH_MINUTES, poll=5, step=wd_step, refill=None, below_gate=False, he_says_open=False, master=False):
    """When a Workday fill stops on a page the user must fix, wait for the user to move the tab past that page
    (or sign in), then fill again from there. Stops after `minutes`, or when the tab is closed.
    The refill is the same Fill press carrying on, so it keeps that press's "Fill anyway" and "It's open" choices;
    a refill that is refused is written to the fill log instead of vanishing."""
    old = WATCHING.get(job["id"])
    if old and old.is_alive():
        return old
    refill = refill or functools.partial(fill, below_gate=below_gate, he_says_open=he_says_open, master=master)

    def run():
        start = step(job["url"])
        end = time.time() + minutes * 60
        while time.time() < end:
            time.sleep(poll)
            now = step(job["url"])
            if now in ("NO_TAB", "NO_BROWSER"):
                break
            if now in ("TIMEOUT", "NO_STEP") or now == start:
                continue
            WATCHING.pop(job["id"], None)  # the refill may start a new watch if it gets stuck again
            r = refill(job)
            if r.get("error", "").startswith("Another form is being filled"):
                start = None  # try again on the next poll once the other form is done
                WATCHING[job["id"]] = threading.current_thread()
                continue
            if r.get("error") and not r.get("log"):
                note_refill_refused(job, r["error"])
            return
        WATCHING.pop(job["id"], None)

    t = threading.Thread(target=run, daemon=True, name="watch-" + job["id"])
    WATCHING[job["id"]] = t
    t.start()
    return t


def note_refill_refused(job, why, log_file=None):
    """A refill that never reached the filler leaves no log of its own; say why in the fill log."""
    try:
        with open(log_file or os.path.join(D, "data", "logs", "fill_last.log"), "a") as f:
            f.write(f"\n{now()} {job['id']} could not continue by itself: {why}\n")
    except OSError:
        pass


WATCH_NOTE = f"Radar is watching this tab: fix the fields above and press Save and Continue (or sign in). Filling continues by itself for the next {WATCH_MINUTES} minutes."


def fill_allowed(status, below_gate=False):
    """None when the prepared resume may go on a form, else why not. `below_gate` is Skanda's own "Fill anyway":
    it lifts the ATS score check only. A resume must still exist and still be one page."""
    if status.get("state") != "ready":
        return "Prepare the resume first."
    if status.get("passed"):
        return None
    if below_gate and status.get("pages") == 1:
        return None
    if below_gate:
        return "The resume isn't one page, so it can't be used. Press Prepare again."
    return "Prepare a resume that passes the ATS check first."


def master_files(job, name, out):
    """A folder beside the prepared one holding the master resume under this job's file names, so every filler can
    use it unchanged. A tailored resume in the main folder is never touched. Returns the folder, or None."""
    if not os.path.exists(MASTER_PDF):
        return None
    m = os.path.join(out, "master")
    os.makedirs(m, exist_ok=True)
    html, pdf, _ = prep_files(name, m)
    shutil.copyfile(MASTER_PDF, pdf)
    if os.path.exists(MASTER_HTML):
        shutil.copyfile(MASTER_HTML, html)
    if job.get("text"):
        with open(os.path.join(m, name + ".jd.txt"), "w") as f:  # the cover letter is still written for this job
            f.write(job["text"])
    return m


def filler_error(stdout):
    """Why a filler run didn't finish, in one line. The filler's own "!!" line wins. A script error on one form
    (a hidden dropdown on Floqast's Lever form, 2026-12-13) is said as that, so a batch moves on to the next job;
    only a run that printed nothing useful is blamed on the job-search Chrome, which stops a batch."""
    lines = stdout.splitlines()
    own = next((l[2:].strip() for l in lines if l.startswith("!!")), None)
    if own:
        return own
    err = next((l[3:].strip() for l in lines if l.startswith("ERR")), None)
    if err:
        return f"The filler stopped partway on this form ({err[:140]}). The tab is left as it was; check what is filled."
    return "The filler didn't finish. Is the job-search Chrome open?"


def fill(job, below_gate=False, he_says_open=False, master=False):
    """Fills the form in the job-search Chrome and leaves the tab open. Nothing in this path can submit.
    `master` is Skanda's own "Fill with master resume" press: no tailoring and no ATS check, his master resume as it is."""
    status = prep_status(job)
    why = None if master else fill_allowed(status, below_gate)
    if why:
        return dict(ok=False, error=why)
    target = fill_target_for(job)
    if not target and urlparse_board(job["url"]) in ASHBY_OWN_SITE:
        return dict(ok=False, error="This company takes applications on its own careers site, and Radar couldn't find this job's page there. Open the posting from the company's careers page.")
    if not target:
        return dict(ok=False, error="This site has no automatic filler yet. Use Open posting or an Apply through button.")
    kind, url = target
    gone = close_if_gone(job, he_says_open)
    if gone:
        return dict(ok=False, error=gone, unsure=gone == MAYBE_CLOSED)
    name, out, _ = prep_paths(job)
    if master:
        out = master_files(job, name, out)
        if not out:
            return dict(ok=False, error="The master resume file is missing: " + MASTER_PDF)
    html, pdf, cover = prep_files(name, out)
    ensure_cover(job, name, out, cover)
    if kind == "generic":
        wd = workday_tab_for(job)
        if wd:  # the careers page already opened the real form on Workday: the Workday filler handles it from here
            kind, url, job = "workday", wd, dict(job, url=wd)
    lock = open(FILL_LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return dict(ok=False, error="Another form is being filled. Try again in a minute.")
    # Sponsorship questions stay blank unless the applicant opted in by creating data/answer_sponsorship;
    # then the fillers answer them from the profile. Citizenship, export control and salary always stay blank.
    env = dict(os.environ, FILL_SPONSOR="1") if os.path.exists(os.path.join(D, "data", "answer_sponsorship")) else dict(os.environ, BLANKSP="1")
    if kind == "workday":
        # One fixed script walks the Workday steps; pressing Fill again resumes from the step the tab is on.
        gen_path = os.path.join(scoring.JOBSEARCH, "wdg", "fill_all.js")
        env.update(WD_URL=url, WD_RES=pdf, WD_HTML=html, WD_COVER=cover)
        timeout = 900
    elif kind == "generic":
        # Reads each page's fields, asks Claude for answers, fills them; pressing Fill again continues from the tab.
        gen_path = os.path.join(D, "apply", "fill_any.js")
        env.update(GF_URL=url, GF_RES=pdf, GF_COVER=cover, GF_HTML=html, GF_COMPANY=job["company"], GF_TITLE=job["title"], GF_PROFILE=PROFILE_MD, GF_RADAR=D,
                   GF_LEARNED=learn.prompt_block(learn.bank(db(), job["company"])))
        timeout = 900
    else:
        script, gen = {"greenhouse": ("gh.sh", "gh_run.js"), "ashby": ("ashby.sh", "ashby_gen.js"), "lever": ("lever.sh", "lever_gen.js")}[kind]
        subprocess.run(["bash", os.path.join(scoring.JOBSEARCH, script), out, f"{name}={url}"], cwd=scoring.JOBSEARCH, env=env, capture_output=True, timeout=30, check=True)
        gen_path = os.path.join(scoring.JOBSEARCH, gen)
        timeout = 300
    if SUBMIT_CLICK.search(open(gen_path).read()):
        return dict(ok=False, error="Stopped: the generated filler contains a Submit click.")
    # The dedicated fillers click like a person, which stalls while Chrome isn't drawing the window.
    # The general filler uses DOM events and doesn't need this.
    seen = subprocess.run([NODE, os.path.join(scoring.JOBSEARCH, "cdp_run.js"), os.path.join(D, "apply", "visible_check.js")], cwd=scoring.JOBSEARCH, capture_output=True, text=True, timeout=60) if kind != "generic" else None
    if seen and "VISIBLE" not in seen.stdout:
        return dict(ok=False, error="The job-search Chrome window is hidden (on another desktop, behind a full-screen window, or minimized), so it can't be clicked. Put it on screen, for example side by side with this page, and press Fill again.")
    stuck = []
    try:
        p = subprocess.run([NODE, os.path.join(scoring.JOBSEARCH, "cdp_run.js"), gen_path], cwd=scoring.JOBSEARCH, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return dict(ok=False, error="The filler took too long and was stopped. Check the open tab, then press Fill again.")
    finally:
        stuck = release_guards()
    # Keep what the filler said, so a half-filled form can be explained afterwards (the fillers never print secrets).
    try:
        os.makedirs(os.path.join(D, "data", "logs"), exist_ok=True)
        with open(os.path.join(D, "data", "logs", "fill_last.log"), "w") as f:
            f.write(f"{now()} {job['id']} ({kind}) exit {p.returncode}\n{p.stdout}\n{p.stderr[-2000:]}")
    except OSError:
        pass
    if kind == "generic" and workday_tab_for(job):
        lock.close()  # the Apply link opened Workday in a new tab during this run: carry on there with the Workday filler
        return fill(job, below_gate=below_gate, he_says_open=True, master=master)
    if p.returncode or "LEFT OPEN FOR REVIEW" not in p.stdout:
        why = filler_error(p.stdout)
        if kind == "workday" and re.search(r"sign in|verification email", why, re.I):
            watch_workday(job, below_gate=below_gate, he_says_open=he_says_open, master=master)
            why += " " + WATCH_NOTE
        return dict(ok=False, error=why, log=p.stdout[-1500:])
    # A Workday form can take several Fill presses; record it in the tracker once.
    rows = csv.DictReader(open(os.path.join(scoring.JOBSEARCH, "applications.csv")))
    if not any(r["company"] == job["company"] and r["role"] == job["title"] for r in rows):
        subprocess.run([sys.executable, TRACKER, "add", dt.date.today().isoformat(), job["company"], job["title"], "FILLED - TAB OPEN", out, ("master resume, not tailored" if master else f"ATS {status['ats_after']}") + "; filled by Job Radar"], capture_output=True, timeout=20)
    todo = [l.strip() for l in p.stdout.splitlines() if l.startswith("??") or l.startswith("!!")]
    if stuck:
        todo.insert(0, "!! Radar's own no-submit guard is still on in " + ", ".join(u[:70] for u in stuck[:3]) + ", so the Submit button there will do nothing. Tell Claude before you try to submit.")
    if kind == "workday" and any("did not move on" in l for l in todo):
        # The usual cause when the page shows no error: the Chrome window went off screen mid-fill, so clicks missed.
        again = subprocess.run([NODE, os.path.join(scoring.JOBSEARCH, "cdp_run.js"), os.path.join(D, "apply", "visible_check.js")], cwd=scoring.JOBSEARCH, capture_output=True, text=True, timeout=60)
        if "VISIBLE" not in again.stdout:
            todo.insert(0, "?? The job-search Chrome window went off screen while Radar was filling, so its clicks missed. Keep that window visible (not minimized, not behind a full-screen app) and press Fill again.")
        watch_workday(job, below_gate=below_gate, he_says_open=he_says_open, master=master)
        todo.append("?? " + WATCH_NOTE)
    # The general filler has asked Claude about every field already, so there the pass only adds standing visa answers.
    # Before Radar records what it filled: a letter pasted into a text box is Radar's work, not his edit.
    # Workday takes typed input and has one upload area, so its own filler attaches the cover letter and says so.
    letter = [l.strip() for l in p.stdout.splitlines() if l.startswith("Cover letter")] if kind == "workday" else cover_readback(job, cover)
    used = after_fill(job, finish=functools.partial(finish_form, ask_claude=kind != "generic", resume_html=html))
    visa = visa_readback(job)
    # Workday's filler uploads the resume on its own step and says so; that step is gone from the page by now.
    wrong_file = [] if kind == "workday" else resume_readback(job, pdf)
    return dict(ok=True, needs_you=block_note(job) + wrong_file + visa["lines"] + letter + used + todo, visa=visa["checked"])


def block_note(job, eval_of=None):
    """The first line of "needs you" when Radar's own screen marks the posting as one he can't get (citizens only,
    clearance, no sponsorship, graduating students...). Filling stays his call; he must see the reason before
    he reviews the form (C3 AI Federal, 2026-11-16: filled without a word although marked "Security clearance")."""
    try:
        if eval_of is None:
            r = db().execute("SELECT eval FROM jobs WHERE id=?", (job["id"],)).fetchone()
            eval_of = json.loads((r[0] if r else "") or "{}")
        why = eval_of.get("block") or ""
    except (ValueError, sqlite3.Error, AttributeError):
        why = ""
    return [f'!! Radar marks this posting "{why}": you most likely can\'t get this job. Read its requirements before you review this form.'] if why else []


FILL_ISSUE_KINDS = {"empty": "Fields were left empty", "wrong": "Something was filled wrong", "stopped": "Filling stopped or showed an error",
                    "blank": "The tab went blank or closed", "other": "Something else"}


def fill_issue(job_id="", company="", role="", kind="", note="", undo=False, log_file=None):
    """'Report a filling problem': Skanda's own words on what went wrong with a form, kept with what the filler said
    on that run, so the problem can be found and fixed later. Nothing on the form or the tracker changes."""
    c = db()
    job = c.execute("SELECT id,company,title,url FROM jobs WHERE id=?", (job_id,)).fetchone() if job_id else None
    company, role = (job["company"], job["title"]) if job else (str(company or "").strip()[:120], str(role or "").strip()[:200])
    key = job["id"] if job else f"row:{company}|{role}"
    if not job and not (company and role):
        return dict(ok=False, error="Unknown job.")
    if undo:
        c.execute("DELETE FROM fill_issues WHERE key=?", (key,))
        c.commit()
        return dict(ok=True, issue=None)
    note = str(note or "").strip()[:2000]
    if kind not in FILL_ISSUE_KINDS:
        return dict(ok=False, error="Pick what went wrong.")
    if kind == "other" and not note:
        return dict(ok=False, error="Write a few words on what went wrong.")
    # fill_last.log holds only the newest fill; keep it when it is about this job
    log = ""
    try:
        text = open(log_file or os.path.join(D, "data", "logs", "fill_last.log")).read()
        if job and job["id"] in text.split("\n", 1)[0]:
            log = text[-6000:]
    except OSError:
        pass
    issue = dict(kind=kind, note=note, at=now())
    c.execute("INSERT OR REPLACE INTO fill_issues VALUES(?,?,?,?,?,?,?,?)", (key, company, role, job["url"] if job else "", kind, note, issue["at"], log))
    c.commit()
    return dict(ok=True, issue=issue)


def fill_issues():
    return [dict(r, what=FILL_ISSUE_KINDS.get(r["kind"], r["kind"])) for r in map(dict, db().execute("SELECT * FROM fill_issues ORDER BY at DESC"))]


def skip_job(job_id, undo=False, run=subprocess.run):
    """Skip button: the job leaves every working list and shows under Skipped. A form that is filled but not sent has
    its tracker row set to SKIPPED, so it no longer counts as waiting for his submit; the old status is kept so
    Bring back (undo) can restore it. A submitted application is never changed."""
    c = db()
    r = c.execute("SELECT company,title,state FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not r:
        return dict(ok=False, error="unknown job")
    row = scoring.tracker_row(r["company"], r["title"], scoring.tracker_rows())
    status = row["status"] if row else ""
    track = lambda st: run([sys.executable, TRACKER, "set", row["company"], "=" + row["role"], st], capture_output=True, timeout=20)
    if undo:
        prev = c.execute("SELECT prev_status FROM skips WHERE job_id=?", (job_id,)).fetchone()
        if status == "SKIPPED":  # a tracker row exists only for a form that was filled
            track((prev[0] if prev else "") or FILLED_STATUSES[0])
        c.execute("DELETE FROM skips WHERE job_id=?", (job_id,))
        c.execute("UPDATE jobs SET state='new' WHERE id=?", (job_id,))
    else:
        if status in APPLIED_STATUSES or r["state"] == "applied":
            return dict(ok=False, error="This application is already submitted, so it can't be skipped.")
        if status in FILLED_STATUSES:
            track("SKIPPED")
        c.execute("INSERT OR REPLACE INTO skips VALUES(?,?,?)", (job_id, status if status in FILLED_STATUSES else "", now()))
        c.execute("UPDATE jobs SET state='dismissed' WHERE id=?", (job_id,))
    c.commit()
    return dict(ok=True)


def release_guards(run=subprocess.run):
    """Turns off the fillers' submit guard on every tab once a fill ends, however it ended: the guard must never
    outlive the filler, or his own click on Submit does nothing. Returns the addresses of tabs where a click on a
    submit button is still being blocked (there should never be any). Never raises."""
    try:
        r = run([NODE, os.path.join(scoring.JOBSEARCH, "cdp_run.js"), os.path.join(D, "apply", "release_guard.js")], cwd=scoring.JOBSEARCH, capture_output=True, text=True, timeout=40)
        m = re.search(r"GUARD (\{.*\})", getattr(r, "stdout", "") or "")
        return json.loads(m.group(1)).get("blocked", []) if m else []
    except (subprocess.SubprocessError, OSError, ValueError):
        return []


def ensure_cover(job, name, out, cover, run=subprocess.run):
    """The cover letter PDF of a prepared job, written now when an earlier Prepare left none. cover_letter.py builds it
    from the same verified paragraphs every time (no AI call). Returns whether the file exists."""
    if os.path.exists(cover):
        return True
    jd = os.path.join(out, name + ".jd.txt")
    if os.path.exists(jd):
        try:
            run([sys.executable, os.path.join(scoring.JOBSEARCH, "cover_letter.py"), job["company"], job["title"], jd, name],
                env=dict(os.environ, TAILOR_OUT=out), capture_output=True, timeout=90)
        except (subprocess.SubprocessError, OSError):
            pass
    return os.path.exists(cover)


def resume_readback(job, pdf, run=subprocess.run):
    """After a fill: the resume on the form must be this job's tailored one. Uber's Oracle form (2026-12-13) was
    reported filled while it still held a resume uploaded months earlier. Read-only; returns lines for "needs you".
    A wrong file starts with "!!" (the batch then doesn't count the form as filled); a failure here never fails the fill."""
    try:
        r = json.loads(run([NODE, os.path.join(D, "apply", "resume_check.mjs"), job_tab_key(job), pdf], capture_output=True, text=True, timeout=30).stdout or "{}")
    except (ValueError, subprocess.SubprocessError, OSError):
        r = {}
    st = r.get("status")
    if st == "ours":
        return []
    if st == "other":
        return [f"!! Wrong resume on the form: it holds \"{(r.get('found') or ['another file'])[0][:80]}\", not the one tailored for this job ({os.path.basename(pdf)}). Replace it before submitting."]
    return [f"?? Couldn't confirm the tailored resume is attached ({r.get('error') or 'no resume file name shows on the page'}). Check the resume box before submitting."]


def cover_readback(job, cover, run=subprocess.run):
    """After a fill: the cover letter must be on the form (Skanda, 2026-11-17: on every form, never left out).
    apply/cover_check.cjs attaches the prepared PDF when a box takes one and holds none, then reads the box back.
    Returns one line saying what happened; a miss starts with "!!". A failure here never fails the fill."""
    name = os.path.basename(cover)
    try:
        r = json.loads(run([NODE, os.path.join(D, "apply", "cover_check.cjs"), job_tab_key(job), cover], capture_output=True, text=True, timeout=90).stdout or "{}")
    except (ValueError, subprocess.SubprocessError, OSError):
        r = {}
    st, box = r.get("status"), (r.get("box") or "").strip()[:70]
    if st == "attached":
        return [f'Cover letter attached to "{box}": {name}.']
    if st == "pasted":
        return [f'Cover letter pasted as text into "{box}" (this form has no upload box for one). Read it there before you submit.']
    if st == "already":
        return [f'Cover letter is on the form ("{box}": {r.get("file") or name}).']
    if st == "no_box":
        return ["This page of the form has no place for a cover letter (no upload box and no text box that asks for one), so none was added."]
    if st == "no_file":
        return ["!! No cover letter is prepared for this job, so none was attached. Press Prepare again, then Fill."]
    if st == "failed":
        return [f'!! Cover letter NOT attached: "{box}" takes one, but the upload didn\'t stick. Attach {cover} yourself before you submit.']
    return [f"?? Cover letter not checked ({r.get('error') or 'the check did not run'}). Look for a cover letter box before you submit; the file is {cover}."]


def visa_readback(job, run=subprocess.run):
    """After a fill, reads every visa / work-authorization answer on the tab and compares it with the standing answers.
    Wrong ones go to the top of what's left for the user. Read-only; a failure here never fails the fill."""
    key = job_tab_key(job)
    try:
        r = json.loads(run([NODE, os.path.join(D, "apply", "visa_check.mjs"), key], capture_output=True, text=True, timeout=25).stdout or "{}")
    except (ValueError, subprocess.SubprocessError, OSError):
        r = {"error": "read-back didn't run"}
    if r.get("error"):
        return dict(checked=[], lines=[f"?? Visa answers not read back ({r['error']}). Check them yourself before submitting."])
    checked = r.get("checked", [])
    lines = [f"!! WRONG visa answer: \"{c['question'][:110]}\" is \"{c['answer']}\", should be {c['expected']}. Fix it before submitting." for c in checked if c["status"] == "wrong"]
    lines += [f"?? Visa question left blank: \"{c['question'][:110]}\" (your answer: {c['expected']})" for c in checked if c["status"] == "blank"]
    ok = sum(c["status"] == "ok" for c in checked)
    if ok and not lines:
        lines.append(f"Visa answers read back: all {ok} match your standing answers.")
    if checked:  # keep the last read-back that saw visa questions (Workday shows them on a later step)
        c = db()
        c.execute("INSERT OR REPLACE INTO visa_checks VALUES(?,?,?)", (job["id"], now(), json.dumps(dict(checked=checked, lines=lines))))
        c.commit()
    return dict(checked=checked, lines=lines)


def job_tab_key(job):
    """What finds the job's application tab: the tab id the general filler saved, else a piece of the posting URL."""
    target = fill_target_for(job, resolve=False)
    if target and target[0] == "generic":
        try:
            with open(os.path.join(D, "data", "fill_tabs.json")) as f:
                tabs = json.load(f)
            tid = tabs.get(target[1]) or tabs.get(job["url"])
            if tid:
                return "tid:" + tid
        except (OSError, ValueError):
            pass
    return tab_key((own_site_url(job) or job["url"]) if urlparse_board(job["url"]) in ASHBY_OWN_SITE else job["url"])


# ---------- learning from the review (learn.py): what Radar filled vs what Skanda leaves on the form ----------
REVIEWING = {}  # job id -> thread re-reading the open tab while Skanda reviews it
REVIEW_POLL, REVIEW_HOURS = 15, 4


def snapshot(job, run=subprocess.run):
    """Every question and current answer on the job's open tab, or None when the tab can't be read."""
    try:
        r = json.loads(run([NODE, os.path.join(D, "apply", "form_snapshot.mjs"), job_tab_key(job)], capture_output=True, text=True, timeout=30).stdout or "{}")
    except (ValueError, subprocess.SubprocessError, OSError):
        return None
    return None if r.get("error") else r.get("fields", [])


def use_lessons(job, fields, run=subprocess.run):
    """Fills this form's questions that Skanda answered himself on earlier reviews. Returns lines for "needs you"."""
    c = db()
    todo = learn.answers_for(fields, learn.bank(c, job["company"]))
    if not todo:
        return []
    r = apply_answers(job, [{k: a[k] for k in ("id", "label", "answer", "replace", "choices") if k in a} for a in todo], run=run)
    if r.get("error") or not r.get("filled"):
        return []
    failed = " ".join(r.get("failed") or [])
    lines = []
    for a in todo:
        if a["label"][:40] in failed:
            continue
        l = a["lesson"]
        what = "replaced Radar's usual answer" if a["replace"] else "filled"
        lines.append(f"Learned: {what} \"{a['label'][:90]}\" with your answer \"{', '.join(a['choices']) if a.get('choices') else a['answer']}\" (from your {l['company']} review). Check it.")
    return lines


def apply_answers(job, answers, run=subprocess.run):
    """Fills the listed fields on the job's tab; returns the page's { filled, failed } or {}."""
    try:
        return json.loads(run([NODE, os.path.join(D, "apply", "form_snapshot.mjs"), job_tab_key(job), "--apply"], input=json.dumps(answers), capture_output=True, text=True, timeout=150).stdout or "{}")
    except (ValueError, subprocess.SubprocessError, OSError):
        return {}


US_PERSON = re.compile(r"u\.?s\.? person", re.I)


def used_resume_html(job):
    """The resume text to answer from: the tailored one when it exists, else the master resume (a master-resume fill
    has no tailored file; without this the leftover questions were silently skipped, Glean 2026-11-29)."""
    name, out, _ = prep_paths(job)
    for h in (prep_files(name, out)[0], prep_files(name, os.path.join(out, "master"))[0], MASTER_HTML):
        if os.path.exists(h):
            return h
    return MASTER_HTML


NO_SPONSOR = re.compile(r"\b(not|never|won['’]?t|don['’]?t|doesn['’]?t)\s+(currently\s+|ever\s+|now\s+)?(require|need)\b[^.;]*\bsponsor|\bwithout\b[^.;,]{0,40}\bsponsor|\bno\s+(visa\s+|employer\s+)?sponsorship\b", re.I)
CLAIMS_STATUS = re.compile(r"\b(citizen|permanent resident|green card)\b", re.I)
DENIES_STATUS = re.compile(r"\b(not|non)\b[^.]*\b(citizen|permanent resident|green card)", re.I)


def standing_option(options, exp):
    """The option that states a standing visa answer, or None when no single option does.
    Options are matched by their first word ("No", "No - never", not "None of the above"), then any that says more than
    he can say is dropped: "Yes, and I will not require sponsorship now or in the future" starts with Yes and was picked
    on Temporal's form (2026-12-13). When several different options are still left, none is picked: he chooses."""
    hits = [o for o in options if re.match(rf"{exp}\b", o.strip(), re.I)]
    hits = [o for o in hits if not NO_SPONSOR.search(o) and not (CLAIMS_STATUS.search(o) and not DENIES_STATUS.search(o))]
    bare = [o for o in hits if o.strip().lower() == exp.lower()]
    if bare:
        return bare[0]
    return hits[0] if len(set(hits)) == 1 else None


def finish_form(job, fields, run=subprocess.run, sponsor=None, ask_claude=True, resume_html=None):
    """Answers what a site's own filler left blank. Visa and work-authorization questions get the standing answers
    (only with the data/answer_sponsorship opt-in); other questions go to Claude with the profile, the resume and the
    lessons, which leaves anything they don't state. Consent boxes, export-control, clearance and salary stay blank.
    Returns lines for "needs you"."""
    sponsor = os.path.exists(os.path.join(D, "data", "answer_sponsorship")) if sponsor is None else sponsor
    blank = [f for f in fields if not (f.get("value") or "").strip() and f.get("type") not in ("file", "checkbox", "date part", "password") and f.get("label")]
    if not blank:
        return []
    todo, ask, left = [], [], []
    for f in blank:
        exp = f.get("expected")
        if exp:
            opt = standing_option(f.get("options") or [], exp)
            if sponsor and opt and f["type"] in ("radio", "select"):
                todo.append(dict(id=f["id"], label=f["label"], answer=opt, standing=True))
            else:
                left.append((f, f"your standing answer is {exp}"))
        elif not ask_claude:
            continue  # the general filler already asked Claude about this field; only standing visa answers are added
        elif US_PERSON.search(f["label"]) and sponsor:
            ask.append(dict(f, standing=True))  # the profile holds his standing "U.S. person" answer
        elif learn.NEVER.search(f["label"]):
            left.append((f, "signature, export-control, citizenship, clearance or salary question: yours to answer"))
        else:
            ask.append(f)
    if ask:
        html = resume_html or used_resume_html(job)
        with open(PROFILE_MD) as fh:
            profile = fh.read() + learn.prompt_block(learn.bank(db(), job["company"]))
        payload = dict(fields=[{k: f[k] for k in ("id", "label", "type", "options", "value") if f.get(k) is not None} for f in ask],
                       profile=profile, resume=html_text(html), company=job["company"], title=job["title"])
        try:
            got = json.loads(run([NODE, os.path.join(D, "apply", "answer_form.mjs")], input=json.dumps(payload), capture_output=True, text=True, timeout=300, cwd=D).stdout or "{}").get("answers") or []
        except (ValueError, subprocess.SubprocessError, OSError):
            got = []
        by_id = {a.get("id"): a for a in got}
        for f in ask:
            a = by_id.get(f["id"])
            if a and not a.get("leave") and (a.get("answer") or a.get("choices")):
                todo.append(dict(id=f["id"], label=f["label"], answer=a.get("answer", ""), choices=a.get("choices") or [], standing=bool(f.get("standing"))))
            else:
                left.append((f, (a or {}).get("reason") or "not answered"))
    lines = []
    if todo:
        r = apply_answers(job, todo, run=run)
        failed = " ".join(r.get("failed") or [])
        for a in todo:
            f = next(x for x in blank if x["id"] == a["id"])
            if r.get("filled") and a["label"][:40] not in failed:
                lines.append(f"Also filled: \"{a['label'][:90]}\" = \"{a['answer'] or ', '.join(a['choices'])}\". Check it.")
            else:
                left.append((f, "couldn't set the answer on the page"))
    lines += [f"?? Still blank: \"{f['label'][:110]}\" ({why[:120]})" for f, why in left]
    boxes = sum(1 for f in fields if f.get("type") == "checkbox" and not f.get("value")) if ask_claude else 0
    if boxes:
        lines.append(f"?? {boxes} tick box{'es' if boxes > 1 else ''} on this page left for you (consents and acknowledgements are yours to tick).")
    return lines


def after_fill(job, snap=None, use=None, watch=None, finish=None):
    """After any fill: put in the answers learned from earlier reviews, answer what is still blank (finish; None
    skips it, as after the general filler, which already asked Claude about every field), save what the form now
    holds as Radar's version, and start watching the tab for Skanda's edits. Never fails the fill."""
    snap, use, watch = snap or snapshot, use or use_lessons, watch or watch_review
    try:
        # Workday only accepts typed input (wdg/fill_all.js types with the keyboard). Text set from page code shows
        # in the box but Workday treats the field as empty, so here Radar only reads: no lessons, no finishing pass.
        if (fill_target_for(job, resolve=False) or ("",))[0] == "workday":
            use, finish = (lambda j, fl: []), None
        fields = snap(job)
        if fields is None:
            return []
        lines = use(job, fields)
        if lines:
            fields = snap(job) or fields
        if finish:
            more = finish(job, fields)
            if more:
                lines += more
                fields = snap(job) or fields
        c = db()
        learn.record(c, job["id"], fields, now(), radar=True)
        c.commit()
        watch(job)
        return lines
    except Exception as e:  # learning must never break filling
        return [f"?? Learning skipped on this form ({type(e).__name__})."]


def fill_running():
    try:
        with open(FILL_LOCK, "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


def review_tick(job, snap=None):
    """One read of the tab while Skanda reviews it: keep his latest answers and recompute the lessons.
    Returns False when the tab is gone."""
    if fill_running():
        return True  # values change under Radar's own fill; read again later
    fields = (snap or snapshot)(job)
    if fields is None:
        return False
    if fields:
        c = db()
        learn.record(c, job["id"], fields, now())
        learn.relearn(c, job, now())
        c.commit()
    return True


def watch_review(job, poll=REVIEW_POLL, hours=REVIEW_HOURS):
    old = REVIEWING.get(job["id"])
    if old and old.is_alive():
        return old

    def run():
        end, misses = time.time() + hours * 3600, 0
        while time.time() < end and misses < 4:
            time.sleep(poll)
            try:
                misses = 0 if review_tick(job) else misses + 1
            except Exception:
                misses += 1
        REVIEWING.pop(job["id"], None)

    t = threading.Thread(target=run, daemon=True, name="review-" + job["id"])
    REVIEWING[job["id"]] = t
    t.start()
    return t


def lessons_view():
    c = db()
    forgot = {(r[0], learn.norm(r[1])) for r in c.execute("SELECT key, yours FROM lessons_forgotten")}
    out = []
    for r in c.execute("SELECT * FROM lessons ORDER BY at DESC"):
        l = dict(r)
        if (l["key"], learn.norm(l["yours"])) in forgot:
            continue
        l["auto"] = learn.usable(l)
        l["visa"] = bool(learn.NEVER.search(l["label"]))
        out.append(l)
    return out


def forget_lesson(key, yours):
    c = db()
    c.execute("INSERT OR REPLACE INTO lessons_forgotten VALUES(?,?,?)", (key, yours, now()))
    c.commit()
    return dict(ok=True)


def last_visa_check(job_id):
    r = db().execute("SELECT at, result FROM visa_checks WHERE id=?", (job_id,)).fetchone()
    return dict(json.loads(r["result"]), at=r["at"]) if r else None


def tab_key(url):
    """A piece of the posting URL that also appears in its application tab's URL."""
    m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", url)  # Ashby, Lever
    if m:
        return m.group(0)
    m = re.search(r"(?:token=|/jobs/|gh_jid=)(\d{6,})", url)  # Greenhouse
    if m:
        return "token=" + m.group(1)
    if "myworkdayjobs.com" in url:
        return wd_key(url)
    return url.split("?")[0].split("#")[0]


def job_for_link(request, job):
    """A job link pasted into the box means "write into that job's form", not the one selected on screen."""
    m = re.search(r"https?://\S+", request or "")
    if not m:
        return job, request
    link = m.group(0).rstrip(".,)")
    rest = (request[:m.start()] + request[m.end():]).strip()
    c = db()
    for cand in {link, re.sub(r"/application/?$", "", link), link.split("?")[0]}:
        r = c.execute("SELECT id FROM jobs WHERE url=? UNION SELECT id FROM job_urls WHERE url=?", (cand, cand)).fetchone()
        if r:
            return job_row(r["id"]), rest
    return job, request


def form_write(job, request="", run=subprocess.run):
    """Claude answers the open text questions in the job's application tab, from the fact bank and resume, and types them in.
    Returns what it wrote so the user can review it. Nothing is clicked, so nothing is submitted."""
    key = job_tab_key(job)  # company-site forms often live at another address than the posting: use the tab Radar filled
    read = run([NODE, os.path.join(D, "apply", "tab_text.mjs"), "read", key], capture_output=True, text=True, timeout=40)
    try:
        got = json.loads(read.stdout)
    except ValueError:
        return dict(ok=False, error="Couldn't read the application tab.")
    if got.get("error"):
        return dict(ok=False, error=got["error"])
    redo = bool(re.search(r"\b(rewrite|redo|again|shorter|longer|change|improve)\b", request or "", re.I))
    qs = [dict(id=q["id"], label=q["label"], max=q.get("max") or 0) for q in got.get("questions", []) if redo or not (q.get("value") or "").strip()]
    if not qs:
        return dict(ok=True, answers=[], note="No empty text questions in the open tab. Ask to \"rewrite\" to redo filled ones.")
    name, out, _ = prep_paths(job)
    html = prep_files(name, out)[0]
    resume_html = open(html).read() if os.path.exists(html) else (open(MASTER_HTML).read() if os.path.exists(MASTER_HTML) else "")
    resume = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<style.*?</style>", " ", resume_html, flags=re.S)))
    fact_path = os.path.join(D, "data", "fact_bank.md")
    facts = open(fact_path).read() if os.path.exists(fact_path) else ""
    payload = dict(questions=qs, request=request or "", company=job["company"], title=job["title"], jd=job.get("text") or "", facts=facts, resume=resume)
    w = run([NODE, os.path.join(D, "apply", "form_writer.mjs")], input=json.dumps(payload), capture_output=True, text=True, timeout=300, cwd=D)
    try:
        res = json.loads(w.stdout)
    except ValueError:
        return dict(ok=False, error="Claude didn't answer: " + (w.stderr or "")[-200:])
    if res.get("error"):
        return dict(ok=False, error=res["error"])
    answers = [a for a in res.get("answers", []) if a.get("id") in {q["id"] for q in qs}]
    todo = [dict(id=a["id"], answer=a["answer"]) for a in answers if not a.get("leave") and a.get("answer")]
    f = run([NODE, os.path.join(D, "apply", "tab_text.mjs"), "fill", key], input=json.dumps(todo), capture_output=True, text=True, timeout=40)
    try:
        filled = {x["id"] for x in json.loads(f.stdout).get("filled", [])}
    except ValueError:
        filled = set()
    label = {q["id"]: q["label"] for q in qs}
    return dict(ok=True, answers=[dict(question=label[a["id"]], answer=a.get("answer", ""), filled=a["id"] in filled, left=bool(a.get("leave")), reason=a.get("reason", ""), facts=a.get("facts_used", [])) for a in answers])


# ---------- browser extension (extension/): the server answers forms; the extension fills the tab you're on ----------
EXT_TOKEN_FILE = os.path.join(D, "data", "ext_token")
# Personal files live outside the repo; see profile.example.md.
PROFILE_MD = os.environ.get("JR_PROFILE", os.path.join(scoring.JOBSEARCH, "gen", "profile.md"))


def applicant_prefix():
    """File-name prefix for resumes and cover letters, e.g. Skanda_Pandith: JR_NAME, else the profile's first name."""
    v = os.environ.get("JR_NAME", "").strip()
    if not v:
        try:
            with open(PROFILE_MD) as f:
                m = re.search(r"^- First name:\s*(.+)$", f.read(), re.M)
            v = m.group(1).strip() if m else ""
        except OSError:
            v = ""
    v = re.sub(r"[^A-Za-z0-9]+", "_", v).strip("_") or "Applicant"
    os.environ["JR_NAME"] = v  # helper scripts (prepare.mjs, fill_any.js, …) read it from the environment
    return v


APPLICANT = applicant_prefix()
MASTER_PDF = os.path.expanduser(os.environ.get("JR_MASTER_PDF", f"~/Downloads/{APPLICANT}_Resume_A_v2.pdf"))
MASTER_HTML = os.environ.get("JR_MASTER_HTML", os.path.join(scoring.JOBSEARCH, "resume_A_v2.html"))
LOGIN_SERVICE = "jobsearch-apply"


def ext_token():
    """A random secret shared only with the unpacked extension (extension/config.js, git-ignored)."""
    if not os.path.exists(EXT_TOKEN_FILE):
        os.makedirs(os.path.dirname(EXT_TOKEN_FILE), exist_ok=True)
        with open(EXT_TOKEN_FILE, "w") as f:
            f.write(os.urandom(24).hex())
    with open(EXT_TOKEN_FILE) as f:
        token = f.read().strip()
    cfg = os.path.join(D, "extension", "config.js")
    line = f'export const SERVER = "http://localhost:{PORT}";\nexport const TOKEN = "{token}";\n'
    with open(cfg, "a+") as f:
        f.seek(0)
        stale = f.read() != line
    if stale:
        with open(cfg, "w") as f:
            f.write(line)
    return token


def ext_jobs(page_url, page_title):
    """Prepared resumes, best match for the page first, then the master resume.
    The exact posting scores highest. On shared applicant-tracking hosts (jobs.ashbyhq.com, ...) the host
    alone says nothing, so the company's board in the path (/plaid/...) is compared instead."""
    base = lambda u: u.split("#")[0].split("?")[0].rstrip("/").lower()
    page, host = base(page_url), urlparse(page_url).netloc.lower()
    board = lambda u: (urlparse(u).path.strip("/").split("/") or [""])[0].lower()
    hay = re.sub(r"[^a-z0-9]", "", (page_url + " " + page_title).lower())
    words = set(re.findall(r"[a-z]{3,}", page_title.lower()))
    out = []
    for d in visible(db()):
        if not d["prepared"]:
            continue
        s = prep_status(d)
        if s.get("state") != "ready":
            continue
        ju, jh = base(d["url"]), urlparse(d["url"]).netloc.lower()
        exact = bool(ju) and (page.startswith(ju) or (urlparse(ju).path.strip("/") and ju.startswith(page)))
        same_site = jh == host and (not outreach.ATS_HOSTS.search(host) or board(d["url"]) == board(page_url))
        co = re.sub(r"[^a-z0-9]", "", d["company"].lower())
        score = 10 * exact + 3 * same_site + 2 * (bool(co) and co in hay) + len(words & set(re.findall(r"[a-z]{3,}", d["title"].lower()))) / 4
        name, out_dir, _ = prep_paths(d)
        _, pdf, cover = prep_files(name, out_dir)
        ats = "" if s.get("passed") else f" (ATS {s.get('ats_after', 0):.0f})"
        out.append(dict(id=d["id"], label=f"{d['company']} · {d['title']}{ats}", match=round(score, 2),
                        files=dict(resume=os.path.basename(pdf), cover=os.path.basename(cover))))
    out.sort(key=lambda x: -x["match"])
    return out + [dict(id="", label="Master resume (not tailored)", match=0, files=dict(resume=os.path.basename(MASTER_PDF), cover=""))]


def ext_paths(job_id):
    """Resume HTML, resume PDF and cover letter PDF for a job id, or the master resume for ''."""
    job = job_row(job_id) if job_id else None
    if not job:
        return MASTER_HTML, MASTER_PDF, None, None
    name, out, _ = prep_paths(job)
    return (*prep_files(name, out), job)


def html_text(path):
    with open(path) as f:
        t = re.sub(r"<style[\s\S]*?</style>", "", f.read(), flags=re.I)
    t = re.sub(r"</(p|li|h\d|div)>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t).replace("&amp;", "&")
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", t)).strip()


def resume_entries(path):
    """How many jobs and degrees the resume lists, so the extension can press Add that many times."""
    with open(path) as f:
        h = f.read()
    def count(heading):
        part = (re.split(rf"<h2>\s*{heading}\s*</h2>", h, flags=re.I)[1:] or [""])[0].split("<h2>")[0]
        return len(re.findall(r'<span class="l">', part))
    return dict(work=count("Work Experience"), education=count("Education"))


def ext_answer(b):
    html, _, _, job = ext_paths(b.get("job_id", ""))
    with open(PROFILE_MD) as f:
        profile = f.read() + learn.prompt_block(learn.bank(db(), job["company"] if job else b.get("company", "")))
    payload = dict(fields=b.get("fields", []), profile=profile, resume=html_text(html),
                   company=job["company"] if job else b.get("company", ""), title=job["title"] if job else b.get("title", ""))
    p = subprocess.run([NODE, os.path.join(D, "apply", "answer_form.mjs")], input=json.dumps(payload), capture_output=True, text=True, timeout=300, cwd=D)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return dict(error=(p.stderr or "no answer")[-300:])


def ext_file(job_id, kind):
    _, pdf, cover, _ = ext_paths(job_id)
    path = cover if kind == "cover" else pdf
    if not path or not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return dict(name=os.path.basename(path), b64=base64.b64encode(f.read()).decode())


def ext_login():
    """The job-site login saved in macOS Keychain (service jobsearch-apply). Sent only to the extension."""
    attrs = subprocess.run(["security", "find-generic-password", "-s", LOGIN_SERVICE], capture_output=True, text=True).stdout
    email = re.search(r'"acct"<blob>="([^"]+)"', attrs)
    pw = subprocess.run(["security", "find-generic-password", "-s", LOGIN_SERVICE, "-w"], capture_output=True, text=True).stdout.rstrip("\n")
    if not (email and pw):
        return dict(error=f"No login saved in Keychain. Add one with: security add-generic-password -a YOUR_EMAIL -s {LOGIN_SERVICE} -w")
    return dict(email=email.group(1), password=pw)


def ext_filled(job_id):
    job = job_row(job_id) if job_id else None
    if not job:
        return dict(ok=True)
    status = prep_status(job)
    rows = csv.DictReader(open(os.path.join(scoring.JOBSEARCH, "applications.csv")))
    if not any(r["company"] == job["company"] and r["role"] == job["title"] for r in rows):
        subprocess.run([sys.executable, TRACKER, "add", dt.date.today().isoformat(), job["company"], job["title"], "FILLED - TAB OPEN", prep_paths(job)[1], f"ATS {status.get('ats_after')}; filled by the Job Radar extension"], capture_output=True, timeout=20)
    threading.Thread(target=after_fill, args=(job,), daemon=True).start()  # baseline + review watch, off the request
    return dict(ok=True)


# ---------- recruiter outreach (outreach.py): Apollo lookups, Claude drafts, sending only on the user's click ----------
def sender_name():
    with open(PROFILE_MD) as f:
        m = re.search(r"^- First name:\s*(.+)$", f.read(), re.M)
    return os.environ.get("JR_SENDER_NAME") or (m.group(1).strip() if m else "")


def outreach_view(job):
    c = db()
    return dict(domain=outreach.guess_domain(job["company"], job["url"]), contacts=outreach.contacts(c, job),
                sent=[h for h in outreach.history(c) if h["job_id"] == job["id"]], max_per_day=outreach.MAX_SENDS_PER_DAY)


def outreach_draft(job, person_id, attach):
    c = db()
    contact = c.execute("SELECT * FROM contacts WHERE person_id=?", (person_id,)).fetchone()
    if not contact or not contact["email"]:
        return dict(error="Reveal the recruiter's email first.")
    html, pdf, _, _ = ext_paths(job["id"])
    if not os.path.exists(html):
        html, pdf = MASTER_HTML, MASTER_PDF
    with open(os.path.join(D, "data", "fact_bank.md")) as f:
        facts = f.read()
    with open(os.path.join(D, "data", "profile.json")) as f:
        never = json.load(f).get("never_claim", [])
    with open(PROFILE_MD) as f:
        profile = f.read()
    payload = dict(factBank=facts, neverClaim=never, profile=profile, resume=html_text(html), jd=job["text"] or "", company=job["company"], title=job["title"],
                   url=job["url"], recruiter=dict(name=contact["name"] or contact["first_name"], title=contact["title"]), attach=bool(attach and os.path.exists(pdf)))
    p = subprocess.run([NODE, os.path.join(D, "apply", "outreach_draft.mjs")], input=json.dumps(payload), capture_output=True, text=True, timeout=180, cwd=D)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return dict(error=(p.stderr or "no draft")[-300:])


def ddds_catalog():
    try:
        with open(os.path.join(D, "ddds.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return dict(plan=[], lessons={}, breadth=[], error="ddds.json is missing; run python3 tools/ddds_catalog.py")


def study_quiz(lesson_id, fresh=False):
    """Interview questions for one Daily Dose lesson; cached so each lesson costs one Claude call."""
    c = db()
    row = c.execute("SELECT data FROM study_quiz WHERE id=?", (lesson_id,)).fetchone()
    if row and not fresh:
        return json.loads(row["data"])
    cat = ddds_catalog()
    lesson = cat["lessons"].get(lesson_id) or next((a for a in cat.get("breadth", []) if a["id"] == lesson_id), None)
    if not lesson:
        return dict(error="Unknown lesson")
    payload = dict(course=lesson["course"], part=lesson.get("part"), title=lesson["title"])
    p = subprocess.run([NODE, os.path.join(D, "apply", "study_quiz.mjs")], input=json.dumps(payload), capture_output=True, text=True, timeout=180, cwd=D)
    try:
        out = json.loads(p.stdout)
    except ValueError:
        return dict(error=(p.stderr or "no questions")[-300:])
    if out.get("questions"):
        c.execute("INSERT OR REPLACE INTO study_quiz VALUES(?,?,?)", (lesson_id, json.dumps(out), dt.datetime.now(dt.timezone.utc).isoformat()))
        c.commit()
    return out


def outreach_send(job, b):
    c = db()
    contact = c.execute("SELECT * FROM contacts WHERE person_id=?", (b.get("person_id"),)).fetchone()
    _, pdf, _, _ = ext_paths(job["id"])
    if not os.path.exists(pdf):
        pdf = MASTER_PDF
    try:
        return outreach.send(c, job, dict(contact) if contact else None, str(b.get("subject", "")), str(b.get("body", "")),
                             attachment=pdf if b.get("attach") and os.path.exists(pdf) else None, sender_name=sender_name(), allow_unverified=bool(b.get("allow_unverified")))
    except (outreach.smtplib.SMTPAuthenticationError, outreach.imaplib.IMAP4.error) as e:
        return dict(ok=False, error=f"Gmail rejected the app password saved as job-radar-gmail ({e}). Make a new one at myaccount.google.com/apppasswords and save it again.")
    except Exception as e:  # other SMTP and IMAP errors go back to the page as text
        return dict(ok=False, error=f"Gmail refused: {e}")


# ---------- hiring posts saved from the browser (extension/post.js): one post per click, nothing is crawled ----------
POST_AT = re.compile(r"(?:\bat|@)\s+([A-Z0-9][A-Za-z0-9&.'\- ]{1,38}?)(?=\s*(?:[|•·,;(\n]|$|\s-\s|\bis\b|\bwe\b))")
POST_HIRING = re.compile(r"\b([A-Z][A-Za-z0-9&.'\-]*(?: [A-Z][A-Za-z0-9&.'\-]*){0,2}) is (?:hiring|growing|looking for)|(?:hiring|join us|roles?|openings?|team) (?:at|@) ([A-Z][A-Za-z0-9&.'\-]*(?: [A-Z][A-Za-z0-9&.'\-]*){0,2})")


def post_company(headline, text, known):
    """Best guess at the company a hiring post is about. `known` is Radar's company names.
    The author's headline ('Engineering Manager at Stripe') is trusted before the post text."""
    names = sorted((k for k in known if len(outreach.company_key(k)) >= 4), key=len, reverse=True)
    named = lambda hay: next((k for k in names if re.search(r"(?<![A-Za-z0-9])" + re.escape(k) + r"(?![A-Za-z0-9])", hay, re.I)), "")
    at = POST_AT.search(headline or "")
    hiring = POST_HIRING.search(text or "")
    return (named(headline or "") or (at.group(1).strip() if at else "") or named(text or "")
            or ((hiring.group(1) or hiring.group(2)).strip() if hiring else ""))


def post_matches(c, company, text, limit=6):
    """Radar jobs at that company, the ones whose title words appear in the post first."""
    key = outreach.company_key(company)
    if not key:
        return []
    words = set(re.findall(r"[a-z]{3,}", (text or "").lower()))
    rank = {"now": 0, "strong": 1, "filled": 2, "other": 3, "applied": 4, "blocked": 5, "skipped": 6}
    out = []
    for d in visible(c):
        if outreach.company_key(d["company"]) != key:
            continue
        tw = set(re.findall(r"[a-z]{3,}", d["title"].lower()))
        out.append(((-len(tw & words), -(len(tw & words) / max(len(tw), 1))), rank.get(d["bucket"], 9), -(d["score"] or 0),
                    dict(id=d["id"], title=d["title"], url=d["url"], bucket=d["bucket"], score=d["score"], location=d["location"])))
    return [m for *_, m in sorted(out, key=lambda t: t[:3])[:limit]]


def post_view(c, r):
    return dict(id=r["id"], url=r["url"], author=r["author"], headline=r["headline"], text=r["text"], links=json.loads(r["links"] or "[]"),
                company=r["company"], at=r["at"], matches=post_matches(c, r["company"], r["text"]))


def save_post(b):
    """Keeps one post the user clicked on. Saving the same post again updates it."""
    clean = lambda v, n: re.sub(r"[ \t]+", " ", str(v or "")).strip()[:n]
    text = re.sub(r"\n{3,}", "\n\n", clean(b.get("text"), 8000))
    if len(text) < 20:
        return dict(error="No post text found. Select the post's text with the mouse, then click the icon again.")
    url = clean(b.get("url"), 500)
    url = url if re.match(r"https://", url) else ""
    links = [u for u in dict.fromkeys(clean(u, 500) for u in (b.get("links") or [])[:40]) if re.match(r"https?://", u)][:20]
    c = db()
    pid = hashlib.sha1((url or text[:300]).encode()).hexdigest()[:16]
    author, headline = clean(b.get("author"), 120), clean(b.get("headline"), 300)
    company = post_company(headline, text, [r[0] for r in c.execute("SELECT DISTINCT company FROM jobs")])[:120]
    old = c.execute("SELECT company FROM posts WHERE id=?", (pid,)).fetchone()
    c.execute("INSERT OR REPLACE INTO posts VALUES(?,?,?,?,?,?,?,?)", (pid, url, author, headline, text, json.dumps(links), (old and old["company"]) or company, now()))
    c.commit()
    v = post_view(c, c.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone())
    return dict(ok=True, again=bool(old), **v)


def posts_list():
    c = db()
    return [post_view(c, r) for r in c.execute("SELECT * FROM posts ORDER BY at DESC")]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, ctype="application/json", code=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            return self.reply(open(os.path.join(D, "web", "index.html"), "rb").read(), "text/html; charset=utf-8")
        if u.path == "/posts":
            return self.reply(open(os.path.join(D, "web", "posts.html"), "rb").read(), "text/html; charset=utf-8")
        c = db()
        if u.path == "/api/jobs":
            return self.reply(visible(c))
        if u.path == "/api/study":
            return self.reply([r["id"] for r in c.execute("SELECT id FROM study")])
        if u.path == "/api/brands":
            return self.reply(brands())
        if u.path == "/api/inbox":
            return self.reply(inbox_state())
        if u.path == "/api/ddds":
            return self.reply(dict(ddds_catalog(), quizzed=[r["id"] for r in c.execute("SELECT id FROM study_quiz")]))
        if u.path == "/api/tracker":
            return self.reply(tracker_list())
        if u.path == "/api/posts":
            return self.reply(posts_list())
        if u.path == "/api/status":
            s = c.execute("SELECT at,status,total,new FROM scans ORDER BY at DESC LIMIT 1").fetchone()
            return self.reply(dict(scan=dict(s, status=json.loads(s["status"])) if s else None, pipeline=pipeline(), scanning=scanning(), weights=scoring.WEIGHTS, resting=sources.cooldowns()))
        if u.path == "/api/health":
            return self.reply(health())
        if u.path == "/api/outreach":
            q = parse_qs(u.query)
            job = job_row(q.get("id", [""])[0]) or (outreach.company_job(q["company"][0]) if q.get("company", [""])[0].strip() else None)
            return self.reply(outreach_view(job) if job else {"error": "unknown job"})
        if u.path == "/api/outreach/lists":
            try:
                return self.reply(dict(lists=outreach.lists(), companies=outreach.saved_companies(db())))
            except RuntimeError as e:
                return self.reply({"error": str(e), "companies": outreach.saved_companies(db())})
        if u.path == "/api/outreach/history":
            return self.reply(outreach.history(db()))
        if u.path == "/api/followups":
            return self.reply(followups())
        if u.path == "/api/prep_bank":
            try:
                with open(os.path.join(D, "data", "prep_bank.json"), "rb") as fh:
                    return self.reply(fh.read())
            except OSError:
                return self.reply({"v": "", "rounds": {}, "companies": {"companies": []}})
        if u.path == "/api/referral_contacts":
            return self.reply(referral_contacts(c))
        if u.path == "/api/referrals":
            return self.reply([dict(r) for r in c.execute("SELECT company,role,at,person,link,status,note FROM referrals ORDER BY at DESC")])
        if u.path == "/api/report":
            return self.reply(report())
        if u.path == "/api/companies":
            return self.reply(sponsor_companies(visible(c)))
        if u.path == "/api/batch":
            return self.reply(batch_state())
        if u.path == "/api/fill_issues":
            return self.reply({"kinds": FILL_ISSUE_KINDS, "issues": fill_issues()})
        if u.path == "/api/career_sites":
            return self.reply(career_sites())
        if u.path == "/api/prep":
            job = job_row(parse_qs(u.query).get("id", [""])[0])
            return self.reply(prep_status(job) if job else {"state": "none"})
        if u.path == "/api/pdf":
            job = job_row(parse_qs(u.query).get("id", [""])[0])
            status = prep_status(job) if job else {}
            if status.get("state") == "ready" and os.path.exists(status["pdf"]):
                return self.reply(open(status["pdf"], "rb").read(), "application/pdf")
        self.reply({"error": "not found"}, code=404)

    def do_POST(self):
        origin = self.headers.get("Origin", "")
        if self.path.startswith("/api/ext/"):
            # Only the unpacked extension knows the token; pages on other sites can't call these.
            if not origin.startswith("chrome-extension://") or not hmac.compare_digest(self.headers.get("X-JR-Token", ""), ext_token()):
                return self.reply({"error": "forbidden"}, code=403)
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            route = self.path[len("/api/ext/"):]
            if route == "jobs":
                return self.reply(ext_jobs(b.get("url", ""), b.get("title", "")))
            if route == "answer":
                return self.reply(ext_answer(b))
            if route == "file":
                return self.reply(ext_file(b.get("job_id", ""), b.get("kind", "resume")) or {"error": "no file"})
            if route == "entries":
                return self.reply(resume_entries(ext_paths(b.get("job_id", ""))[0]))
            if route == "login":
                return self.reply(ext_login())
            if route == "post":
                return self.reply(save_post(b))
            if route == "filled":
                return self.reply(ext_filled(b.get("job_id", "")))
            return self.reply({"error": "not found"}, code=404)
        if origin and not re.fullmatch(r"http://(localhost|127\.0\.0\.1):\d+", origin):
            return self.reply({"error": "forbidden"}, code=403)
        if self.path == "/api/scan":
            wait = hours_until_next_scan()
            if wait:
                return self.reply({"started": False, "error": f"Scans run at most every {MIN_HOURS_BETWEEN_SCANS} hours, to stay polite to job sites. Next one in {wait:.1f} hours."})
            subprocess.Popen([sys.executable, os.path.abspath(__file__), "scan", "--no-notify"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return self.reply({"started": True})
        if self.path == "/api/state":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if b.get("state") not in ("new", "saved", "dismissed", "applied"):
                return self.reply({"error": "bad state"}, code=400)
            c = db()
            r = c.execute("SELECT company,title,state FROM jobs WHERE id=?", (b.get("id"),)).fetchone()
            if not r:
                return self.reply({"error": "unknown job"}, code=404)
            if b["state"] == "applied" and r["state"] != "applied":
                row = scoring.tracker_row(r["company"], r["title"], scoring.tracker_rows())
                args = ["set", row["company"], "=" + row["role"], "SUBMITTED"] if row else ["add", dt.date.today().isoformat(), r["company"], r["title"], "SUBMITTED", "", "marked in Job Radar"]
                subprocess.run([sys.executable, TRACKER] + args, capture_output=True, timeout=20)
            c.execute("UPDATE jobs SET state=? WHERE id=?", (b["state"], b["id"]))
            c.commit()
            return self.reply({"ok": True})
        if self.path == "/api/fill_issue":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            r = fill_issue(b.get("id") or "", b.get("company"), b.get("role"), b.get("kind"), b.get("note"), undo=bool(b.get("undo")))
            return self.reply(r, code=200 if r.get("ok") else 400)
        if self.path == "/api/skip":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            r = skip_job(b.get("id"), undo=bool(b.get("undo")))
            return self.reply(r, code=200 if r.get("ok") else 400)
        if self.path == "/api/study":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            c = db()
            c.execute("INSERT OR IGNORE INTO study VALUES(?)" if b.get("done") else "DELETE FROM study WHERE id=?", (str(b.get("id"))[:80],))
            c.commit()
            return self.reply({"ok": True})
        if self.path == "/api/brand_note":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            co, wlb = str(b.get("company") or "")[:120], str(b.get("wlb") or "")
            if not co or (wlb and wlb not in WLB):
                return self.reply({"error": "bad request"}, code=400)
            c = db()
            c.execute("INSERT OR REPLACE INTO brand_notes VALUES(?,?,?,?)", (co, wlb, str(b.get("note") or "")[:300], now()))
            c.commit()
            return self.reply({"ok": True})
        if self.path == "/api/inbox/check":
            return self.reply(inbox_sync())
        if self.path in ("/api/inbox/undo", "/api/inbox/accept", "/api/inbox/dismiss"):
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            c, mid = db(), str(b.get("msg_id", ""))
            if self.path.endswith("undo"):
                inbox_undo(c, mid)
            elif self.path.endswith("dismiss"):
                c.execute("UPDATE inbox SET state='dismissed' WHERE msg_id=?", (mid,))
                c.commit()
            else:
                co, role, kind = str(b.get("company") or ""), str(b.get("role") or ""), str(b.get("kind") or "")
                if not co or not role or kind not in inbox.KINDS:
                    return self.reply({"error": "Pick the application this email is about"}, code=400)
                ch = inbox_record(c, None, co, role, kind)
                c.execute("UPDATE inbox SET state='recorded', kind=?, match_company=?, match_role=?, applied=? WHERE msg_id=?", (kind, co, role, json.dumps(ch), mid))
                c.commit()
            return self.reply({"ok": True})
        if self.path == "/api/ddds/quiz":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            return self.reply(study_quiz(str(b.get("id", "")), bool(b.get("fresh"))))
        if self.path == "/api/referral_contact":
            # A person the user knows at a company (from his own contacts). Edits his list; never messages anyone.
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            c = db()
            name = str(b.get("name", "")).strip()[:120]
            if not name:
                return self.reply({"error": "name required"}, code=400)
            if b.get("remove"):
                c.execute("DELETE FROM referral_contacts WHERE name=?", (name,))
            else:
                c.execute("INSERT OR IGNORE INTO referral_contacts(name,company,phone,source,last_chat,last_msg,note,at) VALUES(?,'','','added by hand','','','',?)", (name, now()))
                for col, n in (("company", 120), ("phone", 40), ("note", 500)):
                    if b.get(col) is not None:
                        c.execute(f"UPDATE referral_contacts SET {col}=? WHERE name=?", (str(b[col])[:n], name))
            c.commit()
            return self.reply({"ok": True})
        if self.path == "/api/referral":
            # Records a referral ask the user sent themselves. The app never sends messages.
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            c = db()
            if b.get("sent"):
                key = (str(b.get("company"))[:120], str(b.get("role"))[:200])
                if not c.execute("SELECT 1 FROM referrals WHERE company=? AND role=?", key).fetchone():
                    c.execute("INSERT INTO referrals(company,role,at,person,link,status,note) VALUES(?,?,?,'','','asked','')", (*key, now()))
                if b.get("status") not in (None, *REFERRAL_STATUSES):
                    return self.reply({"error": "unknown status"}, code=400)
                for col, n in (("person", 200), ("link", 300), ("status", 20), ("note", 1000)):
                    if b.get(col) is not None:
                        c.execute(f"UPDATE referrals SET {col}=? WHERE company=? AND role=?", (str(b[col])[:n], *key))
            else:
                c.execute("DELETE FROM referrals WHERE company=? AND role=?", (b.get("company"), b.get("role")))
            c.commit()
            return self.reply({"ok": True})
        if self.path == "/api/focus":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            return self.reply(focus_tab(str(b.get("url") or ""), str(b.get("company") or "")))
        if self.path == "/api/tracker_status":
            # Submit sweep: a filled form the user sent (SUBMITTED) or gave up on (SKIPPED).
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            co, role = str(b.get("company") or "").strip(), str(b.get("role") or "").strip()
            if b.get("status") not in ("SUBMITTED", "SKIPPED") or not co or not role:
                return self.reply({"error": "bad request"}, code=400)
            subprocess.run([sys.executable, TRACKER, "set", co, "=" + role, b["status"]], capture_output=True, timeout=20)
            return self.reply({"ok": True})
        if self.path == "/api/outcome":
            # What the company did with an application: interview, rejected, offer, or "" for no reply yet.
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            o, c = b.get("outcome") or "", db()
            if o and o not in OUTCOMES:
                return self.reply({"error": "unknown outcome"}, code=400)
            key = (str(b.get("company"))[:120], str(b.get("role"))[:200])
            if o:
                c.execute("INSERT OR REPLACE INTO outcomes VALUES(?,?,?,?)", (*key, o, now()))
            else:
                c.execute("DELETE FROM outcomes WHERE company=? AND role=?", key)
            c.commit()
            return self.reply({"ok": True})
        if self.path == "/api/followup":
            # Records a follow-up the user sent themselves. The app never sends messages.
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            c = db()
            c.execute("INSERT INTO followups VALUES(?,?,?)", (str(b.get("company"))[:120], str(b.get("role"))[:200], now()))
            c.commit()
            return self.reply({"ok": True})
        if self.path in ("/api/posts/company", "/api/posts/delete"):
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            c = db()
            if self.path.endswith("delete"):
                c.execute("DELETE FROM posts WHERE id=?", (str(b.get("id")),))
            else:
                c.execute("UPDATE posts SET company=? WHERE id=?", (re.sub(r"\s+", " ", str(b.get("company") or "")).strip()[:120], str(b.get("id"))))
            c.commit()
            return self.reply({"ok": True, "posts": posts_list()})
        if self.path.startswith("/api/outreach/"):
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/outreach/sync":
                try:
                    if not b.get("label_id"):
                        return self.reply({"error": "Choose the Apollo list you made for your job search."})
                    n = outreach.sync_contacts(db(), b["label_id"])
                except RuntimeError as e:
                    return self.reply({"error": str(e)})
                return self.reply(dict(synced=n, companies=outreach.saved_companies(db())))
            # A job from the list, or just a company name typed on the Email recruiters page.
            job = job_row(str(b.get("id", ""))) or (outreach.company_job(b["company"]) if str(b.get("company", "")).strip() else None)
            if not job:
                return self.reply({"error": "unknown job"}, code=404)
            try:
                if self.path == "/api/outreach/find":
                    domain = re.sub(r"^(https?://)?(www\.)?", "", str(b.get("domain") or "")).strip("/ ")
                    if b.get("org_id") or domain:
                        return self.reply(dict(contacts=outreach.find(db(), job, domain=domain or None, org_id=b.get("org_id"))))
                    if job["id"].startswith("co:"):
                        return self.reply(outreach.find_by_name(db(), job, job["company"]))
                    return self.reply(dict(contacts=outreach.find(db(), job, domain=outreach.guess_domain(job["company"], job["url"]))))
                if self.path == "/api/outreach/lookup":
                    return self.reply(dict(companies=outreach.lookup_company(job["company"])))
                if self.path == "/api/outreach/reveal":
                    return self.reply(dict(contact=outreach.reveal(db(), str(b.get("person_id")))))
            except RuntimeError as e:
                return self.reply({"error": str(e)})
            if self.path == "/api/outreach/draft":
                return self.reply(outreach_draft(job, b.get("person_id"), b.get("attach")))
            if self.path == "/api/outreach/send":
                return self.reply(outreach_send(job, b))
            return self.reply({"error": "not found"}, code=404)
        if self.path == "/api/write":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            request = (b.get("request") or "")[:1000]
            job, request = job_for_link(request, job_row(b.get("id")))
            if not job:
                return self.reply({"error": "unknown job"}, code=404)
            return self.reply(form_write(job, request))
        if self.path == "/api/review/start":
            job = job_row(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}").get("id"))
            if not job:
                return self.reply({"error": "unknown job"}, code=404)
            if snapshot(job) is None:
                return self.reply({"error": "No open tab for this job in the job-search Chrome."})
            return self.reply(dict(ok=True, lines=after_fill(job, finish=finish_form)))
        if self.path == "/api/lessons/forget":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            return self.reply(forget_lesson(b.get("key", ""), b.get("yours", "")))
        if self.path == "/api/visacheck":
            job = job_row(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}").get("id"))
            if not job:
                return self.reply({"error": "unknown job"}, code=404)
            r = visa_readback(job)
            if not r["checked"] and not any(l.startswith("??") for l in r["lines"]):
                r["lines"] = ["No visa questions on the page that's open now. On Workday they're usually on step 3 (Application Questions): press this again there."]
            return self.reply(dict(r, ok=True))
        if self.path == "/api/batch":
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if b.get("stop") is True:
                BATCH["stop"] = True
                return self.reply({"ok": True})
            return self.reply(batch_start(str(b.get("source") or "")))
        if self.path in ("/api/prepare", "/api/fill"):
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            job = job_row(b.get("id"))
            if not job:
                return self.reply({"error": "unknown job"}, code=404)
            return self.reply(start_prepare(job, b.get("posting_open") is True) if self.path == "/api/prepare" else fill(job, below_gate=b.get("below_gate") is True, he_says_open=b.get("posting_open") is True, master=b.get("master") is True))
        self.reply({"error": "not found"}, code=404)


# ---------- "Apply 10": tailor the resume and fill the form for the best jobs from one source, one after another ----------
BATCH_SOURCES = {"github": ("Jobright GitHub", "SimplifyJobs"), "jobright": ("Jobright",), "all": None}  # None: every source
BATCH_SIZE = 10
BATCH = dict(running=False, stop=False, source="", items=[], started="", ended="", note="")
BATCH_LOCK = threading.Lock()
# A fill error that would repeat for every job: the batch stops instead of burning through the list.
BATCH_HALT = re.compile(r"job-search Chrome|window is hidden|Submit click")
# What makes a filled form not count: the wrong resume file, or a visa answer that contradicts his standing answers.
NOT_RIGHT = re.compile(r"!! (Wrong resume|WRONG visa answer)")


def batch_candidates(source, jobs):
    """Open jobs from one source that Radar can fill and he hasn't filled, sent, skipped or been screened out of.
    Best score first, one per company, so a batch never sends several applications to one employer."""
    names, out, seen = BATCH_SOURCES[source], [], set()
    for j in sorted(jobs, key=lambda j: -j["score"]):
        if (names and not any(s in names for s in j["sources"])) or j["state"] != "new" or j["bucket"] not in ("now", "strong", "other"):
            continue
        if not j["fillable"] or j["eval"].get("cooldown") or j["company"].lower() in seen:
            continue
        seen.add(j["company"].lower())
        out.append(j)
    return out


def batch_run(cands, want=BATCH_SIZE, row=None, status=None, prepare=None, do_fill=None, sleep=time.sleep, prep_minutes=15):
    """Works down `cands` until `want` forms are filled, at most 2 x want tries. Each job: Prepare (unless a resume is
    ready), then Fill. Never passes "Fill anyway" or "It's open": a resume under the gate, or a posting that may be
    closed, is skipped and left for him. Nothing here can submit; fill() leaves every tab open for review."""
    row, status, prepare, do_fill = row or job_row, status or prep_status, prepare or start_prepare, do_fill or fill
    filled = 0
    for j in cands[:want * 2]:
        if BATCH["stop"] or filled >= want:
            break
        item = dict(id=j["id"], company=j["company"], title=j["title"], step="preparing", note="")
        BATCH["items"].append(item)
        job = row(j["id"])
        if not job:
            item.update(step="skipped", note="No longer in Radar.")
            continue
        st = status(job)
        if st.get("state") != "ready":
            r = prepare(job)
            if r.get("state") == "failed":
                item.update(step="skipped", note=r.get("error", "Prepare failed."))
                continue
            end = time.time() + prep_minutes * 60
            st = status(job)
            while st.get("state") == "running" and time.time() < end and not BATCH["stop"]:
                sleep(5)
                st = status(job)
        if st.get("state") != "ready":
            item.update(step="skipped", note="Stopped before the resume was ready." if BATCH["stop"] else st.get("error") or "The resume wasn't ready in time.")
            continue
        if not st.get("passed"):
            item.update(step="skipped", note=f"Resume scored {st.get('ats_after')} on {st.get('pages')} page(s), under the {ATS_GATE} check. Open the job to decide.")
            continue
        if BATCH["stop"]:
            item.update(step="skipped", note="Stopped before filling. The resume is ready.")
            break
        item["step"] = "filling"
        r = do_fill(job)
        for _ in range(60):  # he may be filling another form by hand; wait for it, up to five minutes
            if not r.get("error", "").startswith("Another form is being filled") or BATCH["stop"]:
                break
            sleep(5)
            r = do_fill(job)
        bad = [l for l in r.get("needs_you", []) if NOT_RIGHT.match(l)] if r.get("ok") else []
        if bad:
            # The tab is open and mostly filled, but a form with the wrong resume or a wrong visa answer isn't "filled".
            item.update(step="failed", note="Filled, but not right yet: " + bad[0][3:])
        elif r.get("ok"):
            filled += 1
            left = [l for l in r.get("needs_you", []) if l.startswith(("??", "!!"))]
            item.update(step="filled", note=f"{len(left)} thing(s) left for you" if left else "Ready for your review")
        else:
            item.update(step="failed", note=r.get("error", "Fill failed."))
            if BATCH_HALT.search(item["note"]):
                BATCH["note"] = "Stopped: " + item["note"]
                break
    return filled


def batch_start(source, jobs=None, run=batch_run):
    if source not in BATCH_SOURCES:
        return dict(ok=False, error="Unknown source.")
    with BATCH_LOCK:
        if BATCH["running"]:
            return dict(ok=False, error="A batch is already running.")
        cands = batch_candidates(source, visible(db()) if jobs is None else jobs)
        if not cands:
            return dict(ok=False, error="No open, fillable jobs left from this source.")
        BATCH.update(running=True, stop=False, source=source, items=[], started=now(), ended="", note="")

    def work():
        try:
            n = run(cands)
            if not BATCH["note"]:
                BATCH["note"] = f"{n} form(s) filled and left open. Review each one and press Submit yourself."
        except Exception as e:  # a batch must never die silently
            BATCH["note"] = f"Stopped by an error: {e}"
        finally:
            BATCH.update(running=False, ended=now())

    threading.Thread(target=work, daemon=True, name="batch-" + source).start()
    return dict(ok=True, picked=len(cands))


def batch_state():
    return dict(BATCH, items=[dict(i) for i in BATCH["items"]], size=BATCH_SIZE)


def scanning():
    try:
        with open(LOCK, "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if cmd == "scan":
        if "--keep-awake" in sys.argv and sys.platform == "darwin":
            # The scheduled daily scan: keep the Mac from idle-sleeping until this process ends.
            subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        scan("--no-notify" not in sys.argv)
    elif cmd == "top":
        for r in [r for r in visible(db()) if r["bucket"] in ("now", "strong")][: int(sys.argv[2]) if len(sys.argv) > 2 else 20]:
            e = r["eval"]
            print(f"{r['score']:5.1f} {r['bucket']:6} {r['company'][:22]:22} {r['title'][:52]:52} yrs={e['years']} fit={e['parts']['fit']} t={e['parts']['timing']} sp={e['parts']['sponsor']} {','.join(r['sources'])}")
    else:
        port = int(sys.argv[2]) if len(sys.argv) > 2 else PORT
        ext_token()  # writes extension/config.js for the unpacked extension
        threading.Thread(target=auto_scan_loop, daemon=True, name="auto-scan").start()
        threading.Thread(target=inbox_timer, daemon=True).start()
        print(f"http://localhost:{port}")
        ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
