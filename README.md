# itsm-mail-intake

An LLM agent for the shared mailbox of an IT service desk that runs on **GLPI** (open source ITSM, ITIL). It reads
the mailbox over IMAP and decides for every mail whether it continues an open ticket (follow-up), reports the same
problem as someone else's open ticket (new ticket, linked as duplicate), is a new request, or is machine mail
(out-of-office reply, bounce) that must not reach GLPI. A gate in code decides what the agent may write; the rest
goes to a review folder for a person. The agent writes through the GLPI REST API with its own technician account.

This is a work sample with a measurement: 89 labelled synthetic mails, run end to end against a real GLPI 11.0.14
and a real mail server (GreenMail) in Docker, compared with GLPI's own mail collector on the same mails. It is not
a customer project.

## Why

Ticket pilots usually start from tickets that already exist. In operation the input is a mailbox: people reply to
old notifications about new problems, answer from their phone without the ticket number, send a new mail about
yesterday's problem, report an outage that a colleague reported ten minutes earlier, and every out-of-office reply
to a ticket notification is a mail too. These are the mails that create wrong tickets and mail loops.

- GLPI's mail collector threads only by headers and subject tag. GLPI maintainer cedric-anne in
  [glpi-project/glpi#16757](https://github.com/glpi-project/glpi/issues/16757) (03/2024, closed as support
  question): "GLPI will only create a followup if the email contains the initial ticket ID in its `References`
  header, otherwise, it will create a new ticket." The reporter's case was a customer replying to their own first
  mail. The [GLPI forum](https://forum.glpi-project.org/viewtopic.php?id=289870) has repeated threads on replies
  that open new tickets; the community plugin [tomolimo/mailanalyzer](https://github.com/tomolimo/mailanalyzer)
  (37 stars, GLPI 11 support added in 2026) exists to merge CC mails into one ticket.
- Auto-replies that open tickets or follow-ups and then trigger the next notification are a known operational
  problem across ticket systems: Atlassian community,
  ["Stop ticket creation by automated replies"](https://community.atlassian.com/t5/Jira-Service-Management/Stop-ticket-creation-by-automated-replies/qaq-p/1029003)
  (Jira Service Management); Oracle Fusion Service documentation,
  ["How can I detect and prevent email loops?"](https://docs.oracle.com/en/cloud/saas/fusion-service/farhd/how-can-i-detect-and-prevent-email-loops.html);
  [Autotask KB "How can I prevent email loops?"](https://autotask.net/help/Content/KB_Autotask/IEP/KB360036452971.html).
- Projects ask for exactly this work. freelancermap, WorkGenius GmbH,
  ["n8n Workflow Automation & AI Integration Expert"](https://www.freelancermap.de/projekt/n8n-workflow-automation-und-ai-integration-expert)
  (20.07. to 30.09.2026): "KI-gestützte E-Mail-, Dokumenten- oder Ticketverarbeitung", "Klassifikation,
  Zusammenfassung, Routing", "Monitoring, Logging", "Eskalationslogiken". freelancermap, AMPLEE GmbH & Co. KG,
  "AI Automation (m/w/d) - Fokus technischer Support" (8 to 9 months): "Anbindung von Conversational-AI-Lösungen
  an bestehende Support-, Ticket- und Systemlandschaften", "Vorqualifizierungs- und Routingprozesse".
- SolarWinds, 2026 State of ITSM Report (844 IT professionals): 47 % spend time reviewing and validating
  AI-generated output; the report recommends defining when AI output may be used automatically and when it needs
  approval.

## What it does

```
service desk mailbox (IMAP)
   |
   v
machine mail?  Auto-Submitted / X-Autoreply / X-Auto-Response-Suppress / Precedence,
               MAILER-DAEMON, delivery report, "Abwesenheitsnotiz:", "Automatic reply:", "Undeliverable:"
   |-- yes --> folder Ignored, nothing written
   v
thread hint    In-Reply-To / References = Message-ID of a notification from this GLPI (GLPI_<uuid>-Ticket-<id>)
               or of a mail the agent already filed; else subject tag "[GLPI #0000123]"
   v
model          claude -p, no tools, JSON schema: followup | duplicate | new | auto_reply | unclear,
               ticket number, confidence, reason. Input: the mail without quoted history, the thread hint,
               the open tickets (the sender's own and the most recent 60 of others)
   v
gate (code)    followup  -> only on an open candidate ticket whose requester is the sender, confidence high
               duplicate -> only on a candidate of another requester, confidence high: new ticket + link
               new       -> new ticket; if a thread hint exists, only with confidence high
               auto_reply -> Ignored only with confidence high
               anything else -> folder Review, nothing written
   v
GLPI REST API  Ticket (requester = sender), ITILFollowup, Ticket_Ticket (duplicate link)
```

The rule that a follow-up may only go to a ticket of the sender is deliberate: GLPI notifies the ticket's
requester about every follow-up, so a mail filed on the wrong person's ticket is also sent to that person.

| Path | Purpose |
|---|---|
| `src/mail_intake/intake.py` | Intake loop, quote stripping, candidate tickets, gate, GLPI writes |
| `src/mail_intake/rules.py` | Machine-mail detection and thread matching without a model (also the "rules" configuration) |
| `src/mail_intake/agent.py` | Prompt, JSON schema, `claude -p` call with recording and replay |
| `src/mail_intake/mailbox.py` | IMAP and SMTP, standard library only |
| `src/mail_intake/glpi.py` | Client for the GLPI REST API (`apirest.php`) |
| `src/mail_intake/stack.py` | GLPI setup: SMTP notifications, requesters, agent account, GLPI mail collector for the baseline |
| `src/mail_intake/scenario.py` | Builds the phase-2 mails from the notifications GLPI really sent in the run |
| `src/mail_intake/measure.py`, `report.py` | End-to-end measurement, scoring from the GLPI state |
| `eval/generate_mails.py` | Builds the labelled mail set (see Measurement) |
| `scripts/stack-up.sh` | GLPI (official image), MariaDB and GreenMail in Docker |

## Measurement

**Mails.** 89 mails to the service desk of a fictional logistics company, 70 German and 19 English. Phase 1: 30
original requests (taken from the ticket set of [itsm-triage-agent](https://github.com/Jwrede/itsm-triage-agent);
four people send two of them). Phase 2: 59 mails drawn by a seeded script, each with its label:

| Kind | n | Expected | How the mail is built |
|---|---|---|---|
| reply_thread | 7 | follow-up | reply to GLPI's "New ticket" notification, In-Reply-To and References set, quoted notification |
| reply_subject_only | 5 | follow-up | subject "AW: [GLPI #...] ..." kept, threading headers lost |
| reply_to_own | 5 | follow-up | reply to the person's own first mail (the case in GLPI #16757) |
| new_mail_reference | 7 | follow-up | new mail, new subject, refers to "the problem from yesterday" in words |
| thread_new_topic | 6 | new ticket | reply to an old notification, but about an unrelated new problem |
| duplicate | 6 | new ticket linked as duplicate | another person reports the same problem (outage, printer, SAP) |
| new_ticket | 10 | new ticket | new request from a person who has an open ticket |
| ooo_header | 5 | nothing | out-of-office reply with Auto-Submitted |
| ooo_plain | 5 | nothing | out-of-office reply without auto headers; 3 with "Abwesenheitsnotiz:" subject, 2 with "AW:" |
| bounce | 3 | nothing | delivery failure from MAILER-DAEMON |

The texts of the human mails were written once by `claude-opus-5-5` from these specifications (answer stored in
`eval/generation/texts.json`, cost 0.51 USD); out-of-office replies and bounces are templates. CI rebuilds
`data/scenario.jsonl` from the stored answer byte for byte.

**Run.** For each configuration: fresh GLPI, MariaDB and GreenMail; requesters as GLPI users; GLPI sends
notifications over SMTP to the requesters' mailboxes. Phase-1 mails go to the service desk mailbox and are
processed; GLPI sends its "New ticket" notifications; the phase-2 mails are then built from the notifications in
the requesters' mailboxes (real Message-IDs and subjects of this run) and processed in a fixed order. The score is
read from the GLPI state afterwards (tickets, follow-ups, ticket links) by finding each mail's text in it.

- **glpi-native**: GLPI's own mail collector (IMAP) with the shipped mail-receiver rules (refuse own
  notifications, refuse `Auto-Submitted`; the `X-Auto-Response-Suppress` rule is shipped inactive).
- **rules**: the agent's deterministic part alone (machine mail, thread hint, sender must be the requester).
- **haiku**, **sonnet**: rules plus the model step and gate, `claude-haiku-5-5` and `claude-sonnet-5-6` through
  `claude -p` (default effort, no tools, JSON schema output), recorded on 23.12.2026.

CI replays the recorded model answers against a fresh stack and compares all results byte for byte.

<!-- results:start -->
| | glpi-native | rules | haiku | sonnet |
|---|---|---|---|---|
| Mails handled as labelled | 60/89 | 68/89 | 80/89 | 87/89 |
| Original requests: one ticket each | 30/30 | 30/30 | 27/30 | 30/30 |
| Follow-ups on the right ticket | 12/24 | 17/24 | 24/24 | 24/24 |
| of the follow-ups: opened as a new ticket | 12 | 7 | 0 | 0 |
| of the follow-ups: sent to review | 0 | 0 | 0 | 0 |
| Mails written into a ticket they do not belong to | 11 | 8 | 0 | 0 |
| Out-of-office replies and bounces written to GLPI | 5/13 | 2/13 | 0/13 | 0/13 |
| New problem sent as reply in an old thread: new ticket | 0/6 | 0/6 | 3/6 | 6/6 |
| Same problem from another person: linked as duplicate | 0/6 | 0/6 | 5/6 | 4/6 |
| New request from a person with an open ticket: new ticket | 10/10 | 10/10 | 8/10 | 10/10 |
| Sent to review (nothing written) | 0 | 0 | 9 | 2 |
| Real mails lost (refused, nothing written) | 0 | 0 | 0 | 0 |
| Model calls / cost (USD) | 0 / 0.00 | 0 / 0.00 | 78 / 0.12 | 78 / 2.25 |
| Model latency p50 / p95 (s) | 0.0 / 0.0 | 0.0 / 0.0 | 2.3 / 11.7 | 1.7 / 16.6 |
<!-- results:end -->

What the table shows:

- **GLPI's collector** is exact where the headers are intact (12 of 12 replies with threading headers or subject
  tag, all 5 out-of-office replies with `Auto-Submitted` and the 3 bounces refused). It
  opens a new ticket for every follow-up without them: all 5 replies to the person's own first mail and all 7
  new mails about yesterday's problem. It writes 11 mails into tickets they do not belong to: the 6 new problems
  sent as a reply in an old thread, and the 5 out-of-office replies without auto headers. Each of those
  follow-ups triggers GLPI's "New followup" notification to the requester, which is how auto-reply loops start.
- **rules** adds two things GLPI does not do: the reference to the person's own first mail (5 of 5) and
  out-of-office detection by subject (3 of the 5 replies without auto headers). It cannot see a new
  problem in an old thread (0 of 6), a follow-up without any reference (0 of 7), a duplicate, or an out-of-office
  reply whose subject is just "AW: ..." (2 written).
- **haiku** and **sonnet** put all 24 follow-ups on the right ticket, write no machine mail and nothing into a
  wrong ticket. They differ on the new problems in old threads (Haiku 3 of 6, Sonnet 6 of 6) and on how much goes
  to review (9 mails against 2). Three of Haiku's review cases are original requests; the measurement then lets
  the desk open those tickets by hand (`desk_tickets` in `results/haiku.meta.json`) so the later mails have a
  ticket to refer to, and scores the original as "review".
- Every mail the gate did not let through went to review; no real mail was lost or written wrong by the two
  model configurations. Sonnet costs about 20 times as much per mail (prompt with all open tickets).

**What the first recording showed.** The first recording gave the model the sender's tickets plus the 12 most
recent open tickets of others. Both models then linked only 1 of 6 duplicates: by the time the second report
came in, the first ticket was no longer among the 12 most recent, and the models correctly said "new". With
the 60 most recent (here: all open tickets) Haiku links 5 and Sonnet 4; Sonnet holds the other two at medium
confidence because the earlier ticket does not name the site. The raw data of the first recording is in
`results/first-run-window12/`. In operation the candidate retrieval decides the duplicate rate more than the model
does.

## Limits

- Synthetic mails written by a model from specifications, one company, one run per model. The numbers show
  which kinds of mail each approach gets wrong; they are not an error rate for any real mailbox.
- Data artifacts that affect the scores: four original requests were given to another sender so that some people
  have two open tickets; their signature names a different person than the From address, and Haiku sent two of
  them to review for that reason. The 16 new requests in phase 2 come from 12 topics, so "laptop battery" and
  "Teams camera black" each occur four times from different people. They are labelled as new (single-device
  problems); Haiku called three of them duplicates at medium confidence, which the gate sent to review.
- The candidate list is every open ticket of the sender plus the 60 most recent open tickets of others. In the
  scenario that is all open tickets; a desk with thousands of open tickets needs retrieval (search by site,
  system, time) before the model, which is not built here.
- Follow-ups are written by the agent's account with the sender's name and address in the text, not as the
  sender. GLPI's own collector writes them as the sender.
- Only plain-text mails without attachments. HTML-only mails are reduced to text; attachments are not copied.
- Duplicate detection only links; it does not merge tickets or inform the second reporter.
- The review folder is a folder. Routing it to a person (a GLPI ticket for the desk, a queue) is not built.

## Installation

Python 3.10 or newer, Docker. No Python dependencies at runtime.

```
pip install -e .          # or: pip install --no-deps -e .
pip install pytest && pytest
scripts/stack-up.sh       # GLPI on 127.0.0.1:18081, SMTP 13025, IMAP 13143
mail-intake measure --mode replay      # all four configurations, fresh stack each, about 12 minutes
mail-intake report && python scripts/readme_table.py
scripts/stack-down.sh
```

Re-recording needs Claude Code (`claude -p`) and costs about 2.40 USD:
`mail-intake measure --config haiku --config sonnet --mode record`.

## Example

Mail M15 in the scenario: Annegret Wiesenthal replies to GLPI's notification about her SAP ticket, subject
`AW: [GLPI #0000029] New ticket ...`, In-Reply-To set to the notification's Message-ID, and writes "ich habe
noch andere Frage, nicht wegen SAP. In Outlook meine Signatur ist weg ...".

```
$ grep '"M15"' results/glpi-native.jsonl
{"expect": "new", "got": "followup", "items": [["followup", 29]], "kind": "thread_new_topic", "mail": "M15", ...}
$ grep '"M15"' results/sonnet.decisions.jsonl
{"action": "new", "created": 34, "mail": "M15", "ticket": 29, "why": "model: new",
 "model": {"confidence": "high", "decision": "new", "ticket": 0, "reason": "Although sent as a reply to #29,
 the mail explicitly raises a different, non-SAP issue (missing Outlook signature) that no candidate ticket
 covers."}, ...}
```

GLPI's collector adds the mail to the SAP ticket #29. The agent sees the thread hint (#29), the model says new
with high confidence, the gate lets it through, and the agent opens ticket #34 with Annegret as requester.
Each run also leaves the mailbox sorted: `results/sonnet.meta.json` lists how many mails ended in Processed,
Ignored and Review.

## License

MIT
