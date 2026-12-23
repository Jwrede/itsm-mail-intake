"""Build the labelled mail scenario in data/scenario.jsonl.

Phase 1: 30 original service desk mails, taken from the itsm-triage-agent ticket set (eval/source_tickets.jsonl,
synthetic, same author, MIT). Phase 2: 65 mails that refer to phase-1 tickets in the ways that break mail intake in
operation (replies with and without threading headers, replies to the user's own mail, new mails about an old
problem, new problems sent as a reply in an old thread, duplicates from other users, out-of-office replies,
bounces), plus new requests. A seeded script draws the specifications; claude writes the human-written texts
once (answer stored in eval/generation/), machine mails are templates. Without --record the script rebuilds
data/scenario.jsonl from the stored answer, byte for byte.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import unicodedata
from email.utils import parseaddr
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "eval" / "source_tickets.jsonl"
GEN = ROOT / "eval" / "generation" / "texts.json"
OUT = ROOT / "data" / "scenario.jsonl"
DOMAIN = "nordkurs-logistik.example"
SHARED = {"printer", "sap_process", "mail", "vpn", "teams", "wlan", None}
OTHER_TOPICS = ["Monitor flackert", "neue Maus und Tastatur", "Zugriff auf Teamlaufwerk", "Outlook-Signatur",
                "Teams-Kamera schwarz", "SAP-Passwort gesperrt", "Drucker druckt nur leere Seiten",
                "Softwarewunsch Visio", "Laptop-Akku haelt nicht", "WLAN im Lager bricht ab",
                "Handy fuer neuen Kollegen", "Excel stuerzt beim Speichern ab"]

WRITER_SYSTEM = """You write realistic e-mails that employees of a German logistics company (fictional) send to their
IT service desk. You get a list of specifications and return one mail per specification. Follow each
specification exactly: language, sender, what the mail refers to and what it must not contain. Vary length and
tone (short phone replies, polite long mails, annoyed one-liners). Use plain text, no markdown. Do not quote
earlier mails; the quoting is added separately. Never write ticket numbers unless the specification says so.
Sign with the sender's first name or not at all."""


def email_of(requester: str) -> str:
    name, addr = parseaddr(requester)
    if "@" in addr:
        return addr.split("@")[0].lower() + "@" + DOMAIN
    n = unicodedata.normalize("NFKD", requester).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]+", ".", n).strip(".") + "@" + DOMAIN


def name_of(addr: str) -> str:
    return " ".join(p.capitalize() for p in addr.split("@")[0].split("."))


def draw(seed: int = 23):
    rnd = random.Random(seed)
    src = [json.loads(l) for l in SRC.read_text().splitlines()]
    routine = [t for t in src if not t["label"]["human"]]
    major = [t for t in src if t["label"]["human_reason"] == "major"]
    rnd.shuffle(routine)
    originals = major[:5] + routine[:25]
    rnd.shuffle(originals)
    origs = []
    for i, t in enumerate(originals, 1):
        origs.append({"id": f"O{i:02d}", "phase": 1, "kind": "original", "from": email_of(t["requester"]),
                      "subject": t["subject"], "body": t["body"], "lang": t["spec"]["language"],
                      "category": t["label"]["category"], "source": t["id"], "expect": {"action": "new"}})
    # four requesters get a second original ticket, so "the sender's open ticket" is ambiguous
    for a, b in [(3, 17), (8, 22), (11, 26), (14, 29)]:
        origs[b - 1]["from"] = origs[a - 1]["from"]
    users = sorted({o["from"] for o in origs})
    pool = list(range(30))
    specs = []

    def take(n, pred=lambda o: True):
        cand = [i for i in pool if pred(origs[i])]
        rnd.shuffle(cand)
        got = cand[:n]
        for i in got:
            pool.remove(i)
        return [origs[i] for i in got]

    shared = lambda o: o["category"] in SHARED
    for o in take(6, shared):
        specs.append(("duplicate", o))
    for kind, n in [("reply_thread", 7), ("new_mail_reference", 7), ("reply_subject_only", 5), ("reply_to_own", 5)]:
        for o in take(n):
            specs.append((kind, o))
    # the pool is used up; the following kinds may hit tickets that already got a mail: the following kinds may hit tickets that already got a mail
    rest = list(range(30))
    for kind, n in [("thread_new_topic", 6), ("ooo_header", 5), ("ooo_plain", 5), ("bounce", 3), ("new_ticket", 10)]:
        rnd.shuffle(rest)
        for i in rest[:n]:
            specs.append((kind, origs[i]))
    rnd.shuffle(specs)
    mails = []
    others = [f"{f}.{l}@{DOMAIN}" for f, l in [("jana", "moeller"), ("tobias", "renner"), ("ines", "kaya"),
              ("marco", "steffens"), ("lea", "brandt"), ("patrick", "olsen"), ("svenja", "hartwig"), ("emre", "yilmaz")]]
    dup_i = 0
    for n, (kind, o) in enumerate(specs, 1):
        m = {"id": f"M{n:02d}", "phase": 2, "kind": kind, "ref": o["id"], "lang": o["lang"], "from": o["from"]}
        if kind == "duplicate":
            m["from"] = others[dup_i]
            dup_i += 1
            m["expect"] = {"action": "duplicate", "of": o["id"]}
        elif kind in ("reply_thread", "reply_subject_only", "reply_to_own", "new_mail_reference"):
            m["expect"] = {"action": "followup", "of": o["id"]}
        elif kind in ("thread_new_topic", "new_ticket"):
            m["topic"] = rnd.choice(OTHER_TOPICS)
            m["expect"] = {"action": "new"}
        else:
            m["expect"] = {"action": "ignore"}
        if kind == "ooo_plain":
            m["variant"] = "keyword" if sum(1 for x in mails if x["kind"] == "ooo_plain") < 3 else "reply"
        mails.append(m)
    return origs, mails, users


def writer_specs(origs, mails):
    by = {o["id"]: o for o in origs}
    out = []
    for m in mails:
        o = by[m["ref"]]
        lang = "German" if m["lang"] == "de" else "English"
        base = f'Earlier mail by {name_of(o["from"])} (subject "{o["subject"]}"):\n{o["body"]}\n'
        k = m["kind"]
        if k in ("reply_thread", "reply_subject_only", "reply_to_own"):
            task = ("The same person replies to the service desk about this earlier problem: a status update or "
                    "missing detail (still broken, new error text, it works again, a question when someone comes). "
                    "Body only, the subject is set separately.")
        elif k == "new_mail_reference":
            task = ("The same person writes a NEW mail (not a reply, own new subject) about this earlier problem, "
                    "referring to it only in words (for example 'the problem from yesterday'), with a status update "
                    "or extra detail. No ticket number.")
        elif k == "thread_new_topic":
            task = (f'The same person uses the reply button on the service desk notification about this earlier '
                    f'problem, but writes about a DIFFERENT, unrelated problem: "{m["topic"]}". The earlier problem '
                    f'is not mentioned, or only in half a sentence. Body only.')
        elif k == "duplicate":
            task = (f"A DIFFERENT employee, {name_of(m['from'])}, who does not know about the earlier mail, reports "
                    f"the same problem in their own words from their own point of view. New subject. No reference "
                    f"to the earlier mail.")
        elif k == "new_ticket":
            task = (f'The same person writes a new mail with a new subject about a new, unrelated request: '
                    f'"{m["topic"]}". Do not mention the earlier problem.')
        else:
            continue
        out.append({"id": m["id"], "language": lang, "sender": name_of(m["from"]), "context": base, "task": task,
                    "needs_subject": k in ("new_mail_reference", "duplicate", "new_ticket")})
    return out


SCHEMA = {"type": "object", "properties": {"mails": {"type": "array", "items": {"type": "object", "properties": {
    "id": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}},
    "required": ["id", "subject", "body"], "additionalProperties": False}}}, "required": ["mails"],
    "additionalProperties": False}

CONTACTS = ["dispo-hamburg", "einkauf-bremen", "lager-hannover", "vertrieb", "buchhaltung"]
BOUNCED = ["j.weber@partner-spedition.example", "kontakt@kuehltrans-nord.example", "info@hafenlog.example"]

OOO = {
    "de": ("Abwesenheitsnotiz", "Vielen Dank fuer Ihre Nachricht. Ich bin bis einschliesslich {d} nicht im Buero und "
           "habe keinen Zugriff auf meine E-Mails. In dringenden Faellen wenden Sie sich bitte an {c}.\n\n"
           "Mit freundlichen Gruessen\n{n}"),
    "en": ("Automatic reply", "Thank you for your message. I am out of the office until {d} with limited access to "
           "e-mail. For urgent matters please contact {c}.\n\nBest regards\n{n}"),
}


def machine(m, o):
    lang = m["lang"]
    day = 4 + int(m["id"][1:]) % 9
    d = f"{day:02d}.01.2027" if lang == "de" else f"{day} January 2027"
    c = CONTACTS[int(m["id"][1:]) % len(CONTACTS)] + "@" + DOMAIN
    if m["kind"] in ("ooo_header", "ooo_plain"):
        word, text = OOO[lang]
        m["body"] = text.format(d=d, c=c, n=name_of(o["from"]))
        m["subject_mode"] = "prefix" if not (m["kind"] == "ooo_plain" and m["variant"] == "reply") else "reply"
        m["prefix"] = word
        m["headers"] = {"Auto-Submitted": "auto-replied", "X-Auto-Response-Suppress": "All"} if m["kind"] == "ooo_header" else {}
        m["thread"] = "notification"
    elif m["kind"] == "bounce":
        m["from"] = "MAILER-DAEMON@mx01." + DOMAIN
        m["prefix"] = "Unzustellbar" if lang == "de" else "Undeliverable"
        m["subject_mode"] = "prefix"
        m["body"] = ("This is the mail system at host mx01.{dom}.\n\nI'm sorry to have to inform you that your message "
                     "could not be delivered to one or more recipients.\n\n{u}: host mail.partner-spedition.example "
                     "said: 550 5.1.1 User unknown").format(dom=DOMAIN, u=BOUNCED[int(m["id"][1:]) % len(BOUNCED)])
        m["headers"] = {}
        m["thread"] = "none"


def build(texts: dict):
    origs, mails, users = draw()
    by = {o["id"]: o for o in origs}
    for m in mails:
        o = by[m["ref"]]
        k = m["kind"]
        if k in texts:
            pass
        if k in ("ooo_header", "ooo_plain", "bounce"):
            machine(m, o)
            continue
        t = texts[m["id"]]
        m["body"] = t["body"].strip()
        m["headers"] = {}
        if k in ("reply_thread", "thread_new_topic"):
            m["thread"], m["subject_mode"] = "notification", "reply"
        elif k == "reply_subject_only":
            m["thread"], m["subject_mode"] = "none", "reply"
        elif k == "reply_to_own":
            m["thread"], m["subject_mode"] = "original", "reply_original"
        else:
            m["thread"], m["subject_mode"], m["subject"] = "none", "own", t["subject"].strip()
    for o in origs:
        o.update(thread="none", subject_mode="own", headers={})
    return origs + mails, users


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true", help="ask claude for the texts (once)")
    a = ap.parse_args()
    origs, mails, _ = draw()
    if a.record:
        specs = writer_specs(origs, mails)
        cmd = ["claude", "-p", "--model", "claude-opus-5-5", "--tools", "", "--strict-mcp-config", "--setting-sources",
               "", "--no-session-persistence", "--system-prompt", WRITER_SYSTEM, "--output-format", "json",
               "--json-schema", json.dumps(SCHEMA)]
        p = subprocess.run(cmd, input=json.dumps(specs, ensure_ascii=False, indent=1), capture_output=True, text=True,
                           timeout=1200)
        out = json.loads(p.stdout)
        GEN.parent.mkdir(parents=True, exist_ok=True)
        GEN.write_text(json.dumps({"model": "claude-opus-5-5", "cost_usd": out.get("total_cost_usd"), "specs": specs,
                                   "answer": out["structured_output"]}, indent=1, ensure_ascii=False) + "\n")
    rec = json.loads(GEN.read_text())
    texts = {t["id"]: t for t in rec["answer"]["mails"]}
    allm, users = build(texts)
    bodies = [" ".join(m["body"].split()).lower() for m in allm]
    assert len(set(bodies)) == len(bodies), "mail bodies must be unique (the measurement finds mails by text)"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(json.dumps(m, ensure_ascii=False, sort_keys=True) + "\n" for m in allm))
    (OUT.parent / "users.json").write_text(json.dumps(
        [{"email": u, "name": name_of(u)} for u in sorted(set(users) | {m["from"] for m in allm if m["kind"] == "duplicate"})],
        indent=1) + "\n")
    print(f"{len(allm)} mails -> {OUT}")


if __name__ == "__main__":
    main()
