"""End-to-end measurement: fresh stack per configuration, phase-1 mails, processing, GLPI notifications,
phase-2 mails built from those notifications, processing, then score the GLPI state against the labels."""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

from . import scenario
from .agent import LLM
from .intake import Intake, log, own_text, plain, to_html
from .stack import Stack, load_users

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = {
    "glpi-native": {"kind": "native"},
    "rules": {"kind": "rules"},
    "haiku": {"kind": "llm", "model": "claude-haiku-5-5"},
    "sonnet": {"kind": "llm", "model": "claude-sonnet-5-6"},
}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def restart(stack: Stack) -> None:
    subprocess.run([str(ROOT / "scripts" / "stack-down.sh")], check=True, timeout=120)
    subprocess.run([str(ROOT / "scripts" / "stack-up.sh")], check=True, timeout=600, stdout=subprocess.DEVNULL)


def glpi_state(stack: Stack) -> dict:
    g = stack.admin()
    st = {"tickets": [{"id": t["id"], "name": t["name"], "content": norm(plain(t["content"]))}
                      for t in g.list("Ticket", range="0-9999")],
          "followups": [{"id": f["id"], "ticket": f["items_id"], "content": norm(plain(f["content"]))}
                        for f in g.list("ITILFollowup", range="0-9999") if f["itemtype"] == "Ticket"],
          "links": [(l["tickets_id_1"], l["tickets_id_2"], l["link"]) for l in g.list("Ticket_Ticket", range="0-9999")],
          "queued": len(g.list("QueuedNotification", range="0-9999"))}
    g.kill()
    return st


def locate(mails: list[dict], st: dict) -> dict[str, list[tuple[str, int]]]:
    """For every mail, the GLPI items that carry its text: ("ticket", id) or ("followup", ticket id).
    An item belongs to the mail whose text starts earliest in it (a reply quotes earlier mails after its own text)."""
    keys = {m["id"]: norm(plain(own_text(m["body"]))) for m in mails}
    found = {m["id"]: [] for m in mails}
    for kind, items in (("ticket", st["tickets"]), ("followup", st["followups"])):
        for it in items:
            best = None
            for mid, k in keys.items():
                i = it["content"].find(k)
                if i >= 0 and (best is None or i < best[0]):
                    best = (i, mid)
            if best:
                found[best[1]].append((kind, it["ticket"] if kind == "followup" else it["id"]))
    return found


def desk_ticket(stack: Stack, m: dict) -> int:
    g = stack.admin()
    uid = next(e["users_id"] for e in g.list("UserEmail", range="0-9999") if e["email"] == m["from"])
    tid = g.add("Ticket", {"name": m["subject"], "content": to_html(own_text(m["body"])), "_users_id_requester": uid,
                           "requesttypes_id": 2, "entities_id": 0})
    g.kill()
    return tid


def drain_native(stack: Stack, mb_check) -> None:
    for _ in range(40):
        stack.cron("mailgate")
        if mb_check() == 0:
            return
    raise RuntimeError("GLPI mail collector did not empty the inbox")


def run(name: str, mode: str = "replay", out: Path = ROOT / "results", fresh: bool = True,
        recordings: Path = ROOT / "recordings") -> dict:
    cfg = CONFIGS[name]
    stack = Stack()
    if fresh:
        restart(stack)
    mails = scenario.load(ROOT / "data" / "scenario.jsonl")
    by_id = {m["id"]: m for m in mails}
    stack.setup(load_users(ROOT / "data" / "users.json"), collector=cfg["kind"] == "native")
    uuid = stack.uuid()
    decisions = []
    intake = None
    if cfg["kind"] != "native":
        llm = LLM(name, cfg["model"], recordings, mode=mode) if cfg["kind"] == "llm" else None
        intake = Intake(stack.agent(), stack.mailbox(), uuid, mode="llm" if llm else "rules", llm=llm,
                        case_of={scenario.message_id(m): m["id"] for m in mails})
    desk = stack.mailbox()
    t0 = time.monotonic()
    tickets_of = {}
    desk_tickets = []
    for phase in (1, 2):
        time.sleep(0.5)
        scenario.send_phase(stack, mails, phase, tickets_of, by_id)
        time.sleep(1.0)
        if intake:
            decisions += intake.run()
        else:
            drain_native(stack, lambda: desk.count("INBOX"))
        stack.send_notifications()
        if phase == 1:
            loc = locate([m for m in mails if m["phase"] == 1], glpi_state(stack))
            for m in mails:
                if m["phase"] == 1:
                    tk = [i for k, i in loc[m["id"]] if k == "ticket"]
                    if len(tk) > 1:
                        raise RuntimeError(f"phase-1 mail {m['id']} became {loc[m['id']]}")
                    if not tk:
                        # the agent did not open a ticket (review, or filed it elsewhere): the desk opens it by
                        # hand, so the later mails about this request have a ticket and a notification to refer to
                        tk = [desk_ticket(stack, m)]
                        desk_tickets.append(tk[0])
                    tickets_of[m["id"]] = tk[0]
            if desk_tickets:
                stack.send_notifications()
    seconds = time.monotonic() - t0
    st = glpi_state(stack)
    st["tickets"] = [t for t in st["tickets"] if t["id"] not in desk_tickets]
    folders = {f: desk.count(f) for f in ("INBOX", "Accepted", "Refused", "Processed", "Ignored", "Review")}
    loc = locate(mails, st)
    review = {d.mail for d in decisions if d.action == "review"}
    rows = [score(m, loc[m["id"]], st["links"], tickets_of, m["id"] in review) for m in mails]
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    if decisions:
        (out / f"{name}.decisions.jsonl").write_text(log(decisions))
    meta = {"config": name, "folders": folders, "tickets": len(st["tickets"]), "followups": len(st["followups"]),
            "links": len(st["links"]), "desk_tickets": desk_tickets, "cost_usd": round(sum(d.cost_usd for d in decisions), 4),
            "model_calls": sum(1 for d in decisions if d.model is not None or d.error),
            "latencies_ms": sorted(d.latency_ms for d in decisions if d.model is not None)}
    (out / f"{name}.meta.json").write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n")
    desk.close()
    return {"rows": rows, "meta": meta, "seconds": seconds}


def score(m: dict, items: list, links: list, tickets_of: dict, held: bool) -> dict:
    exp = m["expect"]
    tk = [i for k, i in items if k == "ticket"]
    fu = [i for k, i in items if k == "followup"]
    target = tickets_of.get(exp.get("of", ""))
    if not items:
        got = "review" if held else "none"
    elif len(items) > 1:
        got = "several"
    elif fu:
        got = "followup" if target is None else ("followup_right" if fu[0] == target else "followup_other")
    else:
        linked = any(a == tk[0] and b == target for a, b, _ in links) or any(b == tk[0] and a == target for a, b, _ in links)
        got = "new_linked" if (target and linked) else "new"
    a = exp["action"]
    ok = ((a == "new" and got == "new") or (a == "followup" and got == "followup_right")
          or (a == "duplicate" and got == "new_linked") or (a == "ignore" and got == "none"))
    return {"mail": m["id"], "kind": m["kind"], "phase": m["phase"], "expect": a, "got": got, "ok": ok,
            "items": items}
