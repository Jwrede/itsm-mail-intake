"""Turn data/scenario.jsonl into real mails on the SMTP server.

Phase-2 mails that answer a GLPI notification are built from the notification GLPI actually sent to the
requester in this run (its Message-ID and subject), so threading works exactly as it would for a mail client.
"""
from __future__ import annotations

import json
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .mailbox import DESK, build, send

T0 = datetime(2026, 12, 14, 7, 30, tzinfo=timezone.utc)


def load(path: str | Path) -> list[dict]:
    return [json.loads(l) for l in Path(path).read_text().splitlines()]


def message_id(m: dict) -> str:
    return f"<{m['id'].lower()}.{m.get('source', 'x').lower()}@mail.nordkurs-logistik.example>"


def display(addr: str) -> str:
    if addr.lower().startswith("mailer-daemon"):
        return "Mail Delivery System"
    return " ".join(p.capitalize() for p in addr.split("@")[0].split("."))


def quote(lang: str, frm: str, to: str, date: str, subject: str, text: str) -> str:
    if lang == "de":
        head = f"-----Urspr\u00fcngliche Nachricht-----\nVon: {frm}\nGesendet: {date}\nAn: {to}\nBetreff: {subject}"
    else:
        head = f"-----Original Message-----\nFrom: {frm}\nSent: {date}\nTo: {to}\nSubject: {subject}"
    return f"\n\n{head}\n\n{text.strip()}\n"


def notification(stack, requester: str, ticket: int):
    mb = stack.mailbox(requester)
    try:
        for n in mb.fetch("INBOX"):
            if f"#{ticket:07d}]" in n.subject and "/new@" in n.message_id:
                return n
    finally:
        mb.close()
    raise LookupError(f"no 'new ticket' notification for #{ticket} in {requester}'s mailbox")


def send_phase(stack, mails: list[dict], phase: int, tickets_of: dict[str, int], by_id: dict[str, dict]) -> int:
    n = 0
    for i, m in enumerate(x for x in mails if x["phase"] == phase):
        date = format_datetime(T0 + timedelta(days=phase - 1, minutes=7 * i))
        reply = "AW" if m["lang"] == "de" else "RE"
        irt = refs = ""
        body = m["body"]
        subject = m.get("subject", "")
        if m["thread"] == "notification" or m["subject_mode"] in ("reply", "prefix"):
            o = by_id[m["ref"]]
            notif = notification(stack, o["from"], tickets_of[o["id"]])
            if m["thread"] == "notification":
                irt = refs = notif.message_id
            subject = f"{reply}: {notif.subject}" if m["subject_mode"] == "reply" else f"{m['prefix']}: {notif.subject}"
            if m["kind"] in ("reply_thread", "reply_subject_only", "thread_new_topic"):
                body += quote(m["lang"], f"IT Service Desk <{DESK}>", o["from"], notif.header("date"), notif.subject,
                              notif.body)
        elif m["thread"] == "original":
            o = by_id[m["ref"]]
            irt = refs = message_id(o)
            subject = f"{reply}: {o['subject']}"
            body += quote(m["lang"], f"{display(o['from'])} <{o['from']}>", DESK, date, o["subject"], o["body"])
        msg = build(m["from"], display(m["from"]), subject, body, message_id=message_id(m), in_reply_to=irt,
                    references=refs, headers=m.get("headers") or {}, date=date)
        send(stack.host, stack.smtp_port, msg)
        n += 1
    return n
