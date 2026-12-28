"""Job-alert emails as a source of roles.

Reads only the alert emails that job sites send to the job-search Gmail (Keychain item job-radar-gmail), read-only:
the mailbox is opened read-only, messages are fetched with BODY.PEEK (nothing is marked read), and nothing is kept
except each role's title, company, place and link. LinkedIn itself is never opened: everything comes from the email
LinkedIn sent. A role's posting date is not in the email, so it is left unknown.
"""
import email, email.utils, imaplib, json, os, re, time

from sources import is_us, wanted_title

SERVICE = "job-radar-gmail"
LINKEDIN_SENDERS = ("jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com")
DAYS = 10
HEAD = re.compile(r"^(?:your job alert|\d+\+?\s+new jobs?\b|new jobs? match|manage alerts|see all jobs|jobs? similar to|top job picks|view all jobs)", re.I)
NOTE = re.compile(r"^(?:[\d,]+\+?\s+(?:connections?|school alum\w*|company alum\w*|applicants?|alum\w*).*|top applicant|actively recruiting|fast growing|easy apply|"
                  r"this company is .*|be an early applicant|promoted|your profile matches.*|\d+ of \d+ skills match.*|apply with resume.*)$", re.I)
PAY = re.compile(r"^\$[\d.,]+\s?[KkMm]?(?:\s*-\s*\$[\d.,]+\s?[KkMm]?)?\s*(?:/|per)\s*(?:year|yr|hour|hr|month)\b.*$")


def parse_linkedin(text):
    """Roles in one LinkedIn alert email (its plain-text part): [{company, title, location, url, ats}]."""
    out = []
    for block in re.split(r"\n[ \t]*-{10,}[ \t]*(?:\n|$)", text.replace("\r\n", "\n")):
        m = re.search(r"View job:\s*(https?://\S+)", block)
        jid = m and re.search(r"/jobs/view/(\d+)", m.group(1))
        if not jid:
            continue
        lines = [l.strip() for l in block[:m.start()].splitlines()]
        pay = next((l for l in lines if PAY.match(l)), None)
        lines = [l for l in lines if l and not HEAD.search(l) and not NOTE.match(l) and not PAY.match(l) and "http" not in l.lower()]
        if len(lines) < 3:  # title, company, place: a card missing one of them is not guessed at
            continue
        title, company, place = lines[-3:]
        out.append(dict(company=company, title=title, location=place, url=f"https://www.linkedin.com/jobs/view/{jid.group(1)}/", posted=None, text="", salary=pay, ats=f"li:{jid.group(1)}"))
    return out


WATCH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "alert_watch.json")


def alert_query(text):
    """What the alert searches for, from the email's first line: 'Your job alert for <search> in <place>'. '' if absent."""
    m = re.search(r"Your job alert for\s+(.+?)\s+in\s+[A-Z][^\n]*?\s*\n", text.replace("\r\n", "\n") + "\n")
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def save_watch(queries, path=None):
    """The searches of the alerts that sent mail lately: lets Radar say which companies an alert is already watching."""
    path = path or WATCH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(dict(at=time.time(), queries=sorted(set(q for q in queries if q))), f, indent=1)
    os.replace(path + ".tmp", path)


def fetch(account, password, days=DAYS, imap=imaplib.IMAP4_SSL, queries=None):
    """Every role in the LinkedIn alert emails of the last `days` days, newest email first, one row per LinkedIn job id.
    `queries`, when given a list, collects each alert's search text."""
    m = imap("imap.gmail.com", 993)
    m.login(account, password)
    jobs = {}
    try:
        m.select('"[Gmail]/All Mail"', readonly=True)
        _, found = m.search(None, "X-GM-RAW", '"from:(' + " OR ".join(LINKEDIN_SENDERS) + f') newer_than:{days}d"')
        ids = found[0].split()
        if ids:
            _, parts = m.fetch(b",".join(ids), "(BODY.PEEK[])")
            for part in reversed(parts):
                if not isinstance(part, tuple):
                    continue
                msg = email.message_from_bytes(part[1])
                for p in msg.walk():
                    if p.get_content_type() == "text/plain":
                        text = (p.get_payload(decode=True) or b"").decode(p.get_content_charset() or "utf-8", "ignore")
                        if queries is not None:
                            queries.append(alert_query(text))
                        for j in parse_linkedin(text):
                            jobs.setdefault(j["ats"], j)
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return list(jobs.values())


def linkedin():
    """Wanted US roles from LinkedIn's alert emails. Raises when the job-search Gmail isn't saved in Keychain."""
    import outreach
    account, password = outreach.keychain(SERVICE)
    if not (account and password):
        raise RuntimeError("Not set up: the job-search Gmail isn't saved in Keychain (job-radar-gmail)")
    queries = []
    jobs = fetch(account, password, queries=queries)
    save_watch(queries)
    return [j for j in jobs if wanted_title(j["title"]) and is_us(j["location"])]
