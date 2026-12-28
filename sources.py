"""Job sources. Each returns normalised dicts: company,title,location,url,posted,text,salary,source + optional Jobright signals."""
import html, json, os, re, socket, subprocess, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlparse

D = os.path.dirname(os.path.abspath(__file__))
# Scan politely: two requests at once at most, a pause per board, and a full stop when a site asks us to slow down.
WORKERS = 2
PAUSE_SECONDS = 1.0
SIMPLIFY = "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"
NODE = os.path.expanduser("~/.local/node/bin/node")

ENGINEER = re.compile(r"engineer|developer|\bsde\b|\bswe\b|\bmle\b|member of technical staff", re.I)
TARGET = re.compile(r"software|machine learning|\bml\b|\bai\b|back-?end|platform|infrastructure|forward deployed|full[- ]?stack|applied|\bllm|mlops|reliability|\bsre\b|product engineer|\bsde\b|\bswe\b|\bmle\b|member of technical staff", re.I)
EXCLUDE = re.compile(r"\bsenior\b|\b[slp]mts\b|\bsr\b|\bstaff\b|principal|distinguished|\bfellow\b|vice president|\blead\b|manager|director|\bhead\b|\bvp\b|\bintern\b|internship|co-?op\b|front-?end|\bios\b|android|embedded|firmware|hardware|\bqa\b|\btest engineer|verification|support|sales|recruit|architect|\bphd\b|clearance|polygraph|ts/sci|top secret|silicon|\bcad\b|mechanical|electrical|summer 20|\biv\b|\bv\b|apprentice|physical design|designer|contractor|data center|\bit systems|in test\b|\bsdet\b|analyst|gameplay", re.I)

STATES = "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
US_CODES = re.compile(r"\b(?:" + "|".join(STATES) + r"|US|USA|U\.S\.)\b")
US_NAMES = re.compile(r"united states|san francisco|new york|\bnyc\b|seattle|bay area|palo alto|mountain view|sunnyvale|san jose|los angeles|boston|chicago|austin|bellevue|redmond|menlo park|santa clara|cupertino|denver|atlanta|san diego|washington", re.I)
US_STATE_NAMES = re.compile(r"\b(?:alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|west virginia|wisconsin|wyoming)\b", re.I)
# US places whose names also match FOREIGN (Dublin CA/OH, New Mexico). Only codes that aren't also country codes.
US_OVERRIDE = re.compile(r",\s*(?:CA|OH|NM)\b")
FOREIGN = re.compile(r"new zealand|\bnz\b|canada|toronto|vancouver|montreal|london|\buk\b|united kingdom|ireland|dublin|germany|berlin|munich|france|paris|india|bangalore|bengaluru|hyderabad|singapore|japan|tokyo|china|beijing|shanghai|australia|sydney|netherlands|amsterdam|poland|spain|israel|mexico|brazil|korea|seoul|pune|mumbai|delhi|chennai|noida|gurgaon|emea|apac|europe|latam|philippines|argentina|colombia|romania|portugal|sweden|tel aviv|haifa|herzliya|jerusalem|taipei|taiwan|hong kong|switzerland|zurich|zürich|geneva|italy|milan|denmark|copenhagen|finland|helsinki|norway|oslo|belgium|brussels|austria|vienna|czech|prague|hungary|budapest|ukraine|kyiv|turkey|istanbul|dubai|\buae\b|abu dhabi|saudi|riyadh|egypt|cairo|nigeria|lagos|kenya|nairobi|south africa|vietnam|thailand|bangkok|indonesia|jakarta|malaysia|kuala lumpur|chile|santiago|peru|lima|costa rica|ontario|quebec|british columbia|edinburgh|manchester|cambridge, uk|barcelona|madrid|lisbon|warsaw|krakow|bucharest|cluj|stockholm|tallinn|vilnius|riga|belgrade|sofia|athens|greece|serbia|bulgaria|croatia|zagreb|estonia|latvia|lithuania|luxembourg|monaco|iceland|reykjavik|new delhi|kolkata|ahmedabad|kochi|shenzhen|hangzhou|guangzhou|osaka|kyoto|busan|manila|cebu|karachi|lahore|pakistan|bangladesh|dhaka|sri lanka|colombo", re.I)


def wanted_title(t):
    t = t or ""
    probe = re.sub(r"member of technical staff", "mts", t, flags=re.I)
    return bool(ENGINEER.search(t) and TARGET.search(t) and not EXCLUDE.search(probe))


def is_us(loc):
    for part in re.split(r"[;|/]", loc or ""):
        if FOREIGN.search(part) and not (US_STATE_NAMES.search(part) or US_OVERRIDE.search(part)):
            continue
        if US_CODES.search(part) or US_NAMES.search(part) or US_STATE_NAMES.search(part) or re.search(r"remote", part, re.I):
            return True
    return False


# A site that says "too many requests" (429), "unavailable" (503) or "forbidden" (403) is left alone
# for at least a day, across scans, and longer if it sends Retry-After. Shared job-board APIs are only
# rested on 429/503, since a 403 there is about one board, not about us.
COOLDOWN_FILE = os.path.join(D, "data", "cooldown.json")
COOLDOWN_HOURS = 24
SHARED_HOSTS = {"boards-api.greenhouse.io", "api.ashbyhq.com", "api.lever.co", "api.smartrecruiters.com",
                "apply.workable.com", "raw.githubusercontent.com", "hn.algolia.com"}
USER_AGENT = "JobRadar/1.0 (personal job search tool; reads public job listings slowly)"
_cooldown_lock = threading.Lock()


def cooldowns():
    try:
        return {h: t for h, t in json.load(open(COOLDOWN_FILE)).items() if t > time.time()}
    except Exception:
        return {}


def _rest(host, retry_after):
    wait = COOLDOWN_HOURS * 3600
    if str(retry_after or "").isdigit():
        wait = max(wait, int(retry_after))
    with _cooldown_lock:
        c = cooldowns()
        c[host] = max(c.get(host, 0), time.time() + wait)
        os.makedirs(os.path.dirname(COOLDOWN_FILE), exist_ok=True)
        with open(COOLDOWN_FILE + ".tmp", "w") as f:
            json.dump(c, f)
        os.replace(COOLDOWN_FILE + ".tmp", COOLDOWN_FILE)


# The laptop sleeping in the middle of a scan drops the connection for a moment, and every board read in that
# moment used to fail. Tries are counted, not clock time, so time spent asleep doesn't use up the wait.
NET_DOWN = re.compile(r"nodename nor servname|name resolution|Name or service not known|Network is unreachable|No route to host", re.I)
NET_TRIES, NET_PAUSE = 24, 5  # about two minutes awake
NET_CHECK = "boards-api.greenhouse.io"  # a name that always exists: tells "we are offline" from "that site has no such name"


def wait_for_network(host, tries=NET_TRIES, pause=NET_PAUSE):
    """True once our own connection is back. False at once when the connection is fine and only this
    host's name is unknown (a site that doesn't exist must not hold a scan up). Sends nothing to the site."""
    for i in range(tries):
        try:
            socket.getaddrinfo(NET_CHECK, 443)
        except OSError:
            time.sleep(pause)
            continue
        if i:
            return True
        try:
            socket.getaddrinfo(host, 443)
            return True
        except OSError:
            return False
    return False


CURL = "/usr/bin/curl"
OLD_TLS = re.compile(r"TLSV1_ALERT|SSLV3_ALERT_HANDSHAKE_FAILURE|WRONG_VERSION_NUMBER|UNSUPPORTED_PROTOCOL|PROTOCOL_VERSION", re.I)


def _curl(url, data, headers, timeout, final_url, raw, host):
    """The same request through the system's curl (newer TLS). Same User-Agent, same headers, and the same rules after an HTTP error."""
    cmd = [CURL, "-sS", "-L", "--max-time", str(int(timeout)), "-w", "\n%{http_code}\t%{url_effective}"]
    for k, v in headers.items():
        cmd += ["-H", f"{k}: {v}"]
    if data is not None:
        cmd += ["--data-binary", "@-"]
    p = subprocess.run(cmd + [url], input=data, capture_output=True, timeout=timeout + 10)
    if p.returncode:
        raise urllib.error.URLError(f"curl: {p.stderr.decode('utf-8', 'ignore').strip()[:120]}")
    body, _, tail = p.stdout.rpartition(b"\n")
    code, _, final = tail.decode("ascii", "ignore").partition("\t")
    if not code.isdigit() or int(code) >= 400:
        code = int(code) if code.isdigit() else 0
        if code in (429, 503) or (code == 403 and host not in SHARED_HOSTS):
            _rest(host, None)
        raise urllib.error.HTTPError(url, code, "refused" if code in (401, 403) else "error", {}, None)
    text = body if raw else body.decode("utf-8", "ignore")
    return (final or url, text) if final_url else text


def get(url, data=None, headers=None, timeout=30, final_url=False, raw=False):
    """final_url=True returns (url after redirects, text). raw=True returns bytes (gzipped sitemaps)."""
    host = urlparse(url).hostname or ""
    until = cooldowns().get(host)
    if until:
        raise RuntimeError(f"{host} asked us to slow down; resting until {time.strftime('%b %d %H:%M', time.localtime(until))}")
    h = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in (1, 2):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout)
            text = r.read() if raw else r.read().decode("utf-8", "ignore")
            return (r.geturl(), text) if final_url else text
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) or (e.code == 403 and host not in SHARED_HOSTS):
                _rest(host, e.headers.get("Retry-After"))
            raise
        except urllib.error.URLError as e:
            # This Python's security library is too old for some sites (they require TLS 1.3). That is our side failing,
            # not the site refusing, so the same request goes out through the system's curl with the same User-Agent.
            if OLD_TLS.search(str(e)) and os.path.exists(CURL):
                return _curl(url, data, h, timeout, final_url, raw, host)
            # Our own connection is down (the request never reached the site): wait for it, then ask once more.
            if attempt == 2 or not NET_DOWN.search(str(e)) or not wait_for_network(host):
                raise


def clean(t):
    t = html.unescape(html.unescape(t or ""))
    t = re.sub(r"<(style|script).*?</\1>", " ", t, flags=re.S)
    t = re.sub(r"</(p|li|h\d|div)>|<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"[ \t\xa0]+", " ", t).strip()


def pretty(slug):
    return re.sub(r"[-_]+|%20", " ", unquote(slug)).strip().title()


def greenhouse(board):
    out = []
    for j in json.loads(get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"))["jobs"]:
        loc = (j.get("location") or {}).get("name", "")
        if wanted_title(j.get("title")) and is_us(loc):
            out.append(dict(company=j.get("company_name") or pretty(board), title=j["title"], location=loc, url=j["absolute_url"], posted=j.get("first_published") or j.get("updated_at"), text=clean(j.get("content")), ats=f"gh:{j['id']}", board=board))
    return out


def ashby(board):
    out = []
    for j in json.loads(get(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true")).get("jobs", []):
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        us = [l for l in locs if is_us(l)]
        if j.get("isListed", True) and j.get("employmentType") in (None, "FullTime") and wanted_title(j.get("title")) and us:
            comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
            out.append(dict(company=pretty(board), title=j["title"].strip(), location="; ".join(us)[:80], url=j["jobUrl"], posted=j.get("publishedAt"), text=j.get("descriptionPlain") or clean(j.get("descriptionHtml")), salary=comp, ats=f"as:{j['id']}"))
    return out


def lever(board):
    out = []
    for j in json.loads(get(f"https://api.lever.co/v0/postings/{board}?mode=json")):
        c = j.get("categories") or {}
        loc = c.get("location") or ""
        if j.get("country") == "US" or is_us(loc):
            if wanted_title(j.get("text")):
                txt = (j.get("descriptionPlain") or "") + " " + " ".join(l.get("text", "") + " " + clean(l.get("content")) for l in j.get("lists", [])) + " " + (j.get("additionalPlain") or "")
                out.append(dict(company=pretty(board), title=j["text"], location=loc, url=j["hostedUrl"], posted=j.get("createdAt"), text=txt, ats=f"lv:{j['id']}"))
    return out


WD_CACHE = os.path.join(D, "data", "workday_text.json")
WD_CACHE_DAYS = 14
_wd_lock = threading.Lock()


def _wd_cache():
    try:
        return {k: v for k, v in json.load(open(WD_CACHE)).items() if v.get("at", 0) > time.time() - WD_CACHE_DAYS * 86400}
    except Exception:
        return {}


def _wd_save(key, row):
    with _wd_lock:
        c = _wd_cache()
        c[key] = dict(row, at=time.time())
        os.makedirs(os.path.dirname(WD_CACHE), exist_ok=True)
        with open(WD_CACHE + ".tmp", "w") as f:
            json.dump(c, f)
        os.replace(WD_CACHE + ".tmp", WD_CACHE)


def workday_urls(spec):
    """(API base, public base) for a Workday board. "tenant.wdN/Site" is the usual address;
    "tenant@wdN/Site" is Workday's other form, wdN.myworkdaysite.com/recruiting/tenant/Site."""
    tenant_wd, site = spec.split("/")
    if "@" in tenant_wd:
        tenant, wd = tenant_wd.split("@")
        return f"https://{wd}.myworkdaysite.com/wday/cxs/{tenant}/{site}", f"https://{wd}.myworkdaysite.com/recruiting/{tenant}/{site}"
    return f"https://{tenant_wd}.myworkdayjobs.com/wday/cxs/{tenant_wd.split('.')[0]}/{site}", f"https://{tenant_wd}.myworkdayjobs.com/en-US/{site}"


WD_REFUSALS = 2


def wd_centre(spec):
    """'adobe.wd5/site' or 'tenant@wd3/site' -> 'wd5' / 'wd3'."""
    m = re.search(r"[.@](wd\d+)$", spec.split("/")[0])
    return m.group(1) if m else "wd"


# Workday serves every board at a second public address, wdN.myworkdaysite.com (see workday_urls). When a data centre
# refuses on the usual address, the scan may ask there instead. OFF unless this file exists: the owner decides.
WD_SECOND_SWITCH = os.path.join(D, "data", "workday_second_address.on")


def wd_second_on():
    return os.path.exists(WD_SECOND_SWITCH)


def wd_other(spec):
    """'nvidia.wd5/Site' -> 'nvidia@wd5/Site' (the second address); None when the board is already listed that way."""
    tenant_wd, site = spec.split("/")
    m = re.fullmatch(r"([^.@]+)\.(wd\d+)", tenant_wd)
    return f"{m.group(1)}@{m.group(2)}/{site}" if m else None


def workday(spec, second=False):
    # Job pages are fetched once and reused for WD_CACHE_DAYS, so repeat scans send far fewer requests.
    cache = _wd_cache()
    tenant_wd, site = spec.split("/")
    base, public = workday_urls(spec)
    if second:  # same board, same job links; only the address the list is read from changes
        base = workday_urls(wd_other(spec))[0]
    seen, out = set(), []
    # Global boards (eBay, Barclays) list many non-US roles first, so read up to 3 pages of 20 per query.
    pages = []
    for q in ("machine learning engineer", "software engineer"):
        for offset in (0, 20, 40):
            if offset:
                time.sleep(0.5)
            body = json.dumps({"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": q}).encode()
            got = json.loads(get(base + "/jobs", body, {"Content-Type": "application/json"})).get("jobPostings", [])
            pages += got
            if len(got) < 20:
                break
    for p in pages:
        path, loc = p.get("externalPath"), p.get("locationsText", "")
        if path in seen or "30+" in p.get("postedOn", "") or not wanted_title(p.get("title")):
            continue
        seen.add(path)
        # Skip only clearly foreign roles here; campus names like "Whippany Campus" are checked on the job page.
        if FOREIGN.search(loc) and not is_us(loc):
            continue
        key = f"{tenant_wd}/{site}{path}"
        d = cache.get(key)
        if not d:
            time.sleep(0.5)
            info = json.loads(get(base + path, headers={"Accept": "application/json"}))["jobPostingInfo"]
            d = dict(title=info["title"], location=info.get("location", ""), country=(info.get("country") or {}).get("descriptor", ""), startDate=info.get("startDate"), jobDescription=info.get("jobDescription"))
            _wd_save(key, d)
        full = f"{d.get('location', '')} {d.get('country', '')}"
        if is_us(full):
            out.append(dict(company=pretty(tenant_wd.split("@")[0].split(".")[0]), title=d["title"], location=d.get("location", loc), url=public + path, posted=d.get("startDate"), text=clean(d.get("jobDescription")), ats="wd:" + path.rsplit("_", 1)[-1]))
    return out


def simplify():
    import time
    cutoff, out = time.time() - 21 * 86400, []
    for x in json.loads(get(SIMPLIFY, timeout=60)):
        locs = "; ".join(x.get("locations") or [])
        # Most rows say "Other"; skip only the ones Simplify marked as closed to H-1B candidates.
        if x.get("sponsorship") in ("U.S. Citizenship is Required", "Does Not Offer Sponsorship"):
            continue
        if x.get("active") and x.get("is_visible", True) and x.get("date_posted", 0) > cutoff and wanted_title(x.get("title")) and is_us(locs):
            out.append(dict(company=x["company_name"], title=x["title"], location=locs[:80], url=x["url"], posted=x["date_posted"], text="", ats=ats_key(x["url"]), simplify_id=x["id"],
                            tags=["H1B sponsor"] if x.get("sponsorship") == "Offers Sponsorship" else []))
    return out


JOBRIGHT_NOT_BEFORE = 1794211200  # 2026-11-09 00:00 Pacific
JOBRIGHT_EVERY_HOURS = 24
JOBRIGHT_MIN_GAP_HOURS = 20


def jobright_status(path):
    try:
        return json.load(open(path))
    except (OSError, ValueError):
        return {}


def jobright_due(stamp, last, now=None):
    """Once a day at most. A run that never sent Jobright a search (no tab, Chrome not reachable) doesn't use up the day."""
    now = now or time.time()
    if not os.path.exists(stamp):
        return True
    # Once per calendar day, not "24 hours since": the 5 AM scan starts a few seconds earlier or later each day,
    # and a strict 24-hour rule made it skip every other day. The 20-hour floor keeps two runs from sitting close together.
    then = os.path.getmtime(stamp)
    if time.localtime(now)[:3] != time.localtime(then)[:3] and now - then >= JOBRIGHT_MIN_GAP_HOURS * 3600:
        return True
    return last.get("state") == "not_started" and not last.get("asked") and last.get("at", 0) >= os.path.getmtime(stamp)


def jobright_waiting(last):
    state, why = last.get("state"), last.get("why")
    if state == "running" and time.time() - last.get("at", time.time()) > 4 * 3600:
        return "The last slow fetch didn't finish (the Mac may have slept); it tries again on the next day's scan."
    if state == "running":
        return "Running slowly in the background (about two hours); results show on the next scan."
    if state == "not_started":
        return f"Didn't run: {why}. Open jobright.ai there, signed in, and it tries again on the next scan."
    if state in ("stopped", "restricted"):
        return f"Stopped: {why}."
    return "No results yet from the slow background fetch."


def jobright():
    # Written when Jobright restricts the account. No request is sent until this file is deleted by hand.
    pause_file = os.path.join(D, "data", "jobright_paused")
    if os.path.exists(pause_file):
        raise RuntimeError("Paused: Jobright restricted the account. Delete data/jobright_paused only after access is restored.")
    if time.time() < JOBRIGHT_NOT_BEFORE:
        raise RuntimeError("Off until Nov 9, 2026, after the 7-day suspension ends.")
    # Once a day at most, even with --force. The fetch takes about two hours, so it runs on its own
    # and each scan uses the last finished result. Stamped at launch so a crash still counts.
    out_file = os.path.join(D, ".jobright.json")
    stamp = os.path.join(D, "data", "jobright_last_scan")
    status_file = os.path.join(D, "data", "jobright_status.json")
    last = jobright_status(status_file)
    if jobright_due(stamp, last):
        open(stamp, "w").close()
        log = open(os.path.join(D, "data", "jobright_fetch.log"), "w")
        # The fetch outlives the scan by about two hours; without this the Mac goes back to sleep after the 5 AM scan
        # and the later searches get no network.
        awake = ["/usr/bin/caffeinate", "-i"] if sys.platform == "darwin" and os.path.exists("/usr/bin/caffeinate") else []
        subprocess.Popen(awake + [NODE, os.path.join(D, "jobright_fetch.cjs"), out_file, pause_file, status_file], stdout=log, stderr=log, start_new_session=True)
        last = {"state": "running"}
    if not os.path.exists(out_file) or time.time() - os.path.getmtime(out_file) > 2 * 86400:
        raise RuntimeError(jobright_waiting(last))
    data = json.load(open(out_file))
    if data["queries"] and data["failed"] == data["queries"]:
        raise RuntimeError("every Jobright query failed; the session may have expired")
    out = []
    for j in data["jobs"]:
        if wanted_title(j.get("title")) and is_us(j.get("location")):
            j["posted_utc"] = j.pop("posted", None)
            out.append(dict(j, posted=j["posted_utc"], ats=ats_key(j.get("url") or ""), jobright=True, jobright_id=j["id"]))
    return out


def ats_key(url):
    m = re.search(r"gh_jid=(\d+)|[?&]token=(\d+)|greenhouse\.io/[^/]+/jobs/(\d+)", url)
    if m:
        return "gh:" + next(g for g in m.groups() if g)
    m = re.search(r"jobs\.ashbyhq\.com/[^/]+/([0-9a-f-]{36})", url)
    if m:
        return "as:" + m.group(1)
    m = re.search(r"jobs\.lever\.co/[^/]+/([0-9a-f-]{36})", url)
    if m:
        return "lv:" + m.group(1)
    m = re.search(r"myworkdayjobs\.com/.*_([A-Za-z0-9-]+?)(?:\?|$)", url)
    return "wd:" + m.group(1) if m else ""


def discover(jobs, boards):
    """Boards seen in aggregator links get scanned too, so the list grows on its own."""
    added = 0
    for j in jobs:
        u = j.get("url") or ""
        for kind, pat in (("greenhouse", r"[?&]for=([a-z0-9_-]+)|greenhouse\.io/([a-z0-9_-]+)/jobs"), ("ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)/"), ("lever", r"jobs\.lever\.co/([A-Za-z0-9_.-]+)/")):
            m = re.search(pat, u)
            if m:
                b = next(g for g in m.groups() if g)
                if b != "embed" and b not in boards[kind]:
                    boards[kind].append(b)
                    added += 1
    return added


# Free API plans have small quotas. JSearch's free plan allows 25 calls a month and a run costs 2,
# so it runs at most every 72 hours (about 20 calls a month). Adzuna costs 4 a run, fine at the 6-hour scan limit.
KEYED_EVERY_HOURS = {"JSearch": 72}


def rationed(name, fn):
    """Calls fn at most every KEYED_EVERY_HOURS[name]; between runs, returns the last saved result."""
    cache = os.path.join(D, "data", name.lower() + "_last.json")
    if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < KEYED_EVERY_HOURS[name] * 3600:
        return json.load(open(cache))
    got, err = [], None
    try:
        got = fn()
    except Exception as e:
        err = e  # a failed run still uses up its turn, so a broken call isn't repeated every scan
    with open(cache + ".tmp", "w") as f:
        json.dump(got, f)
    os.replace(cache + ".tmp", cache)
    if err:
        raise err
    return got


# Sources asked once more at the end of a scan when the connection dropped (the laptop had just woken up, or the
# network blinked). Only a dropped connection: a site that answers with a refusal (403, 429, ...) is left alone.
RETRY_DROPPED = ("SimplifyJobs", "Jobright GitHub", "Hacker News", "LinkedIn alerts")


def dropped(e):
    import http.client, socket, urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return False
    if isinstance(e, urllib.error.URLError) and isinstance(e.reason, Exception):
        e = e.reason
    return isinstance(e, (ConnectionError, http.client.IncompleteRead, socket.timeout, TimeoutError, socket.gaierror))


def retry_dropped(again, jobs, status):
    for name, fn in again:
        try:
            got = fn()
            jobs += [dict(j, source=name) for j in got]
            status[name] = dict(ok=True, jobs=len(got), retried=True)
        except Exception as e:
            status[name] = dict(ok=False, jobs=0, error=str(e)[:200], retried=True)


def scan_all(boards):
    """Returns (jobs, status). A failing board never stops the scan; it is reported in status."""
    status, jobs = {}, []
    import alerts, bigco, feeds  # here, not at the top: they import helpers from this module
    keyed = {"Adzuna": feeds.secret("adzuna-app-id") and feeds.secret("adzuna-app-key"), "JSearch": feeds.secret("rapidapi-key")}
    again = []
    for name, fn in (("Jobright", jobright), ("SimplifyJobs", simplify), ("Jobright GitHub", feeds.jobright_github), ("Hacker News", feeds.hn_hiring), ("LinkedIn alerts", alerts.linkedin), ("Adzuna", feeds.adzuna), ("JSearch", feeds.jsearch)):
        if name in keyed and not keyed[name]:
            status[name] = dict(ok=False, jobs=0, error="Not set up: needs an API key")
            continue
        try:
            got = rationed(name, fn) if name in KEYED_EVERY_HOURS else fn()
            jobs += [dict(j, source=name) for j in got]
            status[name] = dict(ok=True, jobs=len(got))
        except Exception as e:
            status[name] = dict(ok=False, jobs=0, error=str(e)[:200])
            if name in RETRY_DROPPED and dropped(e):
                again.append((name, fn))
    # Big companies' own career sites, one at a time.
    got_all, bad = [], []
    for company, fn in bigco.BIGCO.items():
        try:
            got_all += fn()
        except Exception as e:
            bad.append(f"{company} ({str(e)[:60]})")
    jobs += [dict(j, source="Career sites") for j in got_all]
    status["Career sites"] = dict(ok=len(bad) < len(bigco.BIGCO), jobs=len(got_all), boards=len(bigco.BIGCO) - len(bad), failed=bad)
    discovered = discover(jobs, boards) + feeds.discover_more(jobs, boards)
    def oracle_board(entry):
        name, _, hs = entry.rpartition("@")
        host, site = hs.split("/")
        return bigco._oracle_hcm(name, host, site, "orc-" + host.split(".")[0])

    import sitemap_jobs

    def site(entry):
        """A company's own careers site: "Name@https://host" (sitemap + job pages), "Name@jibe:host" or "Name@sf:host"
        (the site's own job search), "Name@eightfold:host/domain"."""
        name, _, where = entry.rpartition("@")
        if where.startswith("eightfold:"):
            host, domain = where[10:].split("/", 1)
            return bigco._eightfold(name, host, domain, "ef-" + host)
        if where.startswith("jibe:"):
            return bigco._jibe(name, where[5:], "jibe-" + where[5:])
        if where.startswith("sf:"):
            return sitemap_jobs.read_sf(name, where[3:])
        if where.startswith("rippling:"):
            return bigco._rippling(name, where[9:])
        return sitemap_jobs.read(entry)

    for label, fn, key in (("Oracle HCM", oracle_board, "oracle"), ("Greenhouse", greenhouse, "greenhouse"), ("Ashby", ashby, "ashby"), ("Lever", lever, "lever"), ("Workday", workday, "workday"), ("SmartRecruiters", feeds.smartrecruiters, "smartrecruiters"), ("Workable", feeds.workable, "workable"), ("Career pages", site, "sites")):
        ok, bad, count = 0, [], 0
        slow_down = threading.Event()
        # Every "sites" entry is a different company's own server, so one of them saying "slow down" is about that site only
        # (get() already rests that one site for a day); on a shared job-board service it stops the whole group.
        shared = key != "sites"
        shown = label if shared else "Career sites"  # the page already knows this name: "the company's own careers site"
        # Workday runs each company on one of several data centres (wd1, wd5, wd108 ...). Some refuse robots and some
        # answer, so a refusal stops only its own data centre, once WD_REFUSALS of its companies have said no.
        refused, second_ok = {}, []
        def attempt(b, k, second=False):
            try:
                return (fn(b, second=True) if second else fn(b)), None
            except urllib.error.HTTPError as e:
                if e.code in (429, 503) and shared:
                    if k:
                        refused[k] = refused.get(k, 0) + 1
                    else:
                        slow_down.set()
                return [], str(e)[:80]
            except Exception as e:
                if k and "slow down" in str(e):  # still resting from a refusal in the last day: counts as a no
                    refused[k] = refused.get(k, 0) + 1
                return [], str(e)[:80]

        def run(b):
            dc = wd_centre(b) if key == "workday" else None
            # A board listed as 'tenant@wdN/Site' is already read at the second address, so the usual address's refusals
            # say nothing about it: it is counted with the second address.
            k = dc + "@" if dc and "@" in b.split("/")[0] else dc
            if slow_down.is_set():
                return b, [], "skipped"
            if k and refused.get(k, 0) >= WD_REFUSALS:
                got, err = [], "skipped"
            else:
                time.sleep(PAUSE_SECONDS)
                got, err = attempt(b, k)
            # The usual address said no (now, or to enough of this data centre's boards): ask at the second one, if switched on.
            if err and dc and k == dc and re.search(r"HTTP Error (429|503)|slow down|^skipped$", err) and wd_second_on() \
                    and wd_other(b) and refused.get(dc + "@", 0) < WD_REFUSALS:
                time.sleep(PAUSE_SECONDS)
                got, err = attempt(b, dc + "@", second=True)
                if not err:
                    second_ok.append(b)
            return b, got, err
        errors = {}
        with ThreadPoolExecutor(1 if key in ("workday", "oracle") else 4 if key == "sites" else WORKERS) as ex:
            for b, got, err in ex.map(run, boards.get(key, [])):
                if err:
                    bad.append(b)
                    errors[b] = err
                else:
                    ok += 1
                    count += len(got)
                    jobs += [dict(j, source=shown) for j in got]
        # One slow retry for boards that failed on a network blip; never after a site asked us to slow down.
        if bad and not slow_down.is_set():
            retry = [b for b in bad if not re.search(r"HTTP Error (4\d\d|503)|slow down|^skipped$", errors[b])]
            for b in retry:
                time.sleep(PAUSE_SECONDS * 2)
                _, got, err = run(b)
                if not err:
                    bad.remove(b)
                    errors.pop(b, None)
                    ok += 1
                    count += len(got)
                    jobs += [dict(j, source=shown) for j in got]
                elif slow_down.is_set():
                    break
        status[label] = dict(ok=ok > 0 and not slow_down.is_set(), jobs=count, boards=ok, failed=bad, why={b: errors.get(b, "")[:60] for b in bad})
        if slow_down.is_set():
            status[label]["error"] = "the site asked us to slow down, so this scan stopped early"
        stopped = sorted(dc for dc, n in refused.items() if n >= WD_REFUSALS)
        if second_ok:
            status[label]["second_address"] = len(second_ok)
        if stopped:
            status[label]["refused_centres"] = stopped
            if not ok:
                status[label]["error"] = "the site asked us to slow down, so this scan stopped early"
    status["_discovered"] = discovered
    retry_dropped(again, jobs, status)
    return jobs, status
