"""Build ddds.json: Daily Dose of Data Science lessons (public titles and links from the site's sitemap)
in study-plan order. Run: python3 tools/ddds_catalog.py   (about 2 minutes, 2 requests at a time)"""
import html
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

D = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(D, "ddds.json")
SITE = "https://www.dailydoseofds.com"
UA = "Mozilla/5.0 (compatible; JobRadar/1.0; personal study tracker)"

COURSES = [
    ("llmops", "LLMOps", r"/llmops-crash-course-part-(\d+)/"),
    ("mlops", "MLOps", r"/mlops-crash-course-part-(\d+)/"),
    ("rag", "RAG", r"/(?:a-crash-course-on-building-rag-systems|building-rag-systems-course)-part-(\d+)"),
    ("agents", "AI Agents (CrewAI)", r"/ai-agents-crash-course-part-(\d+)\b"),
    ("langgraph", "LangChain & LangGraph", r"/ai-agents-with-langgraph-course-part-(\d+)"),
    ("mcp", "MCP", r"/model-context-protocol-crash-course-part-(\d+)/"),
    ("rl", "Reinforcement Learning", r"/rl-course-part-(\d+)/"),
]
EXTRA = {  # single articles the plan names
    "biencoder": "/bi-encoders-and-cross-encoders-for-sentence-pair-similarity-scoring-part-1/",
    "augsbert": "/augsbert-bi-encoders-cross-encoders-for-sentence-pair-similarity-scoring-part-2/",
    "lora": "/implementing-lora-from-scratch-for-fine-tuning-llms/",
}
# The 30-day plan from 2026-10-19, stretched to all phases in November (2026-11-01).
PLAN = [
    ("Phase 1 · Week 1: LLM foundations and RAG", ["llmops:1-4", "x:biencoder", "x:augsbert", "rag:1-9"]),
    ("Phase 1 · Week 2: Agents and MCP", ["agents:1,2,10,11,12", "langgraph:1-6", "mcp:1,2,3,4,6,9"]),
    ("Phase 1 · Week 3: MLOps", ["mlops:1-4,6,11-18"]),
    ("Phase 1 · Week 4: LLMOps evals and fine-tuning", ["llmops:9-14,5-8", "x:lora", "rag:12"]),
    ("Phase 2: The rest of the core courses", ["mlops:5,7,8,9,10", "agents:3-9,13,14", "mcp:5,7,8", "rag:13-15"]),
    ("Phase 3: Reinforcement learning", ["rl:1-13"]),
]
BREADTH_TAGS = ("Classical ML and Deep Learning", "Machine Learning", "Deep Learning")
# Low priority in the plan: skip these in the daily ML breadth list
SKIP = re.compile(r"diffusion|\bkan\b|kolmogorov|t-?sne|dbscan|graph neural|\bgnn|federated|cuda|modelbit|databricks", re.I)


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read(300_000).decode("utf-8", "ignore")


def meta(url):
    for _ in range(2):
        try:
            s = get(url)
            t = re.search(r'<meta property="og:title" content="([^"]+)"', s)
            d = re.search(r'<meta property="article:published_time" content="([^"]+)"', s)
            return url, dict(title=html.unescape(t.group(1)).strip() if t else "", date=d.group(1)[:10] if d else "",
                             tags=[html.unescape(x) for x in re.findall(r'<meta property="article:tag" content="([^"]+)"', s)])
        except Exception:
            time.sleep(2)
    return url, dict(title="", date="", tags=[])


def parts(spec):
    out = []
    for p in spec.split(","):
        a, _, b = p.partition("-")
        out += range(int(a), int(b) + 1) if b else [int(a)]
    return out


def main():
    urls = re.findall(r"<loc>([^<]+)</loc>", get(SITE + "/sitemap-posts.xml"))
    with ThreadPoolExecutor(2) as ex:
        info = dict(ex.map(meta, urls))
    lessons = {}
    for url, m in info.items():
        if not m["title"]:
            continue
        for key, name, rx in COURSES:
            g = re.search(rx, url)
            if g:
                n = int(g.group(1))
                lessons[f"{key}:{n}"] = dict(id=f"dd-{key}-{n}", course=name, part=n, title=m["title"], url=url, date=m["date"])
        for key, path in EXTRA.items():
            if url.rstrip("/").endswith(path.rstrip("/")):
                lessons[f"x:{key}"] = dict(id=f"dd-{key}", course="Article", part=None, title=m["title"], url=url, date=m["date"])
    plan, missing = [], []
    for label, specs in PLAN:
        ids = []
        for spec in specs:
            course, _, nums = spec.partition(":")
            keys = [spec] if course == "x" else [f"{course}:{n}" for n in parts(nums)]
            for k in keys:
                (ids.append(lessons[k]["id"]) if k in lessons else missing.append(k))
        plan.append(dict(label=label, ids=ids))
    planned = {i for p in plan for i in p["ids"]}
    breadth = sorted(({"classical": "Classical ML and Deep Learning" in info[u]["tags"], **dict(id="dd-a-" + re.sub(r"[^a-z0-9]+", "-", u.split(".com/")[1].lower()).strip("-")[:70], course="ML breadth", part=None, url=u), **{k: m[k] for k in ("title", "date")}}
                      for u, m in info.items() if m["title"] and any(t in m["tags"] for t in BREADTH_TAGS) and not SKIP.search(m["title"] + " " + u) and not any(re.search(rx, u) for _, _, rx in COURSES)),
                     key=lambda x: (not x["classical"], x["date"]))
    breadth = [b for b in breadth if b["id"] not in planned]
    out = dict(source=SITE, built=time.strftime("%Y-%m-%d"), target="2026-11-30", plan=plan,
               lessons={v["id"]: v for v in lessons.values()}, breadth=breadth, not_on_site=missing)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print(f"{len(lessons)} course lessons, {sum(len(p['ids']) for p in plan)} in plan, {len(breadth)} breadth articles; not on site: {missing}")


if __name__ == "__main__":
    sys.exit(main())
