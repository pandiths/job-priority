"""Reads any careers site the way sites publish jobs for robots: robots.txt -> sitemap -> each job page's JobPosting data.

boards.json "sitemap" entries look like "Company@https://jobs.example.com" (a path limits reading to that part of the site).
Nothing is guessed: a role is listed only when its own page states the title and the place as schema.org JobPosting data.
Polite by construction: the scanner's honest User-Agent, robots.txt obeyed (rules and Crawl-delay), one request at a time
per site, every job page read once and remembered, and a small number of new pages per scan.
"""
import gzip, hashlib, html, json, os, re, threading, time, urllib.error, urllib.robotparser
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlparse

import sources
from sources import FOREIGN, clean, get, is_us, wanted_title

CACHE = os.path.join(sources.D, "data", "sitemap_jobs.json")
JOB_DAYS, SKIP_DAYS = 14, 45        # a job page is re-read after 14 days; a page that isn't a wanted US role after 45
PAGES_PER_SCAN = 25                 # new job pages read per site per scan; the rest wait for the next scan
MAX_FILES = 40                      # sitemap files read per site
MAX_DELAY = 30                      # a site asking robots to wait longer than this between pages is left for a person
_lock = threading.Lock()

JOB_PATH = re.compile(r"/(?:jobs?|job[-_]?details?|job[-_]?description|job[-_]?openings?|positions?|openings?|opportunit(?:y|ies)|requisitions?|vacanc(?:y|ies)|postings?|roles?)/", re.I)
# Shorter path names that mean "a job" only on a site that is itself a jobs site (jobs.x.com, careers.x.com)
JOBS_HOST = re.compile(r"^(?:jobs?|careers?|career\w*|talent|apply|work)[.-]", re.I)
JOBS_HOST_PATH = re.compile(r"/(?:details?|o|view)/", re.I)
LISTING = re.compile(r"/(?:search|search-jobs|search-results|categor(?:y|ies)|locations?|teams?|departments?|browse|results|saved|alerts?|intro|login|dashboard|candidate|c|l)(?:/|$)", re.I)
JOBISH = re.compile(r"job|career|position|opening|requisition|vacanc|posting|search", re.I)
NOT_JOBS = re.compile(r"blog|news|product|image|video|press|article|store|shop|event|investor|recipe|help|support|doc", re.I)
ID = re.compile(r"^(?:[a-z]{0,4}[-_]?\d{3,}[a-z0-9]*|[0-9a-f]{8}-[0-9a-f-]{20,}|\d+)$", re.I)
US = {"us", "usa", "united states", "united states of america", "u.s.", "u.s.a."}


class Refused(RuntimeError):
    """The site said no to robots (robots.txt or an HTTP refusal). Never retried in the same scan."""


def split(entry):
    name, _, base = entry.rpartition("@")
    u = urlparse(base)
    return name, f"{u.scheme}://{u.netloc}", u.path.rstrip("/")


def robots(origin):
    """(rules, sitemap addresses). A missing robots.txt means no rules, per the standard."""
    rp = urllib.robotparser.RobotFileParser()
    try:
        rp.parse(get(origin + "/robots.txt", timeout=20).splitlines())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429, 503):
            raise Refused(f"refused robots (HTTP {e.code})")
        rp.parse([])
    return rp, list(rp.site_maps() or [])


def _xml(url):
    b = get(url, timeout=60, raw=True)
    if b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    return b.decode("utf-8", "ignore")


def _ascii(url):
    """An address with accents or spaces in its encoded form (what a browser would send)."""
    return url if url.isascii() and " " not in url else quote(url, safe=":/?&=%#+,;@~!$'()*[]")


def sitemap_urls(origin, rp, maps, max_files=MAX_FILES):
    """{page address: last-modified or ''} from the site's sitemaps, job sitemaps first."""
    queue, seen, out, files = list(maps) or [origin + "/sitemap.xml"], set(), {}, 0
    while queue and files < max_files:
        queue.sort(key=lambda u: (not JOBISH.search(u), bool(NOT_JOBS.search(u))))
        u = queue.pop(0)
        if u in seen or not rp.can_fetch(sources.USER_AGENT, u):
            continue
        seen.add(u)
        time.sleep(sources.PAUSE_SECONDS)
        try:
            s = _xml(u)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429, 503):
                raise Refused(f"refused robots (HTTP {e.code})")
            continue
        except Exception:
            continue
        files += 1
        if "<sitemapindex" in s[:2000]:
            queue += [_ascii(html.unescape(m).strip()) for m in re.findall(r"<loc>\s*([^<]+?)\s*</loc>", s)]
            continue
        for block in re.findall(r"<url\b.*?</url>", s, re.S):
            loc = re.search(r"<loc>\s*([^<]+?)\s*</loc>", block)
            if loc:
                mod = re.search(r"<lastmod>\s*([^<]+?)\s*</lastmod>", block)
                out[_ascii(html.unescape(loc.group(1)).strip())] = mod.group(1) if mod else ""
    return out


def site_urls(origin, rp, maps, max_files=MAX_FILES):
    """The site's page list. If the sitemap named in robots.txt is empty or broken, the standard /sitemap.xml is tried."""
    urls = sitemap_urls(origin, rp, maps, max_files)
    if not urls and maps and origin + "/sitemap.xml" not in maps:
        urls = sitemap_urls(origin, rp, [origin + "/sitemap.xml"], max_files)
    return urls


def slug_title(url):
    """The words in a job page's address, or None when the address is not a job page. '' = a job page with no words."""
    u = urlparse(url)
    path = unquote(u.path)
    m = JOB_PATH.search(path + "/") or (JOBS_HOST.search(u.netloc) and JOBS_HOST_PATH.search(path + "/"))
    if not m or LISTING.search(path[: m.start() + 1]) or LISTING.search(path[m.end() - 1:]) or not path[m.end():].strip("/"):
        return None
    words = [w for w in re.split(r"[-_/+.,\s]+", path[m.end():]) if w and not ID.match(w) and w.lower() not in ("html", "htm", "job", "jobs", "apply", "detail", "details", "view")]
    if len(words) < 2:
        # Some sites put the title before the marker: /senior-software-engineer/job/R-12345
        before = [seg for seg in path[: m.start()].split("/") if seg]
        lead = [w for w in re.split(r"[-_+.,\s]+", before[-1]) if w and not ID.match(w)] if before else []
        section = {"careers", "career", "home", "search", "results", "jobs", "job", "site", "global", "external", "portal", "opportunities"}
        if len(lead) >= 2 and len(before[-1]) >= 8 and not section & {w.lower() for w in lead} and not re.fullmatch(r"[a-z]{2}[-_][A-Za-z]{2}", before[-1]):
            return " ".join(lead)
    return " ".join(words) if len(words) >= 2 else ""


def job_id(url):
    ids = [w for w in re.split(r"[-_/+.,\s?=&]+", unquote(urlparse(url).path)) if ID.match(w)]
    return ids[-1] if ids else hashlib.sha1(url.encode()).hexdigest()[:12]


def _postings(node):
    if isinstance(node, list):
        for x in node:
            yield from _postings(x)
    elif isinstance(node, dict):
        t = node.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            yield node
        for k in ("@graph", "mainEntity", "itemListElement", "item"):
            if k in node:
                yield from _postings(node[k])


def _num(v):
    try:
        return float(str(v).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _date(v):
    v = (v or "").strip()
    if re.match(r"\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    for fmt in ("%a %b %d %H:%M:%S %Z %Y", "%b %d, %Y", "%m/%d/%Y", "%d %b %Y"):
        try:
            return time.strftime("%Y-%m-%d", time.strptime(v, fmt))
        except ValueError:
            pass
    return ""


class _Micro(HTMLParser):
    """schema.org microdata: every itemprop on the page -> its content attribute, or its text."""
    VOID = {"meta", "br", "img", "input", "link", "hr", "area", "base", "col", "embed", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.props, self.open, self.depth, self.links = {}, [], 0, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag not in self.VOID:
            self.depth += 1
        if tag in ("a", "button"):
            self.links += 1
        if tag in ("br", "p", "li", "div", "tr", "h1", "h2", "h3"):
            for o in self.open:
                o[2].append("\n")
        prop = a.get("itemprop")
        if prop and a.get("content") is not None:
            self.props.setdefault(prop, []).append(a["content"].strip())
        elif prop and tag not in self.VOID and "itemscope" not in a:
            self.open.append([prop, self.depth, []])

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if tag in ("a", "button"):
            self.links = max(0, self.links - 1)
        for o in [o for o in self.open if o[1] >= self.depth]:
            self.props.setdefault(o[0], []).append("".join(o[2]).strip())
            self.open.remove(o)
        self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        for o in self.open:
            if not (self.links and o[0] == "title"):  # a "share" or "apply" link inside the heading is not the title
                o[2].append(data)

    def close(self):
        super().close()
        for o in self.open:
            self.props.setdefault(o[0], []).append("".join(o[2]).strip())
        self.open = []


def _name(x):
    return (x.get("name") if isinstance(x, dict) else x) or ""


def posting(page):
    """The page's JobPosting as {title, company, places:[(text, country)], remote, posted, until, text, salary}, or None."""
    for raw in re.findall(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(html.unescape(raw) if "&quot;" in raw and '"' not in raw else raw, strict=False)
        except Exception:
            continue
        for p in _postings(data):
            places = []
            locs = p.get("jobLocation") or []
            for loc in locs if isinstance(locs, list) else [locs]:
                a = loc.get("address") if isinstance(loc, dict) else loc
                if isinstance(a, dict):
                    country = _name(a.get("addressCountry"))
                    places.append((", ".join(str(_name(a.get(k))) for k in ("addressLocality", "addressRegion") if a.get(k) and str(_name(a.get(k))).upper() not in ("UNAVAILABLE", "N/A")), str(country)))
                elif a:
                    places.append((str(a), ""))
            req = p.get("applicantLocationRequirements") or []
            remote_in = [str(_name(r)) for r in (req if isinstance(req, list) else [req])]
            pay = p.get("baseSalary") or {}
            v = pay.get("value") if isinstance(pay, dict) else None
            salary = ""
            if isinstance(v, dict):
                lo, hi = _num(v.get("minValue") or v.get("value")), _num(v.get("maxValue"))
                if lo:
                    salary = f"${lo:,.0f}" + (f" - ${hi:,.0f}" if hi else "") + (f" per {str(v.get('unitText')).lower()}" if v.get("unitText") else "")
            return dict(title=clean(str(p.get("title") or "")), company=str(_name(p.get("hiringOrganization"))), places=places,
                        remote=str(p.get("jobLocationType") or "").upper() == "TELECOMMUTE", remote_in=remote_in,
                        posted=str(p.get("datePosted") or "")[:10], until=str(p.get("validThrough") or "")[:10],
                        text=clean(str(p.get("description") or "")), salary=salary)
    if re.search(r'itemtype="https?://schema\.org/JobPosting"', page, re.I):
        m = _Micro()
        try:
            m.feed(page)
            m.close()
        except Exception:
            pass
        g = lambda k: (m.props.get(k) or [""])
        towns, regions, countries = m.props.get("addressLocality", []), m.props.get("addressRegion", []), m.props.get("addressCountry", [])
        n = max(len(towns), len(regions), len(countries))
        at = lambda xs, i: xs[i] if i < len(xs) else (xs[-1] if xs else "")
        places = [(", ".join(x for x in (at(towns, i).title() if at(towns, i).isupper() else at(towns, i), at(regions, i)) if x), at(countries, i)) for i in range(n)]
        title = g("title")[0].split("\n")[0].strip()[:150]
        if title:
            return dict(title=clean(title), company=g("hiringOrganization")[0][:80], places=places, remote=False, remote_in=[],
                        posted=_date(g("datePosted")[0]), until=_date(g("validThrough")[0]), text=clean(max(m.props.get("description") or [""], key=len)), salary="")
    return None


def us_place(p):
    """The US place(s) of a posting as text, or '' when it is not a US role."""
    here = [t or "United States" for t, c in p["places"] if c.strip().lower() in US or (not c and is_us(t)) or (c and is_us(f"{t}, {c}") and not FOREIGN.search(c))]
    if not here and p["remote"] and any(r.strip().lower() in US for r in p["remote_in"]):
        here = ["Remote, United States"]
    return "; ".join(dict.fromkeys(here))[:120]


def _load():
    try:
        return json.load(open(CACHE))
    except Exception:
        return {}


def _save(rows):
    with _lock:
        c = _load()
        c.update(rows)
        now = time.time()
        c = {u: r for u, r in c.items() if now - r.get("at", 0) < 86400 * 90}
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE + ".tmp", "w") as f:
            json.dump(c, f)
        os.replace(CACHE + ".tmp", CACHE)


def candidates(urls, prefix=""):
    """Job pages worth opening: [(address, words, last-modified)], newest first. Titles are judged from the address first."""
    out = []
    for u, mod in urls.items():
        if prefix and not urlparse(u).path.startswith(prefix):
            continue
        words = slug_title(u)
        if words is None:
            continue
        if words and (not wanted_title(words) or (FOREIGN.search(words) and not is_us(words))):
            continue
        out.append((u, words, mod))
    return sorted(out, key=lambda x: (x[2], x[0]), reverse=True)


def page_posting(url, rp=None):
    """The job data of one job page. iCIMS shows the job in an inner page (the same address with in_iframe=1),
    and that inner page is the one carrying the data, so it is read instead when robots.txt allows it."""
    inner = url + ("&" if "?" in url else "?") + "in_iframe=1"
    allowed = lambda u: rp is None or rp.can_fetch(sources.USER_AGENT, u)
    if urlparse(url).netloc.endswith(".icims.com") and allowed(inner):
        return posting(get(inner, timeout=30))
    page = get(url, timeout=30)
    p = posting(page)
    if not p and "in_iframe" in page and "icims" in page.lower() and allowed(inner):
        time.sleep(sources.PAUSE_SECONDS)
        p = posting(get(inner, timeout=30))
    return p


def read_page(url, rp=None):
    """One job page -> cache row. status 'job' = a wanted US role; 'skip' = anything else (remembered, not re-read)."""
    try:
        p = page_posting(url, rp)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429, 503):
            raise Refused(f"refused robots (HTTP {e.code})")
        return dict(s="skip", why=f"HTTP {e.code}", at=time.time())
    if not p or not p["title"]:
        return dict(s="skip", why="no job data on the page", at=time.time())
    place = us_place(p)
    if not wanted_title(p["title"]) or not place or (p["until"] and p["until"] < time.strftime("%Y-%m-%d")):
        return dict(s="skip", why="not a wanted US role", title=p["title"], at=time.time())
    return dict(s="job", title=p["title"], company=p["company"], location=place, posted=p["posted"], text=p["text"], salary=p["salary"], at=time.time())


def read(entry, pages=PAGES_PER_SCAN):
    name, origin, prefix = split(entry)
    rp, maps = robots(origin)
    delay = max(sources.PAUSE_SECONDS, float(rp.crawl_delay(sources.USER_AGENT) or 0))
    if delay > MAX_DELAY:
        raise Refused(f"asks robots to wait {delay:.0f}s between pages")
    urls = site_urls(origin, rp, maps)
    if not urls:
        raise RuntimeError("no sitemap")
    cands = candidates(urls, prefix)
    if not any(slug_title(u) is not None for u in urls):
        raise RuntimeError("the sitemap lists no job pages")
    cache, fresh, now, read_now = _load(), {}, time.time(), 0
    try:
        for u, _, _ in cands:
            row = cache.get(u)
            if row and now - row["at"] < 86400 * (JOB_DAYS if row["s"] == "job" else SKIP_DAYS):
                continue
            if read_now >= pages or not rp.can_fetch(sources.USER_AGENT, u):
                continue
            time.sleep(delay)
            fresh[u] = read_page(u, rp)
            read_now += 1
    finally:
        if fresh:
            _save(fresh)
    cache.update(fresh)
    host = urlparse(origin).netloc
    out = []
    for u, _, _ in cands:
        r = cache.get(u)
        if r and r["s"] == "job":
            out.append(dict(company=name, title=r["title"], location=r["location"], url=u, posted=r.get("posted") or None, text=r.get("text", ""), salary=r.get("salary") or None, ats=f"sm:{host}:{job_id(u)}"))
    return out


def probe(entry, pages=2):
    """Can this site be read? One look at robots.txt and the sitemap, then at most `pages` job pages.
    -> {status, jobs, wanted, sample}. status: ok | no_sitemap | no_job_pages | no_job_data | untitled | refused | error"""
    name, origin, prefix = split(entry)
    try:
        rp, maps = robots(origin)
        delay = max(sources.PAUSE_SECONDS, float(rp.crawl_delay(sources.USER_AGENT) or 0))
        if delay > MAX_DELAY:
            return dict(status="refused", why=f"asks robots to wait {delay:.0f}s between pages")
        urls = site_urls(origin, rp, maps, max_files=12)
        if not urls:
            return dict(status="no_sitemap")
        jobs = [u for u in urls if slug_title(u) is not None and (not prefix or urlparse(u).path.startswith(prefix))]
        if not jobs:
            return dict(status="no_job_pages", pages=len(urls))
        titled = [u for u in jobs if slug_title(u)]
        cands = candidates(urls, prefix)
        look = [u for u, _, _ in cands[:pages]] or sorted(titled or jobs, reverse=True)[:pages]
        seen, sample = 0, []
        for u in look:
            if not rp.can_fetch(sources.USER_AGENT, u):
                return dict(status="refused", why="robots.txt disallows job pages", jobs=len(jobs))
            time.sleep(delay)
            try:
                p = page_posting(u, rp)
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 429, 503):
                    return dict(status="refused", why=f"HTTP {e.code} on a job page", jobs=len(jobs))
                continue
            if p and p["title"]:
                seen += 1
                sample.append([p["title"], us_place(p) or "/".join(c or t for t, c in p["places"])[:40], u])
        if not seen:
            return dict(status="no_job_data", jobs=len(jobs), tried=look[:1])
        if len(titled) < len(jobs) * 0.5:
            return dict(status="untitled", jobs=len(jobs), sample=sample)
        return dict(status="ok", jobs=len(jobs), wanted=len(cands), sample=sample)
    except Refused as e:
        return dict(status="refused", why=str(e))
    except urllib.error.HTTPError as e:
        return dict(status="refused" if e.code in (401, 403, 429, 503) else "error", why=f"HTTP {e.code}")
    except Exception as e:
        return dict(status="refused" if "slow down" in str(e) else "error", why=str(e)[:80])


# --- SuccessFactors career sites (jobs.exxonmobil.com, jobs.deere.com ...) ---------------------------------------------
# They publish no sitemap; their job search is a plain page: /search/?q=...&locationsearch=... with 25 rows a page.
SF_ROW = re.compile(r'<a[^>]+class="[^"]*jobTitle-link[^"]*"[^>]+href="([^"]+)"[^>]*>([^<]+)</a>(.*?)(?=<a[^>]+class="[^"]*jobTitle-link|$)', re.S)
SF_QUERIES = ("machine learning engineer", "software engineer", "ai engineer")


def sf_rows(page):
    """[(job page path, title, place)] from one SuccessFactors search page (each job appears twice in the markup: once is kept)."""
    out, seen = [], set()
    for href, title, rest in SF_ROW.findall(page):
        href = html.unescape(href)
        if href in seen:
            continue
        seen.add(href)
        place = re.search(r'class="jobLocation"[^>]*>\s*([^<]+?)\s*<', rest)
        out.append((href, clean(html.unescape(title)), clean(place.group(1)) if place else ""))
    return out


def sf_place(place):
    """'Spring, TX, US, 77389' -> 'Spring, TX'"""
    parts = [p.strip() for p in place.split(",")]
    return ", ".join(p for p in parts if p and p.upper() not in ("US", "USA") and not re.fullmatch(r"\d{5}(-\d{4})?", p)) or place


def sf_search(origin, rp, queries=SF_QUERIES, pages=2):
    """{job page address: (title, place)} for wanted US titles, from the site's own search."""
    found = {}
    for q in queries:
        for start in range(0, 25 * pages, 25):
            u = f"{origin}/search/?q={quote(q)}&locationsearch=United+States" + (f"&startrow={start}" if start else "")
            if not rp.can_fetch(sources.USER_AGENT, u):
                raise Refused("robots.txt disallows the job search")
            time.sleep(sources.PAUSE_SECONDS)
            rows = sf_rows(get(u, timeout=40))
            for href, title, place in rows:
                if wanted_title(title) and (is_us(place) or not place):
                    found.setdefault(_ascii(href if href.startswith("http") else origin + href), (title, place))
            if len(rows) < 25:
                break
    return found


def read_sf(name, host, pages=PAGES_PER_SCAN):
    origin = f"https://{host}"
    rp, _ = robots(origin)
    found = sf_search(origin, rp)
    cache, fresh, now, read_now = _load(), {}, time.time(), 0
    try:
        for u in found:
            row = cache.get(u)
            if (row and now - row["at"] < 86400 * (JOB_DAYS if row["s"] == "job" else SKIP_DAYS)) or read_now >= pages or not rp.can_fetch(sources.USER_AGENT, u):
                continue
            time.sleep(sources.PAUSE_SECONDS)
            fresh[u] = read_page(u, rp)
            read_now += 1
    finally:
        if fresh:
            _save(fresh)
    cache.update(fresh)
    out = []
    for u, (title, place) in found.items():
        r = cache.get(u) or {}
        if r.get("s") == "skip" and r.get("why") == "not a wanted US role":
            continue  # the job page itself says it is not a US role or not a wanted title
        full = r.get("s") == "job"
        if not full and not place:
            continue  # no place on the search row and the page isn't read yet: wait for the next scan
        out.append(dict(company=name, title=r["title"] if full else title, location=r["location"] if full else sf_place(place)[:120], url=u,
                        posted=(r.get("posted") or None) if full else None, text=r.get("text", "") if full else "", salary=None, ats=f"sm:{host}:{job_id(u)}"))
    return out


def probe_sf(host):
    """Is this a SuccessFactors careers site whose search a robot may read? -> {status, rows, wanted}"""
    origin = f"https://{host}"
    try:
        rp, _ = robots(origin)
        u = f"{origin}/search/?q=engineer&locationsearch=United+States"
        if not rp.can_fetch(sources.USER_AGENT, u):
            return dict(status="refused", why="robots.txt disallows the job search")
        time.sleep(sources.PAUSE_SECONDS)
        rows = sf_rows(get(u, timeout=40))
        if not rows:
            return dict(status="no_job_pages")
        return dict(status="ok", rows=len(rows), sample=[list(r[1:]) for r in rows[:2]])
    except Refused as e:
        return dict(status="refused", why=str(e))
    except urllib.error.HTTPError as e:
        return dict(status="refused" if e.code in (401, 403, 429, 503) else "error", why=f"HTTP {e.code}")
    except Exception as e:
        return dict(status="error", why=str(e)[:80])
