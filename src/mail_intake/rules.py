"""Deterministic intake rules: machine mail (auto-replies, bounces) and thread matching.

Thread matching uses what a mail client keeps when a person presses reply: In-Reply-To and References against
the Message-IDs of GLPI notifications (format GLPI_<uuid>-Ticket-<id>/<event>...@host) and of mails the agent
already turned into tickets, then the subject tag "[GLPI #0000123]".
"""
from __future__ import annotations

import re

from .mailbox import Mail

GLPI_MSGID = re.compile(r"GLPI_(?P<uuid>[A-Za-z0-9]+)-Ticket-(?P<id>\d+)")
SUBJECT_TAG = re.compile(r"\[[^\]]*\s#(\d{7,})\]")
AUTO_SUBJECT = re.compile(
    r"^\s*(automatische antwort|abwesenheitsnotiz|abwesend|out of office|automatic reply|auto(matic)?[- ]?reply|"
    r"autoreply|unzustellbar|undeliverable|delivery status notification|mail delivery failed|"
    r"returned mail|nicht zustellbar)\b", re.I)
MACHINE_SENDER = re.compile(r"^(mailer-daemon|postmaster|no-?reply|noreply)@", re.I)


def machine_reason(m: Mail) -> str | None:
    """Why this mail was written by a machine and must not become a ticket or follow-up, or None."""
    auto = m.header("auto-submitted").strip().lower()
    if auto and auto != "no":
        return f"Auto-Submitted: {auto}"
    for h in ("x-autoreply", "x-autorespond", "x-auto-response-suppress"):
        if m.header(h):
            return f"{h} header"
    if m.header("precedence").strip().lower() in ("bulk", "junk", "auto_reply", "list"):
        return f"Precedence: {m.header('precedence')}"
    if MACHINE_SENDER.match(m.sender):
        return f"sender {m.sender}"
    if m.content_type == "multipart/report":
        return "delivery report"
    if AUTO_SUBJECT.match(m.subject):
        return "auto-reply subject"
    return None


def referenced_ids(m: Mail) -> list[str]:
    ids = []
    for h in ("in-reply-to", "references"):
        ids += re.findall(r"<[^>]+>", m.header(h))
    return ids


def thread_ticket(m: Mail, uuid: str, known: dict[str, int]) -> tuple[int | None, str]:
    """Ticket this mail continues by headers or subject tag, and how it was found."""
    for ref in referenced_ids(m):
        g = GLPI_MSGID.search(ref)
        if g and g["uuid"] == uuid:
            return int(g["id"]), "notification reference"
        if ref in known:
            return known[ref], "reference to the original mail"
    t = SUBJECT_TAG.search(m.subject)
    if t:
        return int(t.group(1)), "subject tag"
    return None, ""
