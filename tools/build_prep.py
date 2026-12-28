#!/usr/bin/env python3
"""Puts the interview-prep content and its page code into web/index.html.

Sources (edit these, never the generated blocks in index.html):
  prep/<round>.json     one file per interview round (format: prep/SCHEMA.md)
  prep/companies.json   reported interview loops per company
  prep/prep_ui.js, prep/prep_ui.css   the page

Run: python3 tools/build_prep.py        (safe to run again; the server reads index.html fresh on every request)
"""
import hashlib, json, os, re, sys

D = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(D, "prep")
ROUNDS = ["dsa", "aicode", "sysdesign", "mldesign", "mlconcepts", "behavioral"]
S = lambda v: v.strip() if isinstance(v, str) else ""
L = lambda v: [S(x) for x in v if S(x)] if isinstance(v, list) else []
URL = lambda v: S(v) if re.match(r"https?://", S(v)) else ""
SRC = lambda v: [{"title": S(x.get("title")), "url": URL(x.get("url"))} for x in (v if isinstance(v, list) else []) if isinstance(x, dict) and URL(x.get("url"))]


def round_(rid):
    """One round file, cleaned. Task ids come from position (round-unit-letter), so progress survives a text edit."""
    f = os.path.join(P, rid + ".json")
    if not os.path.exists(f):
        return None
    try:
        r = json.load(open(f))
    except ValueError:  # still being written
        return None
    fm = r.get("format") or {}
    units = []
    for i, u in enumerate(r.get("units") or []):
        uid = f"{rid}-{i + 1:02d}"
        tasks = [{"id": f"{uid}-{chr(97 + k)}", "text": S(t.get("text")), "url": URL(t.get("url")), "level": S(t.get("level")).lower(),
                  "hint": S(t.get("hint")), "answer": t.get("answer").rstrip() if isinstance(t.get("answer"), str) else ""}
                 for k, t in enumerate(u.get("tasks") or []) if isinstance(t, dict) and S(t.get("text"))][:26]
        if tasks:
            units.append({"id": uid, "title": S(u.get("title")), "minutes": u.get("minutes") if isinstance(u.get("minutes"), int) else 0,
                          "learn": S(u.get("learn")), "code": u.get("code").rstrip() if isinstance(u.get("code"), str) else "", "tasks": tasks})
    return {"title": S(r.get("title")),
            "format": {"what": S(fm.get("what")), "length": S(fm.get("length")), "scored_on": L(fm.get("scored_on")), "changed_2026": L(fm.get("changed_2026"))},
            "framework": [{"step": S(x.get("step")), "minutes": x.get("minutes") if isinstance(x.get("minutes"), (int, float)) else 0, "detail": S(x.get("detail"))}
                          for x in r.get("framework") or [] if isinstance(x, dict) and S(x.get("step"))],
            "cheats": [{"title": S(x.get("title")), "body": x.get("body").rstrip() if isinstance(x.get("body"), str) else ""} for x in r.get("cheats") or [] if isinstance(x, dict) and S(x.get("title"))],
            "units": units, "mistakes": L(r.get("mistakes")), "sources": SRC(r.get("sources"))}


def companies():
    f = os.path.join(P, "companies.json")
    if not os.path.exists(f):
        return {"companies": []}
    out = []
    for c in json.load(open(f)).get("companies") or []:
        if not S(c.get("company")):
            continue
        out.append({"company": S(c.get("company")),
                    "stages": [{"name": S(x.get("name")), "detail": S(x.get("detail"))} for x in c.get("stages") or [] if isinstance(x, dict) and S(x.get("name"))],
                    "ml_difference": S(c.get("ml_difference")), "ai_tools": S(c.get("ai_tools")), "in_person": S(c.get("in_person")),
                    "distinctive": L(c.get("distinctive")), "prepare_first": L(c.get("prepare_first")),
                    "confidence": S(c.get("confidence")).lower() if S(c.get("confidence")).lower() in ("high", "medium", "low") else "low",
                    "confidence_why": S(c.get("confidence_why")), "sources": SRC(c.get("sources"))})
    return {"companies": out}


def block(html, start, end, body, before):
    """Replace the text between two markers, or put a new marked block in front of `before` the first time."""
    new = start + "\n" + body + "\n" + end
    if start in html:
        a, b = html.index(start), html.index(end) + len(end)
        return html[:a] + new + html[b:]
    if before not in html:
        sys.exit(f"index.html: can't find {before!r}")
    return html.replace(before, new + "\n" + before, 1)


def main():
    rounds = {r: d for r in ROUNDS if (d := round_(r))}
    bank = {"rounds": rounds, "companies": companies()}
    data = json.dumps(bank, ensure_ascii=False, separators=(",", ":"))
    bank = dict(v=hashlib.sha1(data.encode()).hexdigest()[:10], **bank)
    os.makedirs(os.path.join(D, "data"), exist_ok=True)
    with open(os.path.join(D, "data", "prep_bank.json"), "w") as fh:  # private: served by radar.py at /api/prep_bank, never in the page
        fh.write(json.dumps(bank, ensure_ascii=False, separators=(",", ":")))
    data = '{"v":"","rounds":{},"companies":{"companies":[]}}'  # the page starts empty and fetches the bank
    f = os.path.join(D, "web", "index.html")
    html = open(f).read()
    # The old checklist page this replaces.
    html = "".join(l for l in html.splitlines(True) if not l.startswith(("const PREP=[", "const studyId=", "function prep(){const w=el(\"div\",\"prep\"),b=el(\"div\",\"pwrap\"),total=PREP")))
    html = block(html, "/*PREP-CSS-START*/", "/*PREP-CSS-END*/", open(os.path.join(P, "prep_ui.css")).read().strip(), "</style></head>")
    html = block(html, "<!--PREP-DATA-START-->", "<!--PREP-DATA-END-->", '<script type="application/json" id="prepBank">' + data + "</script>", "<script>\n")
    html = block(html, "//PREP-JS-START", "//PREP-JS-END", open(os.path.join(P, "prep_ui.js")).read().strip(), "let done=new Set();")
    open(f, "w").write(html)
    for r in ROUNDS:
        d = rounds.get(r)
        print(f"{r:11}", "missing" if not d else f"{len(d['units'])} units, {sum(len(u['tasks']) for u in d['units'])} tasks, {len(d['cheats'])} cards, {len(d['sources'])} sources")
    print("companies  ", len(bank["companies"]["companies"]), "| written to data/prep_bank.json")


if __name__ == "__main__":
    main()
