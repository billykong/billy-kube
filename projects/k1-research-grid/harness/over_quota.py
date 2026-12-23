#!/usr/bin/env python3
"""How a team fared while it asked for more than its quota (Q3a).

Per saved run that passed: the part of the window in which the team's demand
was over its quota, `entitlement_met` over the whole window and over that part
only, `entitlement_met` less the team's own thrown-away work (which that metric
counts as received), and the CPU-hours thrown away. Then the median per
configuration (min to max).

Usage: over_quota.py <team> <results dir>...
"""

import json
import statistics
import sys
from pathlib import Path

import metrics
from compare import parse

COLUMNS = ("over_quota", "met", "met_while_over", "met_less_thrown_away", "thrown_away_cpu_h")


def over_quota(records, team, entitlement, start, end):
    stretches = metrics.timeline(records, start, end)
    over = [s for s in stretches if s[2].get(team, 0) > entitlement]
    owed = sum(h * min(demand.get(team, 0), entitlement) for h, _, demand in stretches)
    thrown = metrics.thrown_away_cpu_h([r for r in records if r["team"] == team], start, end)
    met = metrics.entitlement_met(stretches, team, entitlement)
    return {
        "over_quota": sum(h for h, _, _ in over) / sum(h for h, _, _ in stretches),
        "met": met,
        "met_while_over": metrics.entitlement_met(over, team, entitlement) if over else None,
        "met_less_thrown_away": met - thrown / owed if owed else None,
        "thrown_away_cpu_h": thrown,
    }


def cell(values):
    values = [v for v in values if v is not None]
    if not values:
        return "-"
    return "%.3f (%.3f to %.3f)" % (statistics.median(values), min(values), max(values))


def main():
    team = sys.argv[1]
    print("| Results | Configuration | Seeds | %s |" % " | ".join(COLUMNS))
    print("| --- " * (3 + len(COLUMNS)) + "|")
    for folder in map(Path, sys.argv[2:]):
        by = {}
        for f in sorted(folder.glob("*/run.txt")):
            run = parse(f.read_text(), str(f.parent))
            if run["result"] != "pass":
                continue
            with open(f.parent / "trace.jsonl") as t:
                params = json.loads(t.readline())["params"]
            records = [json.loads(line) for line in open(f.parent / "jobs.jsonl")]
            by.setdefault(run["config"], []).append(over_quota(
                records, team, params["entitlement_cpu"][team], params["warmup_hours"] * 3600, params["hours"] * 3600))
        for config, rows in by.items():
            print("| %s | %s | %d | %s |" % (folder.name, config, len(rows),
                                             " | ".join(cell([r[c] for r in rows]) for c in COLUMNS)))


if __name__ == "__main__":
    main()
