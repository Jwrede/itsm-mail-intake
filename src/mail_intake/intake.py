"""The intake agent: read the service desk mailbox over IMAP, decide per mail, write to GLPI over its REST API.

Modes: "rules" uses only rules.py; "llm" asks the model for every mail that is not machine mail, and a gate in
code decides what is written. Every mail ends in one IMAP folder: Processed (written to GLPI), Ignored (machine
mail) or Review (a person decides; nothing was written).
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field

from . import agent, rules
from .glpi import GLPI, GLPIError
from .mailbox import Mail, Mailbox

QUOTE = re.compile(r"(\n-{3,}\s*(Urspr\u00fcngliche Nachricht|Original Message)\s*-{3,}|\nVon:\s.*\nGesendet:|"
                   r"\nFrom:\s.*\nSent:|\nAm .{5,80} schrieb .{1,80}:|\nOn .{5,80} wrote:)", re.I)
FORWARD = re.compile(r"-{3,}\s*(Weitergeleitete Nachricht|Forwarded message)", re.I)
RECENT = 60
LINK_DUPLICATE = 2  # Ticket_Ticket::DUPLICATE_WITH


def strip_quote(body: str) -> str:
    body = body.replace("\r\n", "\n")
    m = QUOTE.search("\n" + body)
    if m:
        body = ("\n" + body)[:m.start()]
    lines = [l for l in body.split("\n") if not l.startswith(">")]
    return "\n".join(lines).strip()


def own_text(body: str) -> str:
    """The part of a mail its sender wrote now: without quoted earlier mails. Forwarded mails stay whole,
    because the forwarded text is the request."""
    full = body.replace("\r\n", "\n").strip()
    if FORWARD.search(full):
        return full
    s = strip_quote(body)
    return s or full


def plain(content: str) -> str:
    t = html.unescape(html.unescape(content or ""))
    t = re.sub(r"<br\s*/?>|</p>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"[ \t]+", " ", t).strip()


def to_html(text: str) -> str:
    return html.escape(text).replace("\n", "<br>")


@dataclass
class Decision:
    mail: str
    action: str  # new, followup, duplicate, ignore, review
    ticket: int | None = None
    created: int | None = None
    why: str = ""
    model: dict | None = None
    cost_usd: float = 0.0
    latency_ms: int = 0
    error: str = ""


@dataclass
class Intake:
    glpi: GLPI
    mailbox: Mailbox
    uuid: str
    mode: str = "rules"
    llm: agent.LLM | None = None
    known: dict = field(default_factory=dict)  # Message-ID of a mail -> ticket it became
    case_of: dict = field(default_factory=dict)  # Message-ID -> case id for recordings

    def __post_init__(self):
        self.users = {e["email"].lower(): e["users_id"] for e in self.glpi.list("UserEmail", range="0-9999")}

    def tickets(self) -> list[dict]:
        req = {}
        for tu in self.glpi.list("Ticket_User", range="0-9999"):
            if tu["type"] == 1:
                req.setdefault(tu["tickets_id"], set()).add(tu["users_id"])
        out = []
        for t in self.glpi.list("Ticket", range="0-9999", sort="id", order="ASC"):
            if t["status"] < 5 and not t.get("is_deleted"):
                out.append({"id": t["id"], "name": t["name"], "content": plain(t["content"]),
                            "requesters": req.get(t["id"], set())})
        return out

    def candidates(self, sender_uid: int | None, hint: int | None, tickets: list[dict]) -> list[dict]:
        email_of = {v: k for k, v in self.users.items()}
        own = [t for t in tickets if sender_uid in t["requesters"]]
        others = [t for t in tickets if sender_uid not in t["requesters"]][-RECENT:]
        pick = {t["id"]: t for t in own + others}
        if hint and hint not in pick:
            pick.update({t["id"]: t for t in tickets if t["id"] == hint})
        out = []
        for tid in sorted(pick):
            t = pick[tid]
            ex = re.sub(r"\s+", " ", t["content"])[:400]
            out.append({"id": tid, "own": sender_uid in t["requesters"], "name": t["name"], "excerpt": ex,
                        "requester": ", ".join(sorted(email_of.get(u, "?") for u in t["requesters"])) or "?"})
        return out

    # writes
    def new_ticket(self, m: Mail, uid: int, body: str) -> int:
        tid = self.glpi.add("Ticket", {"name": m.subject[:250] or "(no subject)", "content": to_html(body),
                                       "_users_id_requester": uid, "requesttypes_id": 2, "entities_id": 0})
        self.known[m.message_id] = tid
        return tid

    def followup(self, m: Mail, tid: int, body: str) -> None:
        self.glpi.add("ITILFollowup", {"itemtype": "Ticket", "items_id": tid, "is_private": 0, "requesttypes_id": 2,
                                       "content": to_html(f"{m.sender_name} <{m.sender}>:\n{body}")})
        self.known[m.message_id] = tid

    def run(self) -> list[Decision]:
        out = []
        for m in self.mailbox.fetch("INBOX"):
            d = self.decide(m)
            folder = {"ignore": "Ignored", "review": "Review"}.get(d.action, "Processed")
            self.mailbox.move(m.uid, folder)
            out.append(d)
        return out

    def decide(self, m: Mail) -> Decision:
        case = self.case_of.get(m.message_id, m.message_id.strip("<>"))
        own = rules.GLPI_MSGID.search(m.message_id)
        reason = "notification from this GLPI" if own and own["uuid"] == self.uuid else rules.machine_reason(m)
        if reason:
            return Decision(case, "ignore", why=reason)
        uid = self.users.get(m.sender)
        if uid is None:
            return Decision(case, "review", why=f"unknown sender {m.sender}")
        body = own_text(m.body)
        hint, how = rules.thread_ticket(m, self.uuid, self.known)
        tickets = self.tickets()
        open_ids = {t["id"]: t for t in tickets}
        if self.mode == "rules":
            if hint:
                t = open_ids.get(hint)
                if t and uid in t["requesters"]:
                    self.followup(m, hint, body)
                    return Decision(case, "followup", hint, why=how)
                return Decision(case, "review", hint, why=f"{how}: ticket not open or sender is not its requester")
            return Decision(case, "new", created=self.new_ticket(m, uid, body), why="no thread")
        cand = self.candidates(uid, hint, tickets)
        text = agent.prompt(m.__class__(**{**m.__dict__, "body": body}), (hint, how), cand)
        call = self.llm.ask(case, text, agent.SCHEMA)
        d = Decision(case, "review", hint, model=call.output, cost_usd=call.cost_usd, latency_ms=call.duration_ms,
                     error=call.error)
        if call.output is None:
            d.why = f"model error: {call.error}"
            return d
        o = call.output
        conf = o["confidence"] == "high"
        target = next((c for c in cand if c["id"] == o["ticket"]), None)
        if o["decision"] == "auto_reply":
            d.action, d.why = ("ignore", "model: auto_reply") if conf else ("review", "model: auto_reply, not high")
        elif o["decision"] == "followup":
            if target is None:
                d.why = f"model chose #{o['ticket']}, not a candidate"
            elif not target["own"]:
                d.why = f"model chose #{o['ticket']}, sender is not its requester"
            elif not conf:
                d.why = "followup, confidence not high"
            else:
                self.followup(m, target["id"], body)
                d.action, d.ticket, d.why = "followup", target["id"], "model: followup"
        elif o["decision"] == "duplicate":
            if target is None or target["own"] or not conf:
                d.why = "duplicate: not a candidate of another requester, or confidence not high"
            else:
                tid = self.new_ticket(m, uid, body)
                self.glpi.add("Ticket_Ticket", {"tickets_id_1": tid, "tickets_id_2": target["id"],
                                                "link": LINK_DUPLICATE})
                d.action, d.ticket, d.created, d.why = "duplicate", target["id"], tid, "model: duplicate"
        elif o["decision"] == "new":
            if hint and not conf:
                d.why = f"new although {how} #{hint}, confidence not high"
            else:
                d.action, d.created, d.why = "new", self.new_ticket(m, uid, body), "model: new"
        else:
            d.why = "model: unclear"
        return d


def log(decisions: list[Decision]) -> str:
    return "".join(json.dumps(d.__dict__, ensure_ascii=False, sort_keys=True) + "\n" for d in decisions)
