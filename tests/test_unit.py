import json
from pathlib import Path

from mail_intake import rules
from mail_intake.intake import own_text, strip_quote
from mail_intake.mailbox import build, parse
from mail_intake.measure import locate, norm, score
from mail_intake.report import metrics

ROOT = Path(__file__).resolve().parents[1]
UUID = "SMAeRG3BY2Hux5aZ2b7XeuGpOCFYR5NfozzInl2R"


def mail(subject="Hallo", body="Text", **headers):
    m = build("anna.becker@nordkurs-logistik.example", "Anna Becker", subject, body, headers=headers.pop("extra", {}),
              **headers)
    return parse(m.as_bytes())


def test_machine_mail_by_header_sender_and_subject():
    assert rules.machine_reason(mail(extra={"Auto-Submitted": "auto-replied"})) == "Auto-Submitted: auto-replied"
    assert rules.machine_reason(mail(extra={"Auto-Submitted": "no"})) is None
    assert rules.machine_reason(mail(extra={"X-Auto-Response-Suppress": "All"}))
    assert rules.machine_reason(mail(subject="Abwesenheitsnotiz: [GLPI #0000003] New ticket VPN"))
    assert rules.machine_reason(mail(subject="Automatische Antwort: VPN"))
    assert rules.machine_reason(mail(subject="AW: [GLPI #0000003] New ticket VPN")) is None
    b = parse(build("MAILER-DAEMON@mx01.example", "", "Undeliverable: x", "y").as_bytes())
    assert rules.machine_reason(b) == "sender mailer-daemon@mx01.example"


def test_thread_by_notification_reference_original_mail_and_subject_tag():
    ref = f"<GLPI_{UUID}-Ticket-14/new@8b9aafcff5fe>"
    assert rules.thread_ticket(mail(in_reply_to=ref, references=ref), UUID, {}) == (14, "notification reference")
    other = "<GLPI_otherinstance123-Ticket-14/new@host>"
    assert rules.thread_ticket(mail(in_reply_to=other), UUID, {}) == (None, "")
    known = {"<o01.t005@mail.example>": 3}
    assert rules.thread_ticket(mail(in_reply_to="<o01.t005@mail.example>"), UUID, known) == (3, "reference to the original mail")
    assert rules.thread_ticket(mail(subject="AW: [GLPI #0000007] New ticket Drucker"), UUID, {}) == (7, "subject tag")
    assert rules.thread_ticket(mail(subject="AW: [Ticket#7] Drucker"), UUID, {}) == (None, "")


def test_quote_stripping_keeps_forwards():
    reply = "geht wieder, danke\n\n-----Urspr\u00fcngliche Nachricht-----\nVon: IT Service Desk\nGesendet: heute\n\nalt"
    assert strip_quote(reply) == "geht wieder, danke"
    assert own_text(reply) == "geht wieder, danke"
    fwd = "---------- Weitergeleitete Nachricht ----------\nVon: Thomas\nGesendet: Do\nBetreff: x\nInhalt der Weiterleitung"
    assert own_text(fwd) == fwd
    assert strip_quote("ok\n> zitat\n> zitat") == "ok"


def test_scenario_labels_and_unique_texts():
    mails = [json.loads(l) for l in (ROOT / "data" / "scenario.jsonl").read_text().splitlines()]
    assert len(mails) == 89 and sum(m["phase"] == 1 for m in mails) == 30
    keys = [norm(own_text(m["body"])) for m in mails]
    for i, a in enumerate(keys):
        for j, b in enumerate(keys):
            assert i == j or a not in b, (mails[i]["id"], mails[j]["id"])
    ids = {m["id"] for m in mails}
    assert all(m["expect"].get("of", m["ref"] if "ref" in m else "O01") in ids for m in mails)


def test_locate_assigns_quoted_reply_to_the_reply():
    mails = [{"id": "O1", "body": "Drucker im Lager druckt keine Etiketten mehr seit heute morgen"},
             {"id": "M1", "body": "Nachtrag: auch der zweite Drucker ist betroffen, bitte schnell"}]
    st = {"tickets": [{"id": 1, "content": norm(mails[0]["body"])}],
          "followups": [{"id": 1, "ticket": 1, "content": norm(mails[1]["body"] + " > " + mails[0]["body"])}]}
    assert locate(mails, st) == {"O1": [("ticket", 1)], "M1": [("followup", 1)]}


def test_score_and_metrics():
    t = {"O1": 1}
    rows = [
        score({"id": "M1", "kind": "reply_to_own", "phase": 2, "expect": {"action": "followup", "of": "O1"}},
              [("ticket", 9)], [], t, False),
        score({"id": "M2", "kind": "ooo_plain", "phase": 2, "expect": {"action": "ignore"}},
              [("followup", 1)], [], t, False),
        score({"id": "M3", "kind": "duplicate", "phase": 2, "expect": {"action": "duplicate", "of": "O1"}},
              [("ticket", 10)], [(10, 1, 2)], t, False),
        score({"id": "M4", "kind": "new_mail_reference", "phase": 2, "expect": {"action": "followup", "of": "O1"}},
              [], [], t, True),
    ]
    assert [r["got"] for r in rows] == ["new", "followup", "new_linked", "review"]
    assert [r["ok"] for r in rows] == [False, False, True, False]
    m = metrics(rows, {})
    assert (m["followups_split"], m["wrong_attach"], m["machine_written"], m["duplicates_linked"], m["review"]) == (1, 1, 1, 1, 1)
