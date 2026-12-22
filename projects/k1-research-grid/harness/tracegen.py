#!/usr/bin/env python3
"""Seeded job traces for the K1 grid (PRD K1-30).

A trace is a list of jobs {id, t, team, tier, nodes, runtime_s}, with times in
trace seconds. It is built from independent streams (see traces/*.json). Each
stream has its own random sequences, so changing one team's parameters leaves
the other teams' jobs exactly as they were.

A stream's `load` is the CPU it asks for on average, as a fraction of its
team's entitlement. The arrival rate is derived from it, so sweeping the run
time changes job length without also changing how busy the grid is.
`rate_factor` multiplies the arrival rate on top: 10 is a "loud" team sending
10x the jobs, and so 10x the load.
`window_hours` [start, end] makes a stream submit only between those hours, for
example a rush before the open; its load is then the load inside the window.

Usage: tracegen.py <params.json> <seed>      (prints the trace as JSON lines)
"""

import hashlib
import json
import math
import random
import sys
from statistics import NormalDist

CPU_PER_NODE = 32


def clipped_runtime(rt, z):
    """Run time in minutes: lognormal around the median, clipped to [min, max]."""
    return min(max(rt["median"] * math.exp(rt["sigma"] * z), rt["min"]), rt["max"])


def mean_runtime(rt):
    """Mean of the clipped distribution, in minutes (clipping moves it)."""
    n = 2000
    return sum(clipped_runtime(rt, NormalDist().inv_cdf((i + 0.5) / n)) for i in range(n)) / n


def mean_nodes(nodes):
    return sum(size * weight for size, weight in nodes) / sum(weight for _, weight in nodes)


def jobs_per_hour(stream, entitlement_cpu):
    """Average arrival rate that produces the stream's load."""
    job_cpu_hours = mean_nodes(stream["nodes"]) * CPU_PER_NODE * mean_runtime(stream["runtime_minutes"]) / 60
    return stream["load"] * entitlement_cpu / job_cpu_hours * stream.get("rate_factor", 1)


def on_phases(burst, hours, rng):
    """[(start, end)] hours in which the stream submits; all of it without `burst`."""
    if not burst:
        return [(0.0, hours)]
    on, off = burst["on_hours"], burst["off_hours"]
    t, active, phases = 0.0, rng.random() < on / (on + off), []
    while t < hours:
        end = t + rng.expovariate(1 / (on if active else off))
        if active:
            phases.append((t, min(end, hours)))
        t, active = end, not active
    return phases


def generate(params, seed):
    """The trace's jobs, ordered by submission time."""
    scale, jobs = params["time_scale"], []
    for stream in params["streams"]:
        arrivals = random.Random("%s/%s/arrivals" % (seed, stream["name"]))
        shapes = random.Random("%s/%s/shapes" % (seed, stream["name"]))
        burst = stream.get("burst")
        duty = burst["on_hours"] / (burst["on_hours"] + burst["off_hours"]) if burst else 1
        rate = jobs_per_hour(stream, params["entitlement_cpu"][stream["team"]]) / duty
        sizes, weights = zip(*stream["nodes"])
        n = 0
        opens, closes = stream.get("window_hours", (0.0, params["hours"]))
        for start, end in on_phases(burst, params["hours"], arrivals):
            start, end = max(start, opens), min(end, closes)
            t = start + arrivals.expovariate(rate)
            while t < end:
                minutes = clipped_runtime(stream["runtime_minutes"], shapes.gauss(0, 1))
                jobs.append({
                    "id": "%s-%04d" % (stream["name"], n),
                    "t": round(t * 3600, 1),
                    "team": stream["team"],
                    "tier": stream["tier"],
                    "nodes": shapes.choices(sizes, weights)[0],
                    # A whole number of real seconds: API timestamps have no finer grain.
                    "runtime_s": max(1, round(minutes * 60 / scale)) * scale,
                })
                n += 1
                t += arrivals.expovariate(rate)
    return sorted(jobs, key=lambda j: (j["t"], j["id"]))


def digest(jobs):
    """Short hash of the jobs: two runs are comparable only if it matches."""
    return hashlib.sha256(json.dumps(jobs, sort_keys=True).encode()).hexdigest()[:12]


def offered_load(params, jobs):
    """{team: CPU-hours asked for / CPU-hours it is entitled to} for this seed."""
    asked = dict.fromkeys(params["entitlement_cpu"], 0.0)
    for j in jobs:
        asked[j["team"]] += j["nodes"] * CPU_PER_NODE * j["runtime_s"] / 3600
    return {t: asked[t] / (cpu * params["hours"]) for t, cpu in params["entitlement_cpu"].items()}


def main():
    with open(sys.argv[1]) as f:
        params = json.load(f)
    jobs = generate(params, int(sys.argv[2]))
    print(json.dumps({"params": params, "seed": int(sys.argv[2]), "digest": digest(jobs)}))
    for j in jobs:
        print(json.dumps(j))
    load = " ".join("%s=%.2f" % kv for kv in offered_load(params, jobs).items())
    print("jobs=%d digest=%s offered_load: %s" % (len(jobs), digest(jobs), load), file=sys.stderr)


if __name__ == "__main__":
    main()
