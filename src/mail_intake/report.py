"""Aggregate results/<config>.jsonl into summary.json and table.md."""
from __future__ import annotations

import json
from pathlib import Path

ORDER = ["glpi-native", "rules", "haiku", "sonnet"]
MACHINE = ("ooo_header", "ooo_plain", "bounce")


def pct(xs: list[int], q: float) -> float:
    if not xs:
        return 0.0
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] / 1000


def metrics(rows: list[dict], meta: dict) -> dict:
    by = lambda pred: [r for r in rows if pred(r)]
    fu = by(lambda r: r["expect"] == "followup")
    wrong_attach = by(lambda r: r["got"] in ("followup", "followup_other")
                      or (r["expect"] == "duplicate" and r["got"].startswith("followup")))
    lat = meta.get("latencies_ms", [])
    return {
        "mails": len(rows),
        "correct": sum(r["ok"] for r in rows),
        "originals_one_ticket": sum(r["ok"] for r in by(lambda r: r["kind"] == "original")),
        "originals": len(by(lambda r: r["kind"] == "original")),
        "followups_expected": len(fu),
        "followups_right": sum(r["got"] == "followup_right" for r in fu),
        "followups_split": sum(r["got"].startswith("new") for r in fu),
        "followups_review": sum(r["got"] == "review" for r in fu),
        "wrong_attach": len(wrong_attach),
        "machine": len(by(lambda r: r["kind"] in MACHINE)),
        "machine_written": sum(r["got"] != "none" and r["got"] != "review" for r in by(lambda r: r["kind"] in MACHINE)),
        "new_topic": len(by(lambda r: r["kind"] == "thread_new_topic")),
        "new_topic_new": sum(r["ok"] for r in by(lambda r: r["kind"] == "thread_new_topic")),
        "duplicates": len(by(lambda r: r["expect"] == "duplicate")),
        "duplicates_linked": sum(r["ok"] for r in by(lambda r: r["expect"] == "duplicate")),
        "new_expected": len(by(lambda r: r["kind"] == "new_ticket")),
        "new_right": sum(r["ok"] for r in by(lambda r: r["kind"] == "new_ticket")),
        "review": sum(r["got"] == "review" for r in rows),
        "lost": sum(r["got"] == "none" and r["expect"] != "ignore" for r in rows),
        "several": sum(r["got"] == "several" for r in rows),
        "model_calls": meta.get("model_calls", 0),
        "cost_usd": meta.get("cost_usd", 0.0),
        "latency_p50_s": pct(lat, 0.5),
        "latency_p95_s": pct(lat, 0.95),
    }


ROWS = [
    ("Mails handled as labelled", lambda m: f"{m['correct']}/{m['mails']}"),
    ("Original requests: one ticket each", lambda m: f"{m['originals_one_ticket']}/{m['originals']}"),
    ("Follow-ups on the right ticket", lambda m: f"{m['followups_right']}/{m['followups_expected']}"),
    ("of the follow-ups: opened as a new ticket", lambda m: str(m["followups_split"])),
    ("of the follow-ups: sent to review", lambda m: str(m["followups_review"])),
    ("Mails written into a ticket they do not belong to", lambda m: str(m["wrong_attach"])),
    ("Out-of-office replies and bounces written to GLPI", lambda m: f"{m['machine_written']}/{m['machine']}"),
    ("New problem sent as reply in an old thread: new ticket", lambda m: f"{m['new_topic_new']}/{m['new_topic']}"),
    ("Same problem from another person: linked as duplicate", lambda m: f"{m['duplicates_linked']}/{m['duplicates']}"),
    ("New request from a person with an open ticket: new ticket", lambda m: f"{m['new_right']}/{m['new_expected']}"),
    ("Sent to review (nothing written)", lambda m: str(m["review"])),
    ("Real mails lost (refused, nothing written)", lambda m: str(m["lost"])),
    ("Model calls / cost (USD)", lambda m: f"{m['model_calls']} / {m['cost_usd']:.2f}"),
    ("Model latency p50 / p95 (s)", lambda m: f"{m['latency_p50_s']:.1f} / {m['latency_p95_s']:.1f}"),
]


def write(results: Path) -> str:
    summary = {}
    for name in ORDER:
        f = results / f"{name}.jsonl"
        if not f.exists():
            continue
        rows = [json.loads(l) for l in f.read_text().splitlines()]
        meta = json.loads((results / f"{name}.meta.json").read_text())
        summary[name] = metrics(rows, meta)
    (results / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    names = list(summary)
    lines = ["| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for label, fn in ROWS:
        lines.append(f"| {label} | " + " | ".join(fn(summary[n]) for n in names) + " |")
    table = "\n".join(lines) + "\n"
    (results / "table.md").write_text(table)
    return table
