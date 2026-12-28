"""Saves emails to the Gmail Drafts folder over IMAP. Sending is not possible from here: IMAP can't send and SMTP is never used."""
import email.message, email.utils, imaplib, mimetypes, os, re, subprocess, time

ACCOUNT = os.environ.get("OUTREACH_EMAIL", "")  # the job-search Gmail address; set it in the environment (tools/service.sh)
KEYCHAIN_SERVICE = "job-radar-gmail"
VALID = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}")


def app_password():
    return subprocess.run(["security", "find-generic-password", "-a", ACCOUNT, "-s", KEYCHAIN_SERVICE, "-w"], capture_output=True, text=True, timeout=20, check=True).stdout.strip().replace(" ", "")


def connect():
    m = imaplib.IMAP4_SSL("imap.gmail.com")
    m.login(ACCOUNT, app_password())
    return m


def drafts_folder(m):
    for line in m.list()[1]:
        text = line.decode()
        if "\\Drafts" in text:
            return text.rsplit(' "/" ', 1)[1]
    raise RuntimeError("Gmail Drafts folder not found")


def build(to, subject, body, sender_name="", attachment=None):
    if not VALID.fullmatch(to or ""):
        raise ValueError("Enter one valid email address")
    msg = email.message.EmailMessage()
    msg["From"] = email.utils.formataddr((sender_name, ACCOUNT))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain="gmail.com")
    msg.set_content(body)
    if attachment:
        kind = (mimetypes.guess_type(attachment)[0] or "application/octet-stream").split("/")
        with open(attachment, "rb") as f:
            msg.add_attachment(f.read(), maintype=kind[0], subtype=kind[1], filename=os.path.basename(attachment))
    return msg


def save_draft(to, subject, body, sender_name="", attachment=None):
    msg = build(to, subject, body, sender_name, attachment)
    m = connect()
    try:
        status, _ = m.append(drafts_folder(m), "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if status != "OK":
            raise RuntimeError("Gmail refused the draft")
    finally:
        m.logout()
    return msg["Message-ID"]
