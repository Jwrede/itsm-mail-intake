"""mail-intake measure | report"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import measure, report


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mail-intake")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure", help="run configurations end to end against a fresh GLPI + GreenMail stack")
    m.add_argument("--config", action="append", choices=list(measure.CONFIGS))
    m.add_argument("--mode", choices=["replay", "record"], default="replay")
    m.add_argument("--out", default=str(measure.ROOT / "results"))
    r = sub.add_parser("report", help="summary.json and table.md from results/")
    r.add_argument("--results", default=str(measure.ROOT / "results"))
    a = ap.parse_args(argv)
    if a.cmd == "measure":
        for name in a.config or list(measure.CONFIGS):
            res = measure.run(name, mode=a.mode, out=Path(a.out))
            ok = sum(r["ok"] for r in res["rows"])
            print(json.dumps({"config": name, "correct": ok, "mails": len(res["rows"]),
                              "seconds": round(res["seconds"], 1), "cost_usd": res["meta"]["cost_usd"]}))
    else:
        print(report.write(Path(a.results)))


if __name__ == "__main__":
    main()
