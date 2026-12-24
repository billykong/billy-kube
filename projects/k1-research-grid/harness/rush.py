#!/usr/bin/env python3
"""The rush jobs of Q1's pre-open rush sweep, all teams together.

compare.py reports each team apart; the prediction was about both lenders'
rush jobs at once. Prints one row per saved run that passed.

Usage: rush.py <results dir>...
"""

import json
import statistics
import sys
from pathlib import Path

import metrics
from compare import parse

COLUMNS = ("jobs", "mean_wait_h", "kept_waiting", "max_wait_h", "borrower_delay_h", "thrown_away_cpu_h", "useful_utilisation")


def rush(records, capacity, start, end, borrower="equities"):
    """`useful_utilisation` leaves out work that was thrown away; the
    borrower's delay counts waiting, requeueing and redone work."""
    waits = [metrics.wait_h(r) for r in records if r["tier"] == "rush"]
    delays = [metrics.delay_h(r) for r in records if r["team"] == borrower and start <= r["submitted"] < end]
    thrown = metrics.thrown_away_cpu_h(records, start, end)
    used = metrics.utilisation(metrics.timeline(records, start, end), capacity)
    return {
        "jobs": len(waits),
        "mean_wait_h": statistics.mean(waits),
        "kept_waiting": sum(w > metrics.KEPT_WAITING_H for w in waits) / len(waits),
        "max_wait_h": max(waits),
        "borrower_delay_h": statistics.mean(delays),
        "thrown_away_cpu_h": thrown,
        "useful_utilisation": used - thrown / (capacity * (end - start) / 3600),
    }


def main():
    print("| Results | Configuration | Seed | %s |" % " | ".join(COLUMNS))
    print("| --- " * (3 + len(COLUMNS)) + "|")
    for folder in map(Path, sys.argv[1:]):
        for f in sorted(folder.glob("*/run.txt")):
            run = parse(f.read_text(), str(f.parent))
            if run["result"] != "pass":
                continue
            with open(f.parent / "trace.jsonl") as t:
                params = json.loads(t.readline())["params"]
            records = [json.loads(line) for line in open(f.parent / "jobs.jsonl")]
            row = rush(records, sum(params["entitlement_cpu"].values()), params["warmup_hours"] * 3600, params["hours"] * 3600)
            print("| %s | %s | %d | %s |" % (folder.name, run["config"], run["seed"], " | ".join("%.3f" % row[c] for c in COLUMNS)))


if __name__ == "__main__":
    main()
