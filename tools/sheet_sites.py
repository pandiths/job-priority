"""Turn the careers sheet + what the site finder found into (1) new entries in boards.json and (2) data/career_sites.json:
every sheet company, whether Radar reads its own job site, and the visit-by-hand list for the rest.

Run: python3 tools/sheet_sites.py <cover.json> <find_out.json> <extra_found.json> <refused_before.json> [--add]
"""
import datetime, json, os, re, sys
from urllib.parse import quote, urlparse

D = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, D); sys.path.insert(0, os.path.join(D, "tools"))
import find_sites  # noqa: E402

BOARDS, OUT = os.path.join(D, "boards.json"), os.path.join(D, "data", "career_sites.json")
WHY = {"refused": "The site refuses robots", "no_link": "No careers link on the sheet", "no_sitemap": "No job list a robot may read",
       "no_job_pages": "No job list a robot may read", "no_job_data": "Its job pages carry no readable job data", "untitled": "Its job list has no titles to pick from",
       "error": "The site could not be reached"}
# Read through a parent company's site Radar already reads.
VIA = {"Annapurna Labs (U.S.) Inc.": "Amazon", "Zappos.com LLC": "Amazon", "A9.com LLC": "Amazon", "IMDb.com, Inc.": "Amazon", "Woot Services LLC": "Amazon",
       "EMC CORPORATION": "Dell Technologies", "LexisNexis Risk Solutions, Inc.": "RELX", "LexisNexis Risk Solutions FL, Inc.": "RELX", "Galileo Financial Technologies, LLC": "SoFi",
       "Grainger Corporate Services LLC": "W.W. Grainger", "Elavon, Inc.": "U.S. Bancorp"}
# Name matching said "read", but only a small side board is read; the main careers site refused robots.
NOT_READ = {"Microsoft": "The site refuses robots"}
# No job site to open: the sheet has no careers link and a web search found none (small firms), or there is no central/US job site.
NO_SITE = {"Berkshire Hathaway": "A holding company with no central job site", "Yum China Holdings": "Its jobs are in China",
           **{n: "No job site found" for n in ("Cortracker Inc.", "Bright Vision Technologies", "GanaIT, Inc.", "Infylogy Corp.", "Brillfy Technology, Inc", "7TH Sky Technologies LLC",
                                               "TENSOR AUTO INC.", "MELMARK INC")}}
SUF = re.compile(r"\b(inc|llc|l\.?p|llp|corp|corporation|co|company|ltd|limited|holdings?|group|technologies|technology|the|usa|us|u\.s\.|america|americas|of|services|enterprise|operations|platform|systems|software|labs?|global|international|north|n\.a|na|plc|ag|sa|se|nv)\b", re.I)


def toks(s):
    return [t for t in re.sub(r"[^a-z0-9 ]", " ", SUF.sub(" ", (s or "").lower().replace("&", " and ").replace(".com", ""))).split() if t]


def same(a, b):
    if not a or not b:
        return False
    if a == b or "".join(a) == "".join(b):
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return long[:len(short)] == short and len("".join(short)) >= 5


def recent_roles(days=14):
    """{company name tokens: [roles, sources]} for roles Radar received in the last `days` days (any source)."""
    import sqlite3
    out = {}
    cut = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).isoformat()
    for company, sources_ in sqlite3.connect(os.path.join(D, "radar.db")).execute("SELECT company, sources FROM jobs WHERE last_seen >= ?", (cut,)):
        e = out.setdefault(tuple(toks(company)), [0, set()])
        e[0] += 1
        e[1] |= set(json.loads(sources_ or "[]"))
    return out


READ_BY_BRAND = {"Atlassian US, Inc.", "Formagrid, Inc. (d/b/a Airtable)", "Maplebear Inc.", "Anysphere, Inc.", "Together Computer, Inc.", "Environmental Systems Research Institute, Inc."}


def fix(name):
    return name.replace("\\u0026", "&")


TAIL = re.compile(r"[,\s]+(?:holdings?|group|inc|llc|corp|corporation|international|technologies|technology|enterprises?|americas?|services|us|usa|platform|systems|communications|"
                  r"industries|companies|company|co|worldwide|global|financial|n\.a|operations|management|investments|solutions)\.?$", re.I)


# The name a person would type, where trimming the legal name does not give it.
SEARCH = {"Paycom Payroll": "Paycom", "Bayer Research and Development Services": "Bayer", "TikTok USDS Joint Venture": "TikTok", "TikTok U.S. Data Security": "TikTok",
          "Federal Express": "FedEx", "Siemens Industry Software": "Siemens", "Siemens Industry": "Siemens", "International Business Machines": "IBM",
          "Automatic Data Processing": "ADP", "ADP Technology Services": "ADP", "IBG": "Interactive Brokers", "Interactive Brokers Group": "Interactive Brokers",
          "Jones Financial": "Edward Jones", "Nxp Usa": "NXP", "Costco Wholesale": "Costco", "Somnigroup International": "Tempur Sealy",
          "Memorial Sloan Kettering Cancer Center": "Memorial Sloan Kettering", "Lululemon athletica": "Lululemon", "Packaging Corp. of America": "Packaging Corporation of America",
          "Casey's General Stores": "Casey's", "Publix Super Markets": "Publix", "Uber Technologies": "Uber", "Cognizant Technology Solutions": "Cognizant",
          "Citadel Securities Americas Services": "Citadel Securities", "Citadel Enterprise Americas Services": "Citadel", "Citadel Americas Services": "Citadel",
          "Exxon Mobil Holdings": "ExxonMobil", "Bytedance": "ByteDance", "MPG Operations": "", "CSC  Investments II": "", "Locally Compact": "", "Effective AI": "", "Petabyte Technologies": ""}


def short(name):
    """The name people search for: 'Citadel Securities Americas Services' -> 'Citadel Securities'. '' = too vague to search by name."""
    if name in SEARCH:
        return SEARCH[name]
    n = re.sub(r"^the\s+", "", name.strip(), flags=re.I)
    for _ in range(4):
        m = TAIL.sub("", n).strip(" ,.")
        if m == n or len(m.split()) < 1 or len(m) < 3:
            break
        n = m
    return n


def alert_links(hand, per=330):
    """LinkedIn job searches covering the by-hand companies, a group per link. He opens one and switches on its alert;
    Radar then reads the alert emails LinkedIn sends him. Nothing here touches LinkedIn."""
    roles = '("software engineer" OR "machine learning engineer" OR "AI engineer")'
    names = [n for n in dict.fromkeys(short(h["name"]) for h in hand) if n]
    groups, cur = [], []
    for n in names:
        q = " OR ".join(f'"{x}"' for x in cur + [n])
        if cur and len(q) > per:
            groups.append(cur)
            cur = []
        cur.append(n)
    if cur:
        groups.append(cur)
    return [dict(companies=g, url="https://www.linkedin.com/jobs/search/?keywords=" + quote(roles + " AND (" + " OR ".join(f'"{x}"' for x in g) + ")") + "&location=United%20States&f_TPR=r604800") for g in groups]


def main(cover_f, find_f, extra_f, refused_f, add):
    cover = json.load(open(cover_f))
    found = {(r["tab"], r["name"]): r for r in json.load(open(find_f))}
    extra = {n: (k, e) for n, k, e in json.load(open(extra_f))}
    refused_before = {r["name"] for r in json.load(open(refused_f))}
    boards = json.load(open(BOARDS))
    have = {(k, (v if isinstance(v, str) else v.get("board", "")).lower() if k == "workday" else (v if isinstance(v, str) else v.get("board", "")).lower().split("@")[-1]) for k, vs in boards.items() for v in vs}
    new, rows = [], []

    def want(kind, entry):
        """Queue one board/site for boards.json; False when it is not usable."""
        if kind == "sitemap":
            host = urlparse(entry.rpartition("@")[2]).netloc
            if find_sites.FOREIGN_HOST.search(host):
                return False
            kind, key = "sites", entry.rpartition("@")[2].lower()
        elif kind in ("jibe", "eightfold", "sf", "rippling"):
            where = entry.rpartition("@")[2]
            where = where if where.startswith(kind + ":") else f"{kind}:{where}"
            entry, key, kind = f"{entry.rpartition('@')[0]}@{where}", where.lower(), "sites"
        else:
            key = entry.rpartition("@")[2].lower() if kind == "oracle" else entry.lower()
        if (kind, key) not in have:
            have.add((kind, key))
            new.append((kind, fix(entry)))
        return True

    for tab, items in cover.items():
        for x in items:
            name, f = x["name"], found.get((tab, x["name"]))
            row = dict(tab=tab, rank=x["rank"], name=fix(name), brand=fix(find_sites.brand(name)), url=x["url"])
            if name in NOT_READ:
                row.update(read=False, why=NOT_READ[name])
            elif x["direct"] or name in READ_BY_BRAND:
                row.update(read=True, how=x["direct"] or "its own job board")
            elif name in VIA:
                row.update(read=True, how=f"through {VIA[name]}'s job site")
            elif (name in extra or fix(name) in extra) and want(*(extra.get(name) or extra[fix(name)])):
                row.update(read=True, how=(extra.get(name) or extra[fix(name)])[0])
            elif f and f["status"] in ("ok", "have") and (f["status"] == "have" or want(f["kind"], f["entry"])):
                row.update(read=True, how=f["kind"])
            elif f is None and name not in refused_before:
                row.update(read=True, how="its own job board")  # added by hand-tested board earlier (not sent to the finder)
            else:
                status = "refused" if name in refused_before else (f or {}).get("status", "error")
                status = "no_sitemap" if status in ("ok", "have") else status  # found only a foreign-country site
                row.update(read=False, why=WHY.get(status, WHY["error"]))
            rows.append(row)
    if add and new:
        for kind, entry in new:
            boards.setdefault(kind, []).append(entry)
        with open(BOARDS + ".tmp", "w") as fh:
            json.dump(boards, fh, indent=2)
        os.replace(BOARDS + ".tmp", BOARDS)
    # Not read from the company's own site, but its roles still reach Radar (job lists, LinkedIn alert emails): counted
    # from what is actually in the database for the last 14 days, never assumed.
    recent = recent_roles()
    for r in rows:
        r["status"] = "read" if r["read"] else "by_hand"
        if r["read"]:
            continue
        if r["name"] in NO_SITE or fix(r["name"]) in NO_SITE:
            r.update(status="no_site", why=NO_SITE.get(r["name"]) or NO_SITE[fix(r["name"])])
            continue
        n, via = 0, set()
        for k, (cnt, src) in recent.items():
            if same(list(k), toks(r["brand"])) or same(list(k), toks(r["name"])):
                n += cnt
                via |= src
        if n:
            r.update(status="covered", roles=n, via=sorted(via))
    hand, seen = [], set()
    tech = lambda r: 0 if r["tab"].startswith("Tech") else 1
    for r in sorted((r for r in rows if r["status"] == "by_hand"), key=lambda r: (tech(r), r["rank"] or 999)):
        key = (r["url"] or r["brand"]).lower()
        if key in seen:
            continue
        seen.add(key)
        hand.append(dict(name=r["brand"], search=short(r["brand"]), url=r["url"] or "https://www.google.com/search?q=" + quote(r["brand"] + " careers"), why=r["why"], tab=r["tab"], rank=r["rank"]))
    watch = [dict(name=r["brand"], why=r.get("why", "")) for r in sorted((r for r in rows if r["status"] in ("by_hand", "covered")), key=lambda r: (tech(r), r["rank"] or 999))]
    out = dict(total=len(rows), read=sum(r["read"] for r in rows), covered=sum(r["status"] == "covered" for r in rows), no_site=sum(r["status"] == "no_site" for r in rows),
               updated=datetime.date.today().isoformat(), by_hand=hand, alert_links=alert_links(watch), rows=rows)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT + ".tmp", "w") as fh:
        json.dump(out, fh, indent=1)
    os.replace(OUT + ".tmp", OUT)
    by = {}
    for kind, _ in new:
        by[kind] = by.get(kind, 0) + 1
    why = {}
    for r in rows:
        if r["status"] == "by_hand":
            why[r["why"]] = why.get(r["why"], 0) + 1
    print(f"{len(rows)} companies | read from their own job site: {out['read']} | reach Radar through lists/alerts: {out['covered']} | no job site to open: {out['no_site']} | visit by hand: {sum(r['status'] == 'by_hand' for r in rows)} rows ({len(hand)} distinct sites)")
    print(("added to boards.json: " if add else "would add: ") + str(by))
    print("not read, by reason:", why)


if __name__ == "__main__":
    main(*sys.argv[1:5], add="--add" in sys.argv)
