"""For companies Radar does not read yet: find a careers site it can read, carefully.

Per company: the careers page from the sheet, then (only if needed) the job sites that page links to, then the two
standard addresses (careers.<domain>, jobs.<domain>). Each site gets one look at robots.txt and its sitemap and at most
two job pages (sitemap_jobs.probe), through the scanner's own get(): honest User-Agent, and a site that answers
403/429/503 is left alone for a day. Nothing is added to boards.json here; this only writes what it found.

Run: python3 tools/find_sites.py rows.json out.json     rows.json = [{tab, rank, name, url, website}]
"""
import json, os, re, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urlparse

D = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, D); sys.path.insert(0, os.path.join(D, "tools"))
import add_boards, sitemap_jobs, sources  # noqa: E402

JOB_HOST = re.compile(r"^(?:jobs?|careers?|talent|apply|work|join|hiring|recruit\w*|search-?jobs?)[.-]|jobs|careers?\.", re.I)
SKIP_HOST = re.compile(r"linkedin|facebook|twitter|x\.com|instagram|youtube|glassdoor|indeed\.|google\.|cookie|onetrust|cdn|fonts|w3\.org|schema\.org", re.I)
FOREIGN_HOST = re.compile(r"\.(?:cn|eu|in|uk|de|fr|jp|ca|au|br|mx|it|es|nl|sg|kr|ie|ch|se|pl|il|tw|hk|ru|tr|ae|za)$|\.com\.(?:cn|au|br|mx|sg|tr|hk)$|\.co\.(?:uk|in|jp|kr|za|il)$", re.I)
_memo, _memo_lock, _out_lock = {}, threading.Lock(), threading.Lock()


def brand(name):
    n = re.sub(r"\s+d/?b/?a\s+", " dba ", name, flags=re.I)
    if " dba " in n:
        n = n.split(" dba ")[-1]
    n = re.sub(r"\(.*?\)", "", n)
    n = re.sub(r"[,\s]+(?:inc|llc|l\.?l\.?c|l\.?p|llp|corp|corporation|co|ltd|limited|n\.a|plc)\.?$", "", n.strip(), flags=re.I).strip(" ,.")
    n = re.sub(r"[,\s]+(?:inc|llc|corp)\.?$", "", n, flags=re.I).strip(" ,.")
    return n.title() if n.isupper() and len(n) > 4 else n


def origin_of(u):
    p = urlparse(u if "://" in u else "https://" + u)
    return f"{p.scheme}://{p.netloc}" if p.netloc else ""


def domain_of(u):
    h = urlparse(u if "://" in u else "https://" + u).netloc.lower()
    parts = h.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else h


def probe_once(name, origin):
    with _memo_lock:
        if origin in _memo:
            return _memo[origin]
    r = sitemap_jobs.probe(f"{name}@{origin}")
    with _memo_lock:
        _memo[origin] = r
    return r


def api_test(kind, host, domain=""):
    """One request to a careers site's own search API, if its robots.txt allows it."""
    url = (f"https://{host}/api/pcsx/search?" + urlencode({"domain": domain, "query": "software engineer", "location": "United States", "start": 0, "sort_by": "relevance"})) if kind == "eightfold" \
        else f"https://{host}/api/jobs?" + urlencode({"keywords": "software engineer", "page": 1, "limit": 1})
    try:
        if not add_boards.allowed(url):
            return "robots.txt disallows"
        d = json.loads(sources.get(url, timeout=25))
        ok = isinstance(d.get("data"), dict) and "positions" in d["data"] if kind == "eightfold" else "jobs" in d
        return None if ok else "no job list"
    except Exception as e:
        return str(e)[:70]


def look(row):
    name, url = row["name"], row.get("url") or ""
    b = brand(name)
    res = dict(row, brand=b, status="no_link", tried=[])
    if not url:
        return res
    first = origin_of(url)
    tried, page, final = [], "", url

    def attempt(origin, given=False):
        if not origin or origin in tried or (not given and SKIP_HOST.search(urlparse(origin).netloc)):
            return None
        tried.append(origin)
        r = probe_once(b, origin)
        res["tried"].append([origin, r.get("status"), r.get("why", "")])
        if r.get("status") == "ok":
            res.update(status="ok", kind="sitemap", entry=f"{b}@{origin}", jobs=r.get("jobs"), wanted=r.get("wanted"), sample=r.get("sample"))
            return True
        return False

    if attempt(first, given=True):
        return res
    refused_first = bool(res["tried"]) and res["tried"][-1][1] == "refused"
    if not refused_first:
        try:
            time.sleep(1)
            final, page = sources.get(url, timeout=25, final_url=True)
            page = page[:800_000]
        except Exception as e:
            res["page_error"] = str(e)[:70]
    text = final + " " + page
    # A job board Radar already knows how to read
    boards = json.load(open(os.path.join(D, "boards.json")))
    have = {(k, (v if isinstance(v, str) else v.get("board", "")).lower().split("@")[-1]) for k, vs in boards.items() for v in vs}
    for kind, board in sorted(add_boards.find(text)):
        if (kind, board.lower()) in have:
            res.update(status="have", kind=kind, entry=board)
            return res
        time.sleep(1)
        try:
            why = add_boards.test(kind, board)
        except Exception as e:
            why = str(e)[:70]
        if not why:
            res.update(status="ok", kind=kind, entry=f"{b}@{board}" if kind == "oracle" else board)
            return res
        res["tried"].append([f"{kind}:{board}", "failed", why])
    hosts = {}
    for h in re.findall(r"https?://([a-z0-9.-]+\.[a-z]{2,})", page, re.I):
        h = h.lower()
        if h != urlparse(first).netloc and not SKIP_HOST.search(h) and not FOREIGN_HOST.search(h) and JOB_HOST.search(h):
            hosts[h] = hosts.get(h, 0) + 1
    final_host = urlparse(final).netloc.lower()
    website = row.get("website") or url
    dom = domain_of(website)
    # Eightfold and Jibe career sites have their own small search API
    ef = [h for h in re.findall(r"https?://([a-z0-9.-]+\.eightfold\.ai)", page, re.I)] + ([final_host] if "eightfold" in page.lower() else [])
    for h in dict.fromkeys(ef):
        time.sleep(1)
        why = api_test("eightfold", h, dom)
        if not why:
            res.update(status="ok", kind="eightfold", entry=f"{b}@{h}/{dom}")
            return res
        res["tried"].append([f"eightfold:{h}", "failed", why])
    if "jibe" in page.lower() or "careers-home" in text:
        for h in dict.fromkeys([final_host] + [h for h in hosts]):
            time.sleep(1)
            why = api_test("jibe", h)
            if not why:
                res.update(status="ok", kind="jibe", entry=f"{b}@{h}")
                return res
            res["tried"].append([f"jibe:{h}", "failed", why])
            break
    for h in [origin_of(final)] + ["https://" + h for h, _ in sorted(hosts.items(), key=lambda x: -x[1])[:3]]:
        if attempt(h):
            return res
    if dom and "." in dom:
        for guess in (f"https://careers.{dom}", f"https://jobs.{dom}"):
            if attempt(guess):
                return res
    kinds = [t[1] for t in res["tried"]]
    res["status"] = "refused" if kinds and all(k == "refused" for k in kinds[:1]) and "page_error" not in res and refused_first else next((k for k in ("untitled", "no_job_data", "no_job_pages", "no_sitemap", "refused", "error") if k in kinds), "error")
    return res


def main(rows_file, out_file, workers=10):
    rows = json.load(open(rows_file))
    done = {}
    if os.path.exists(out_file):
        done = {(r["tab"], r["name"]): r for r in json.load(open(out_file))}
    todo = [r for r in rows if (r["tab"], r["name"]) not in done]
    print(f"{len(rows)} companies, {len(done)} already checked, {len(todo)} to check", flush=True)
    n = [0]

    def run(row):
        try:
            r = look(row)
        except Exception as e:
            r = dict(row, status="error", why=str(e)[:80], tried=[])
        with _out_lock:
            done[(row["tab"], row["name"])] = r
            n[0] += 1
            if n[0] % 10 == 0 or n[0] == len(todo):
                with open(out_file + ".tmp", "w") as f:
                    json.dump(list(done.values()), f, indent=1)
                os.replace(out_file + ".tmp", out_file)
                print(f"{n[0]}/{len(todo)}", flush=True)
        return r

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(run, todo))
    by = {}
    for r in done.values():
        by[r["status"]] = by.get(r["status"], 0) + 1
    print("done:", by, flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
