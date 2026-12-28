"""Learning from Skanda's review of filled forms.

After Radar fills a form it saves what each field held (the baseline). While the tab stays open, Radar re-reads it
every few seconds and keeps the latest value of each field (his version). Where his final value differs from the
baseline - he changed Radar's answer, or filled a box Radar left blank - that is a lesson. On later forms the same
question gets his answer: blank fields are filled with it, and a field holding the answer he corrected before is
replaced. Lessons can be forgotten from the Report page.

Never used automatically: visa/citizenship/salary/clearance questions (standing answers and Skanda handle those),
single checkboxes (consents, attestations), long or company-specific writing, file uploads and date boxes.
"""
import re

SCHEMA = """
CREATE TABLE IF NOT EXISTS form_values(job_id TEXT, label TEXT, type TEXT, base TEXT, base_src TEXT, yours TEXT,
  options TEXT, at TEXT, PRIMARY KEY(job_id, label));
CREATE TABLE IF NOT EXISTS lessons(job_id TEXT, label TEXT, key TEXT, type TEXT, radar TEXT, yours TEXT, company TEXT,
  title TEXT, at TEXT, PRIMARY KEY(job_id, label));
CREATE TABLE IF NOT EXISTS lessons_forgotten(key TEXT, yours TEXT, at TEXT, PRIMARY KEY(key, yours));
"""

NEVER = re.compile(r"sponsor|visa|immigration|work permit|citizen|permanent resident|green card|authori[sz]ed to work|"
                   r"eligib\w* to work|right to work|export|clearance|\bitar\b|u\.?s\.? person|salary|compensation|pay (range|expectation)|"
                   r"password|signature|social security|\bssn\b|date of birth|"
                   # one-time codes: a saved digit would be typed into the next site's verification page (Ford, Coinbase, Oracle)
                   r"verification code|one[- ]time (code|pass)|\botp\b|passcode|security code|confirmation code", re.I)
SKIP_TYPES = {"file", "date part", "password", "checkbox"}  # single checkboxes are consents / attestations
MAX_ANSWER = 120


def key(label):
    """The question with required markers, punctuation and case removed, so the same question matches across sites."""
    s = (label or "").lower()
    s = re.sub(r"\((required|optional)\)|\brequired\b|\*", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm(v):
    return re.sub(r"\s+", " ", (v or "")).strip().lower()


def record(c, job_id, fields, at, radar=False):
    """Stores one read of the tab. radar=True: what Radar just filled, which becomes the baseline. Otherwise Skanda's
    current version; a field seen for the first time gets that first value as its baseline (Workday shows earlier
    steps only when he goes back, and the first read comes before his edits)."""
    for f in fields:
        if not f.get("label") or f.get("type") in ("file", "password"):
            continue
        label, value = f["label"][:300], (f.get("value") or "")[:2000]
        opts = "\n".join(f.get("options") or [])[:4000]
        row = c.execute("SELECT base_src, base, yours FROM form_values WHERE job_id=? AND label=?", (job_id, label)).fetchone()
        if radar:
            if row is None:
                c.execute("INSERT INTO form_values VALUES(?,?,?,?,?,?,?,?)", (job_id, label, f.get("type", ""), value, "radar", value, opts, at))
            # Radar's fill replaces a first-seen baseline. It replaces an earlier Radar baseline only where he hasn't
            # edited the field since: then the new value is Radar's (a later pass filled it), not his.
            elif row[0] != "radar" or norm(row[1]) == norm(row[2]):
                c.execute("UPDATE form_values SET base=?, base_src='radar', yours=?, options=?, at=? WHERE job_id=? AND label=?", (value, value, opts, at, job_id, label))
        elif row is None:
            c.execute("INSERT INTO form_values VALUES(?,?,?,?,?,?,?,?)", (job_id, label, f.get("type", ""), value, "seen", value, opts, at))
        else:
            c.execute("UPDATE form_values SET yours=?, options=?, at=? WHERE job_id=? AND label=?", (value, opts, at, job_id, label))


def diff(rows):
    """Lessons from one job's stored values: fields where his final value differs from the baseline and isn't empty."""
    out = []
    for r in rows:
        if norm(r["yours"]) and norm(r["yours"]) != norm(r["base"]) and r["type"] not in ("file", "password"):
            out.append(dict(label=r["label"], key=key(r["label"]), type=r["type"], radar=r["base"], yours=r["yours"]))
    return out


def relearn(c, job, at):
    """Recomputes the job's lessons from its stored values."""
    rows = c.execute("SELECT * FROM form_values WHERE job_id=?", (job["id"],)).fetchall()
    c.execute("DELETE FROM lessons WHERE job_id=?", (job["id"],))
    found = diff(rows)
    for l in found:
        c.execute("INSERT INTO lessons VALUES(?,?,?,?,?,?,?,?,?)", (job["id"], l["label"], l["key"], l["type"], l["radar"], l["yours"], job["company"], job["title"], at))
    return found


def usable(lesson, company=""):
    """Whether a lesson may be filled in automatically on another form."""
    if lesson["type"] in SKIP_TYPES or lesson["type"] == "textarea":
        return False
    if NEVER.search(lesson["label"]) or len(lesson["yours"]) > MAX_ANSWER:
        return False
    if re.fullmatch(r"\s*full name\s*\*?\s*", lesson["label"], re.I):
        return False  # Oracle Recruiting labels its e-signature box just "Full Name"; signing stays his
    src = norm(lesson.get("company"))
    # "Why Snowflake?" answers and anything naming the company belong to that company only.
    if src and src != norm(company) and (src in norm(lesson["yours"]) or src in norm(lesson["label"])):
        return False
    return True


def bank(c, company=""):
    """Lessons that can be used on a form for `company`: newest per question, minus forgotten ones."""
    forgot = {(r[0], norm(r[1])) for r in c.execute("SELECT key, yours FROM lessons_forgotten")}
    seen, out = set(), []
    for r in c.execute("SELECT * FROM lessons ORDER BY at DESC"):
        l = dict(r)
        if l["key"] in seen or (l["key"], norm(l["yours"])) in forgot or not usable(l, company):
            continue
        seen.add(l["key"])
        out.append(l)
    return out


def _option(field, want):
    opts = field.get("options") or []
    if not opts:
        return want
    return next((o for o in opts if norm(o) == norm(want)), None)


def answers_for(fields, lessons):
    """Fills to make on a form from the lessons: blank fields with the same question, and fields still holding the
    answer he corrected before. Choice fields only get an answer that is one of their options."""
    by_key = {l["key"]: l for l in lessons}
    out = []
    for f in fields:
        l = by_key.get(key(f.get("label")))
        if not l or f.get("type") in SKIP_TYPES or NEVER.search(f.get("label") or ""):
            continue
        cur = norm(f.get("value"))
        if cur == norm(l["yours"]):
            continue
        if cur and not (norm(l["radar"]) and cur == norm(l["radar"])):
            continue  # someone (him or the site) already put a different answer there
        if f["type"] == "checkbox group":
            want = [_option(f, x) for x in l["yours"].split("; ")]
            if None in want:
                continue
            out.append(dict(id=f["id"], label=f["label"], answer="", choices=want, replace=bool(cur), lesson=l))
            continue
        want = _option(f, l["yours"]) if f["type"] in ("select", "radio") else l["yours"]
        if want is None:
            continue
        out.append(dict(id=f["id"], label=f["label"], answer=want, replace=bool(cur), lesson=l))
    return out


def prompt_block(lessons, limit=60):
    """The lessons as text for Claude's form answerer: his own answers override its guesses."""
    if not lessons:
        return ""
    lines = [f'- "{l["label"][:160]}" -> {l["yours"]}' for l in lessons[:limit]]
    return ("\n\n## Answers the applicant gave when reviewing earlier forms\n"
            "Use the same answer when this form asks the same question (worded the same or nearly so). "
            "They override your own reading of the profile.\n" + "\n".join(lines))
