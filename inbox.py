"""Reads replies to job applications from the application inbox and records what happened.

Read-only: the mailbox is opened with EXAMINE (readonly) and messages are fetched with BODY.PEEK, so
nothing is marked read, moved, deleted or sent. Only job-related messages are kept or sent to Claude;
job-alert newsletters and everything else are skipped and not stored.

Keychain item: job-radar-inbox (account = the Gmail address used on applications, secret = app password).
"""
import datetime as dt
import email
import email.policy
import imaplib
import json
import os
import re
import subprocess

import outreach
import scoring

D = os.path.dirname(os.path.abspath(__file__))
SERVICE = "job-radar-inbox"
SINCE = dt.date(2026, 10, 1)  # first applications went out 2026-10-11
ATS_SENDERS = re.compile(r"greenhouse|lever\.co|ashbyhq|myworkday|workday|icims|smartrecruiters|successfactors|oraclecloud|taleo|jobvite|"
                         r"workablemail|workable|bamboohr|recruitee|teamtailor|rippling|gem\.com|avature|eightfold|phenom|hirevue|codesignal|"
                         r"hackerrank|karat|codility|talent|recruit|careers|jobs@|hiring|people@|hr@", re.I)
ALERTS = re.compile(r"linkedin|indeed|glassdoor|ziprecruiter|jobright|handshake|wellfound|dice\.com|monster|simplify|builtin|otta|welcometothejungle|"
                    r"hired\.com|lensa|jooble|talent\.com|careerbuilder", re.I)
KEYWORDS = re.compile(r"your application|applying|application (for|to|received)|thank you for (your )?(interest|applying)|candidacy|"
                      r"next steps|interview|assessment|coding challenge|move forward|other candidates|not (be )?moving forward|"
                      r"position has been filled|offer|recruiter|hiring team", re.I)
KINDS = ("applied", "rejected", "interview", "assessment", "offer", "recruiter", "other")
RAW_QUERY = ('after:{since} -category:promotions -category:social (application OR applying OR applied OR candidacy OR interview OR '
             'assessment OR "next steps" OR "other candidates" OR "moving forward" OR offer OR recruiter OR "hiring team")')


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS inbox(msg_id TEXT PRIMARY KEY, received TEXT, sender TEXT, subject TEXT,
                 company TEXT, role TEXT, kind TEXT, evidence TEXT, confidence TEXT, match_company TEXT, match_role TEXT,
                 state TEXT, applied TEXT, at TEXT)""")
    c.execute("CREATE TABLE IF NOT EXISTS inbox_runs(at TEXT, checked INT, kept INT, recorded INT, error TEXT)")


def text_of(msg):
    part = msg.get_body(preferencelist=("plain", "html"))
    if not part:
        return ""
    try:
        t = part.get_content()
    except Exception:
        return ""
    if part.get_content_type() == "text/html":
        t = re.sub(r"<(style|script).*?</\1>", " ", t, flags=re.S | re.I)
        t = re.sub(r"<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", t, flags=re.I)
        t = re.sub(r"<[^>]+>", " ", t)
    import html
    t = html.unescape(t)
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


def job_related(sender, subject, body, company_keys):
    """True for mail worth classifying. Job-alert newsletters are never kept."""
    if ALERTS.search(sender):
        return False
    hay = f"{subject}\n{body[:3000]}".lower()
    named = any(k and len(k) > 2 and re.search(r"\b" + re.escape(k) + r"\b", hay) for k in company_keys)
    return bool(ATS_SENDERS.search(sender) and KEYWORDS.search(hay)) or bool(named and KEYWORDS.search(hay))


def fetch(account, password, since=SINCE, seen=(), imap=imaplib.IMAP4_SSL):
    """New messages from All Mail since `since`, read-only. Yields (msg_id, date, sender, subject, body)."""
    M = imap("imap.gmail.com")
    M.login(account, password)
    try:
        M.select('"[Gmail]/All Mail"', readonly=True)
        q = RAW_QUERY.format(since=since.strftime("%Y/%m/%d"))
        typ, data = M.uid("SEARCH", "X-GM-RAW", '"' + q.replace('"', '\\"') + '"')
        uids = (data[0] or b"").split() if typ == "OK" else []
        for uid in uids[-1500:]:
            typ, d = M.uid("FETCH", uid, "(BODY.PEEK[])")
            if typ != "OK" or not d or not isinstance(d[0], tuple):
                continue
            msg = email.message_from_bytes(d[0][1], policy=email.policy.default)
            mid = (msg.get("Message-ID") or f"uid-{uid.decode()}").strip()
            if mid in seen:
                continue
            try:
                when = email.utils.parsedate_to_datetime(msg.get("Date")).date().isoformat()
            except Exception:
                when = ""
            yield mid, when, str(msg.get("From", "")), str(msg.get("Subject", "")), text_of(msg)
    finally:
        try:
            M.logout()
        except Exception:
            pass


def classify(batch):
    """Claude labels a batch of messages. batch: [{id, from, subject, date, text}]."""
    p = subprocess.run([os.path.expanduser("~/.local/node/bin/node"), os.path.join(D, "apply", "reply_classify.mjs")],
                       input=json.dumps({"messages": batch}), capture_output=True, text=True, timeout=300, cwd=D)
    try:
        out = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError((p.stderr or "no output")[-300:])
    if out.get("error"):
        raise RuntimeError(out["error"])
    return {r["id"]: r for r in out.get("results", [])}


def match(company, role, rows):
    """The tracker row this email is about: same company, then the role with the most words in common."""
    key = scoring.company_key(company or "")
    if not key:
        return None
    same = [r for r in rows if scoring.company_key(r["company"]) == key or (len(key) > 3 and scoring.company_key(r["company"]).startswith(key))]
    if not same:
        return None
    if len(same) == 1:
        return same[0]
    words = set(re.findall(r"[a-z0-9]+", (role or "").lower())) - {"engineer", "the", "and", "of", "a", "i", "ii", "iii"}
    score = lambda r: len(words & set(re.findall(r"[a-z0-9]+", r["role"].lower())))
    ranked = sorted(same, key=lambda r: (-score(r), r["date"] or ""))
    # Two roles at the same company that fit equally well: leave it for the user rather than guess.
    if not words or score(ranked[0]) == 0 or score(ranked[0]) == score(ranked[1]):
        return None
    return ranked[0]
