#!/usr/bin/env python3
"""Compares configurations across saved runs, as a Markdown table (K1-31).

Each cell is the median over seeds with the min-max spread. Differences are
taken per seed, between runs of the same trace, and then summarised: seeds
differ from each other more than policies do. Failed runs are named and left
out; runs of different traces are never paired.

Usage: compare.py [--configs strict,borrow] <results dir>      (first = baseline)
"""

import argparse
import re
import statistics
import sys
from pathlib import Path

KV = re.compile(r'(\w+)=("[^"]*"|\S*)')
LABELS = ("name", "team", "tier", "jain_window_h", "n")


def parse(text, name):
    run = {"name": name, "metrics": {}, "result": "missing", "env": {}}
    for line in text.splitlines():
        record, _, rest = line.partition(" ")
        kv = {k: v.strip('"') for k, v in KV.findall(rest)}
        if record == "env":
            run["env"] = kv
        elif record == "run":
            run.update(config=kv["config"], trace=kv["trace"], seed=int(kv["seed"]), digest=kv["digest"])
        elif record == "summary":
            run["result"] = kv["result"]
        elif record == "metric":
            label = " ".join(kv[k] for k in ("name", "team", "tier") if k in kv)
            for k, v in kv.items():
                if k not in LABELS and v != "None":
                    run["metrics"]["%s %s" % (label, k)] = float(v)
    return run


def cell(values, sign=""):
    if not values:
        return "-"
    number = "%" + sign + ".3f"
    text = number % statistics.median(values)
    if len(values) > 1:
        text += (" (" + number + " to " + number + ")") % (min(values), max(values))
    return text


def report(runs, configs):
    bad = [r for r in runs if r["result"] != "pass"]
    good = [r for r in runs if r["result"] == "pass" and r["config"] in configs]
    by = {c: {} for c in configs}
    for r in good:
        if r["seed"] in by[r["config"]]:
            sys.exit("two runs of %s seed %d: %s, %s" % (r["config"], r["seed"], by[r["config"]][r["seed"]]["name"], r["name"]))
        by[r["config"]][r["seed"]] = r
    for seed in sorted({r["seed"] for r in good}):
        if len({r["digest"] for r in good if r["seed"] == seed}) > 1:
            sys.exit("seed %d: runs used different traces, so they can't be compared" % seed)

    base, out = configs[0], []
    for c in configs:
        out.append("- `%s`: seeds %s" % (c, ", ".join(map(str, sorted(by[c]))) or "none"))
        if len(by[c]) < 3:
            out.append("  - **fewer than 3 runs: not publishable (NFR-11)**")
        if any(r["env"].get("git_dirty") != "0" for r in by[c].values()):
            out.append("  - **includes runs of uncommitted code**")
    out += ["- failed run, left out: %s" % r["name"] for r in bad] + [""]
    out.append("| Metric | %s |" % " | ".join(configs + ["%s - %s" % (c, base) for c in configs[1:]]))
    out.append("| --- " * (2 * len(configs)) + "|")
    names = list(dict.fromkeys(m for r in good for m in r["metrics"]))
    for m in names:
        cells = [cell([r["metrics"][m] for r in by[c].values() if m in r["metrics"]]) for c in configs]
        for c in configs[1:]:
            shared = [s for s in by[base] if s in by[c] and m in by[base][s]["metrics"] and m in by[c][s]["metrics"]]
            cells.append(cell([by[c][s]["metrics"][m] - by[base][s]["metrics"][m] for s in shared], "+"))
        out.append("| %s | %s |" % (m, " | ".join(cells)))
    return "\n".join(out)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--configs", default="strict,borrow")
    p.add_argument("results", type=Path)
    a = p.parse_args()
    runs = [parse(f.read_text(), str(f.parent)) for f in sorted(a.results.glob("*/run.txt"))]
    if not runs:
        sys.exit("no runs in %s" % a.results)
    print(report(runs, a.configs.split(",")))


if __name__ == "__main__":
    main()
