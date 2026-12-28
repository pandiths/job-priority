"""Recruiter outreach: find recruiters with Apollo, draft a note with Claude, send it from the job-search Gmail.

Nothing is sent without the user pressing Send on that one email. Apollo's people search is free; revealing a
person's email and LinkedIn costs Apollo credits, so it happens only per person, on request.
Keys live in macOS Keychain: apollo-api-key (Apollo key for searching people and revealing emails),
apollo-lists-key (Apollo key for the account whose saved lists you sync), job-radar-gmail (account = Gmail address,
password = a Google app password).
"""
import datetime as dt
import imaplib
import json
import os
import re
import smtplib
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import make_msgid

APOLLO = "https://api.apollo.io/api/v1"
RECRUITER_TITLES = ["recruiter", "technical recruiter", "talent acquisition", "talent partner", "sourcer", "university recruiter", "recruiting"]
# Engineering-focused recruiters first.
TITLE_RANK = re.compile(r"technical|engineering|software|machine learning|\bml\b|\bai\b|tech", re.I)
ATS_HOSTS = re.compile(r"(greenhouse\.io|ashbyhq\.com|lever\.co|myworkdayjobs\.com|smartrecruiters\.com|workable\.com|icims\.com|"
                       r"jobvite\.com|rippling\.com|applytojob\.com|oraclecloud\.com|jobright\.ai|linkedin\.com|ycombinator\.com|"
                       r"bamboohr\.com|recruitee\.com|teamtailor\.com|dover\.com|pinpointhq\.com|avature\.net|eightfold\.ai)$")
MAX_SENDS_PER_DAY = 20
RESEND_AFTER_DAYS = 30
FOLLOW_UP_DAYS = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts(person_id TEXT PRIMARY KEY, job_id TEXT, company TEXT, first_name TEXT, name TEXT,
  title TEXT, has_email INT, linkedin TEXT, email TEXT, email_status TEXT, revealed_at TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS outreach(id INTEGER PRIMARY KEY, person_id TEXT, job_id TEXT, company TEXT, role TEXT,
  email TEXT, subject TEXT, body TEXT, sent_at TEXT, message_id TEXT, via TEXT);
"""


def migrate(c):
    if "via" not in [r[1] for r in c.execute("PRAGMA table_info(outreach)")]:
        c.execute("ALTER TABLE outreach ADD COLUMN via TEXT")
    if "source" not in [r[1] for r in c.execute("PRAGMA table_info(contacts)")]:
        c.execute("ALTER TABLE contacts ADD COLUMN source TEXT")


def keychain(service, account=None):
    """(account, secret) for a Keychain item, or (None, None). With account, that exact item."""
    who = ["-a", account] if account else []
    attrs = subprocess.run(["security", "find-generic-password", *who, "-s", service], capture_output=True, text=True).stdout
    acct = re.search(r'"acct"<blob>="([^"]*)"', attrs)
    secret = subprocess.run(["security", "find-generic-password", *who, "-s", service, "-w"], capture_output=True, text=True).stdout.rstrip("\n")
    return (acct.group(1) if acct else None), (secret or None)


# Optional, private: data/apollo_accounts.json lists Keychain accounts for apollo-api-key in the order to try,
# e.g. ["personal", "backup"]. A later key is used only when Apollo says the earlier one has run out of credits.
APOLLO_ACCOUNTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "apollo_accounts.json")


def search_keys():
    try:
        with open(APOLLO_ACCOUNTS) as f:
            order = [a for a in json.load(f) if isinstance(a, str) and a]
    except (OSError, ValueError):
        order = []
    keys = [keychain(SEARCH_KEY, a)[1] for a in order]
    keys = [k for k in keys if k]
    return keys or [keychain(SEARCH_KEY)[1]]


def guess_domain(company, url):
    """The company's web domain: the posting's own site when it isn't an applicant-tracking host, else company.com."""
    host = urllib.parse.urlparse(url).netloc.lower().split(":")[0]
    if host and not ATS_HOSTS.search(host):
        parts = host.split(".")
        return ".".join(parts[-3:]) if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in ("co", "com") else ".".join(parts[-2:])
    return re.sub(r"[^a-z0-9]", "", company.lower()) + ".com"


SEARCH_KEY, LISTS_KEY = "apollo-api-key", "apollo-lists-key"


def apollo(path, params=None, opener=urllib.request.urlopen, method="POST", body=None, key_service=SEARCH_KEY):
    if key_service == SEARCH_KEY:
        keys = search_keys()
    else:
        _, key = keychain(key_service)
        # Until a separate lists key is saved, lists come from the first search account only (never a backup key).
        keys = [key or search_keys()[0]]
    keys = [k for k in keys if k]
    if not keys:
        raise RuntimeError(f"No Apollo API key saved as {key_service}. Create one in Apollo (Settings > Integrations > API) and run: security add-generic-password -a apollo -s {key_service} -w")
    query = f"?{urllib.parse.urlencode(params, doseq=True)}" if params else ""
    data = None if method == "GET" else json.dumps(body or {}).encode()
    for i, key in enumerate(keys):
        req = urllib.request.Request(f"{APOLLO}/{path}{query}", data=data, method=method,
                                     headers={"x-api-key": key, "Content-Type": "application/json", "Cache-Control": "no-cache", "Accept": "application/json"})
        try:
            with opener(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")
            if e.code == 422 and "insufficient credits" in msg.lower() and i + 1 < len(keys):
                continue  # this account is out of credits; try the next key
            raise RuntimeError(f"Apollo said {e.code}: {msg[:200]}")


def company_key(name):
    """'Stripe, Inc.' -> 'stripe': for matching company names and guessing domains."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(inc|llc|ltd|corp|corporation|company|co|technologies|holdings)\b\.?", "", (name or "").lower()))


def company_job(name):
    """A stand-in for a job when the user searches by company name only."""
    name = re.sub(r"\s+", " ", (name or "").strip())[:120]
    return dict(id="co:" + company_key(name), company=name, title="", url="", text="")


def search_people(domains=None, org_ids=None, opener=urllib.request.urlopen):
    """Free Apollo people search for recruiters, by company domain or Apollo company id."""
    params = {"person_titles[]": RECRUITER_TITLES, "per_page": 25, "page": 1}
    if domains:
        params["q_organization_domains_list[]"] = domains
    if org_ids:
        params["organization_ids[]"] = org_ids
    return apollo("mixed_people/api_search", params, opener=opener).get("people") or []


def save_people(c, job, people):
    for p in people:
        c.execute("INSERT INTO contacts(person_id, job_id, company, first_name, title, has_email) VALUES(?,?,?,?,?,?) "
                  "ON CONFLICT(person_id) DO UPDATE SET title=excluded.title, has_email=excluded.has_email",
                  (p["id"], job["id"], job["company"], p.get("first_name") or "", p.get("title") or "", int(bool(p.get("has_email")))))
    c.commit()
    return contacts(c, job, [p["id"] for p in people])


def find(c, job, domain=None, org_id=None, opener=urllib.request.urlopen):
    """Free Apollo search for recruiters at a domain or Apollo company. Saves and returns them, engineering recruiters first."""
    return save_people(c, job, search_people([domain] if domain else None, [org_id] if org_id else None, opener))


def find_by_name(c, job, name, opener=urllib.request.urlopen):
    """Recruiters from a company name, free when name.com is the company's domain.
    Returns {contacts} or {need_lookup} when the guess finds nobody at that company."""
    name = name.strip()
    if re.fullmatch(r"(https?://)?(www\.)?[\w.-]+\.[a-z]{2,}/?", name, re.I):
        domain = re.sub(r"^(https?://)?(www\.)?", "", name, flags=re.I).strip("/").lower()
        return dict(contacts=find(c, job, domain=domain, opener=opener), searched=domain)
    key, guess = company_key(name), company_key(name) + ".com"
    people = search_people([guess], None, opener)
    # name.com can belong to a different company; keep results only when the employer name matches.
    org = lambda p: company_key((p.get("organization") or {}).get("name", ""))
    same = [p for p in people if key and org(p) and (key in org(p) or org(p) in key)]
    if same:
        return dict(contacts=save_people(c, job, same), searched=guess)
    return dict(need_lookup=True, searched=guess)


def lists(opener=urllib.request.urlopen):
    """Your Apollo contact lists. Free."""
    return [dict(id=l["id"], name=l.get("name") or "", count=l.get("cached_count") or 0)
            for l in apollo("labels", opener=opener, method="GET", key_service=LISTS_KEY) if l.get("modality") == "contacts"]


def sync_contacts(c, label_id=None, opener=urllib.request.urlopen, max_pages=5):
    """Copies contacts saved in your Apollo account (all, or one list) into Job Radar. Free: no reveal needed."""
    seen = 0
    for page in range(1, max_pages + 1):
        body = {"sort_by_field": "contact_created_at", "page": page, "per_page": 100}
        if label_id:
            body["contact_label_ids"] = [label_id]
        found = apollo("contacts/search", opener=opener, body=body, key_service=LISTS_KEY).get("contacts") or []
        for p in found:
            company = p.get("organization_name") or (p.get("account") or {}).get("name") or ""
            if not company:
                continue
            c.execute("INSERT INTO contacts(person_id, job_id, company, first_name, name, title, has_email, linkedin, email, email_status, revealed_at, source) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(person_id) DO UPDATE SET name=excluded.name, title=excluded.title, company=excluded.company, "
                      "has_email=excluded.has_email, linkedin=coalesce(nullif(excluded.linkedin,''), contacts.linkedin), email=coalesce(nullif(excluded.email,''), contacts.email), "
                      "email_status=coalesce(nullif(excluded.email_status,''), contacts.email_status), source=excluded.source",
                      (p.get("person_id") or "c:" + p["id"], "", company, p.get("first_name") or "", p.get("name") or "", p.get("title") or "",
                       int(bool(p.get("email"))), p.get("linkedin_url") or "", p.get("email") or "", p.get("email_status") or "", p.get("created_at") or "", "apollo-list"))
            seen += 1
        if len(found) < 100:
            break
    c.commit()
    return seen


def saved_companies(c):
    """Companies with people you saved in Apollo, newest first."""
    return [dict(r) for r in c.execute("SELECT company, count(*) people, sum(email<>'') with_email, max(revealed_at) latest FROM contacts "
                                       "WHERE source='apollo-list' GROUP BY company ORDER BY latest DESC")]


def lookup_company(name, opener=urllib.request.urlopen):
    """Apollo company search by name. Costs 1 Apollo credit."""
    r = apollo("mixed_companies/search", {"q_organization_name": name.strip(), "per_page": 8, "page": 1}, opener=opener)
    return [dict(id=o["id"], name=o.get("name") or "", domain=o.get("primary_domain") or "", linkedin=o.get("linkedin_url") or "")
            for o in (r.get("organizations") or []) + (r.get("accounts") or []) if o.get("id")]


def contacts(c, job, ids=None):
    key = company_key(job["company"])
    rows = [dict(r) for r in c.execute("SELECT * FROM contacts") if company_key(r["company"]) == key]
    if ids is not None:
        rows = [r for r in rows if r["person_id"] in ids or r["email"]]
    sent = {r["person_id"]: r["sent_at"] for r in c.execute("SELECT person_id, max(sent_at) sent_at FROM outreach GROUP BY person_id")}
    for r in rows:
        r["sent_at"] = sent.get(r["person_id"])
    rows.sort(key=lambda r: (not r["email"], not TITLE_RANK.search(r["title"] or ""), not r["has_email"], r["first_name"]))
    return rows


def reveal(c, person_id, opener=urllib.request.urlopen):
    """Apollo enrichment for one person: full name, LinkedIn, work email. Costs Apollo credits (about 1 for an email)."""
    p = apollo("people/match", {"id": person_id, "reveal_personal_emails": "false"}, opener=opener).get("person") or {}
    c.execute("UPDATE contacts SET name=?, linkedin=?, email=?, email_status=?, title=coalesce(?, title), revealed_at=? WHERE person_id=?",
              (p.get("name") or "", p.get("linkedin_url") or "", p.get("email") or "", p.get("email_status") or "", p.get("title"),
               dt.datetime.now().isoformat(timespec="seconds"), person_id))
    c.commit()
    return dict(c.execute("SELECT * FROM contacts WHERE person_id=?", (person_id,)).fetchone())


def check_send(c, contact, subject, body, allow_unverified=False, today=None):
    """Why this email must not be sent, or None."""
    today = today or dt.date.today()
    if not contact or not contact["email"]:
        return "Reveal the recruiter's email first."
    if not subject.strip() or not body.strip():
        return "The subject and message can't be empty."
    if contact["email_status"] != "verified" and not allow_unverified:
        return f"Apollo marks this email as {contact['email_status'] or 'unknown'}, not verified. Tick 'send anyway' if you're sure."
    sent_today = c.execute("SELECT count(*) FROM outreach WHERE substr(sent_at,1,10)=?", (today.isoformat(),)).fetchone()[0]
    if sent_today >= MAX_SENDS_PER_DAY:
        return f"Already sent {MAX_SENDS_PER_DAY} cold emails today. More can hurt the address's reputation; send tomorrow."
    last = c.execute("SELECT max(sent_at) FROM outreach WHERE lower(email)=lower(?)", (contact["email"],)).fetchone()[0]
    if last and (today - dt.date.fromisoformat(last[:10])).days < RESEND_AFTER_DAYS:
        return f"You emailed {contact['email']} on {last[:10]}. Use the Follow up panel instead of a new cold email."
    return None


def save_draft(msg, account, password, imap=imaplib.IMAP4_SSL):
    """Puts the message in the Gmail Drafts folder, for networks that block sending mail directly."""
    m = imap("imap.gmail.com", 993)
    try:
        m.login(account, password)
        typ, data = m.append('"[Gmail]/Drafts"', "\\Draft", None, msg.as_bytes())
        if typ != "OK":
            raise RuntimeError(f"Gmail didn't save the draft: {data}")
    finally:
        m.logout()


def send(c, job, contact, subject, body, attachment=None, sender_name="", allow_unverified=False, smtp=smtplib.SMTP_SSL, imap=imaplib.IMAP4_SSL):
    """Sends through Gmail SMTP. If the network blocks SMTP, saves the email to Gmail Drafts instead."""
    why = check_send(c, contact, subject, body, allow_unverified)
    if why:
        return dict(ok=False, error=why)
    account, app_password = keychain("job-radar-gmail")
    app_password = (app_password or "").replace(" ", "")  # Google shows app passwords in groups of four
    if not (account and app_password):
        return dict(ok=False, error="No Gmail app password saved. Create one for your job-search Gmail and run: security add-generic-password -a YOUR_GMAIL -s job-radar-gmail -w")
    msg = EmailMessage()
    msg["From"] = f"{sender_name} <{account}>" if sender_name else account
    msg["To"] = contact["email"]
    msg["Subject"] = subject.strip()
    msg["Message-ID"] = make_msgid(domain=account.split("@")[-1])
    msg.set_content(body.strip())
    if attachment:
        with open(attachment, "rb") as f:
            msg.add_attachment(f.read(), maintype="application", subtype="pdf", filename=attachment.rsplit("/", 1)[-1])
    via = "sent"
    try:
        with smtp("smtp.gmail.com", 465, timeout=20) as s:
            s.login(account, app_password)
            s.send_message(msg)
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, TimeoutError, ConnectionError, OSError) as e:
        if isinstance(e, smtplib.SMTPAuthenticationError):
            raise
        save_draft(msg, account, app_password, imap)
        via = "draft"
    c.execute("INSERT INTO outreach(person_id, job_id, company, role, email, subject, body, sent_at, message_id, via) VALUES(?,?,?,?,?,?,?,?,?,?)",
              (contact["person_id"], job["id"], job["company"], job["title"], contact["email"], subject.strip(), body.strip(),
               dt.datetime.now().isoformat(timespec="seconds"), msg["Message-ID"], via))
    c.commit()
    if via == "draft":
        return dict(ok=True, via=via, sent_from=account, note=f"This network blocks sending mail, so it's saved in {account} Drafts. Open Gmail and press Send.")
    return dict(ok=True, via=via, sent_from=account)


def history(c):
    return [dict(r) for r in c.execute("SELECT o.*, k.name, k.title, k.linkedin FROM outreach o LEFT JOIN contacts k USING(person_id) ORDER BY sent_at DESC")]


def due_followups(c, today=None):
    """Cold emails with no follow-up recorded, FOLLOW_UP_DAYS or more after sending."""
    today = today or dt.date.today()
    out = []
    for r in history(c):
        days = (today - dt.date.fromisoformat(r["sent_at"][:10])).days
        followed = c.execute("SELECT 1 FROM followups WHERE company=? AND role=? AND at>?", (r["company"], f"cold email: {r['email']}", r["sent_at"])).fetchone()
        if days >= FOLLOW_UP_DAYS and not followed:
            out.append(dict(kind="cold email", company=r["company"], role=f"cold email: {r['email']}", job=r["role"], name=r["name"], days=days, at=r["sent_at"]))
    return out
