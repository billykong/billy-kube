#!/usr/bin/env python3
"""Lending, reclaim and urgent eviction, apart and together: does the
thrown-away work add up? Prints one row per saved run that passed (see
counts), then for
each seed with all of lend, preempt and lend-preempt the two alone, added up,
against both together.

Usage: combined.py <results dir>...
"""

import json
import re
import statistics
import sys
from pathlib import Path

import checks
import metrics
from compare import parse

COLUMNS = ("rush_mean_wait_h", "urgent_jobs", "urgent_late", "urgent_max_wait_h", "urgent_evicted", "research_delay_h",
           "by_lenders_cpu_h", "by_urgent_cpu_h", "thrown_away_cpu_h", "useful_utilisation")


def thrown_by(records, reason, start, end):
    """CPU-hours thrown away by evictions with that reason. A record's
    evicted_by lists the reasons of its evicted intervals, in order. Two
    evictions within one second share a timestamp and are listed once, so a
    job may have fewer reasons than evictions: fine if they're all the same."""
    total = 0.0
    for r in records:
        evicted = [i for i in r["intervals"] if i[2] == "evicted"]
        reasons = r["evicted_by"]
        if len(evicted) != len(reasons):
            if len(set(reasons)) != 1:
                raise ValueError("%s: %d evictions, %d reasons" % (r["id"], len(evicted), len(reasons)))
            reasons = reasons[:1] * len(evicted)
        total += sum(max(0, min(b, end) - max(a, start)) / 3600 * metrics.cpu(r)
                     for (a, b, _), why in zip(evicted, reasons) if why == reason)
    return total


def counts(text, records, header):
    """Whether the run passed, or failed only on-time checks that it passes
    now: they once counted a job as owed while evicted jobs of its own team
    were queued ahead of it. run.txt keeps the verdict of the day."""
    if "summary result=pass" in text:
        return True
    failed = set(re.findall(r"^check name=(\S+) result=fail", text, re.M))
    now = {name: ok for name, ok, _ in checks.on_time_checks(records, header["params"], header["config"]["expect"])}
    return "summary result=fail" in text and bool(failed) and all(now.get(name) for name in failed)


def combined(records, capacity, start, end, borrower="equities"):
    counted = [r for r in records if start <= r["submitted"] < end]
    urgent = [metrics.wait_h(r) for r in counted if r["tier"] == "urgent"]
    thrown = metrics.thrown_away_cpu_h(records, start, end)
    used = metrics.utilisation(metrics.timeline(records, start, end), capacity)
    return {
        "rush_mean_wait_h": statistics.mean(metrics.wait_h(r) for r in counted if r["tier"] == "rush"),
        "urgent_jobs": len(urgent),
        "urgent_late": sum(w > metrics.KEPT_WAITING_H for w in urgent),
        "urgent_max_wait_h": max(urgent),
        "urgent_evicted": sum(1 for r in records if r["tier"] == "urgent" for i in r["intervals"] if i[2] == "evicted"),
        "research_delay_h": statistics.mean(metrics.delay_h(r) for r in counted
                                            if r["team"] == borrower and r["tier"] == "research"),
        "by_lenders_cpu_h": thrown_by(records, "InCohortReclamation", start, end),
        "by_urgent_cpu_h": thrown_by(records, "InClusterQueue", start, end),
        "thrown_away_cpu_h": thrown,
        "useful_utilisation": used - thrown / (capacity * (end - start) / 3600),
    }


def added_up(thrown):
    """{config: {seed: CPU-hours}} -> [(seed, the two alone added up, both together)]."""
    lend, urgent, both = (thrown.get(c, {}) for c in ("lend", "preempt", "lend-preempt"))
    return [(s, lend[s] + urgent[s], both[s]) for s in sorted(set(lend) & set(urgent) & set(both))]


def main():
    print("| Configuration | Seed | %s |" % " | ".join(COLUMNS))
    print("| --- " * (2 + len(COLUMNS)) + "|")
    thrown = {}
    for folder in map(Path, sys.argv[1:]):
        for f in sorted(folder.glob("*/run.txt")):
            text = f.read_text()
            run = parse(text, str(f.parent))
            with open(f.parent / "trace.jsonl") as t:
                header = json.loads(t.readline())
            params = header["params"]
            records = [json.loads(line) for line in open(f.parent / "jobs.jsonl")]
            if not counts(text, records, header):
                continue
            row = combined(records, sum(params["entitlement_cpu"].values()), params["warmup_hours"] * 3600, params["hours"] * 3600)
            if run["seed"] in thrown.setdefault(run["config"], {}):
                sys.exit("two runs of %s seed %d" % (run["config"], run["seed"]))
            thrown[run["config"]][run["seed"]] = row["thrown_away_cpu_h"]
            print("| %s | %d | %s |" % (run["config"], run["seed"], " | ".join("%.4g" % row[c] for c in COLUMNS)))
    rows = added_up(thrown)
    if rows:
        print("\n| Seed | Apart, added up | Together | Together / apart |\n| --- | --- | --- | --- |")
        for seed, apart, together in rows + [("all", sum(r[1] for r in rows), sum(r[2] for r in rows))]:
            print("| %s | %.0f | %.0f | %.2f |" % (seed, apart, together, together / apart))


if __name__ == "__main__":
    main()
