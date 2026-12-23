"""SMTP and IMAP access to the mail server (GreenMail in the tests), standard library only."""
from __future__ import annotations

import email
import email.policy
import imaplib
import re
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

DESK = "servicedesk@nordkurs-logistik.example"


@dataclass
class Mail:
    uid: bytes
    message_id: str
    sender: str
    sender_name: str
    subject: str
    body: str
    headers: dict = field(default_factory=dict)
    content_type: str = ""

    def header(self, name: str) -> str:
        return self.headers.get(name.lower(), "")


def parse(raw: bytes, uid: bytes = b"") -> Mail:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, addr = parseaddr(str(msg.get("From", "")))
    part = msg.get_body(("plain", "html"))
    body = part.get_content() if part is not None else ""
    if part is not None and part.get_content_type() == "text/html":
        body = re.sub(r"<[^>]+>", " ", body)
    headers = {k.lower(): str(v) for k, v in msg.items()}
    subject = " ".join(str(msg.get("Subject", "")).split())  # header folding must not change the text
    return Mail(uid, str(msg.get("Message-ID", "")).strip(), addr.lower(), name, subject,
                body, headers, msg.get_content_type())


class Mailbox:
    """One IMAP mailbox (GreenMail accepts any password when authentication is disabled)."""

    def __init__(self, host: str, port: int, user: str, password: str = "x", timeout: float = 30):
        self.args = (host, port, user, password, timeout)
        self.connect()

    def connect(self) -> None:
        host, port, user, password, timeout = self.args
        self.imap = imaplib.IMAP4(host, port, timeout=timeout)
        self.imap.login(user, password)

    def fresh(self) -> None:
        """Reconnect if the server dropped an idle connection."""
        try:
            self.imap.noop()
        except (imaplib.IMAP4.abort, OSError):
            self.connect()
            if getattr(self, "selected", None):
                self.imap.select(self.selected)

    def ensure(self, *folders: str) -> None:
        for f in folders:
            self.imap.create(f)

    def fetch(self, folder: str = "INBOX") -> list[Mail]:
        self.fresh()
        self.imap.select(folder)
        self.selected = folder
        typ, data = self.imap.uid("SEARCH", None, "ALL")
        out = []
        for uid in data[0].split():
            typ, d = self.imap.uid("FETCH", uid, "(RFC822)")
            out.append(parse(d[0][1], uid))
        return out

    def count(self, folder: str) -> int:
        self.fresh()
        typ, data = self.imap.select(folder, readonly=True)
        return int(data[0])

    def move(self, uid: bytes, folder: str) -> None:
        self.fresh()
        self.imap.uid("COPY", uid, folder)
        self.imap.uid("STORE", uid, "+FLAGS", r"(\Deleted)")
        self.imap.expunge()

    def close(self) -> None:
        try:
            self.imap.logout()
        except Exception:
            pass


def build(sender: str, sender_name: str, subject: str, body: str, *, message_id: str | None = None,
          in_reply_to: str = "", references: str = "", headers: dict | None = None, to: str = DESK,
          date: str | None = None) -> EmailMessage:
    m = EmailMessage()
    m["From"] = f"{sender_name} <{sender}>" if sender_name else sender
    m["To"] = to
    m["Subject"] = subject
    m["Date"] = date or formatdate(localtime=False)
    m["Message-ID"] = message_id or make_msgid(domain="mail.nordkurs-logistik.example")
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
    if references:
        m["References"] = references
    for k, v in (headers or {}).items():
        m[k] = v
    m.set_content(body)
    return m


def send(host: str, port: int, msg: EmailMessage) -> None:
    with smtplib.SMTP(host, port, timeout=30) as s:
        s.send_message(msg)
