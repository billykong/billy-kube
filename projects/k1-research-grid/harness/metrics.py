"""Metrics for one run, from the job records made by observe.py (PRD K1-31).

Input times are trace seconds; results are trace hours and CPU-hours. Every
time-based metric covers the window [start, end): after the grid has warmed up
and before submissions stop, so filling and draining the grid doesn't count.
Queue waits cover jobs *submitted* in the window, however late they started.
"""

import math
from collections import defaultdict

from tracegen import CPU_PER_NODE


# Real seconds after an eviction within which a start counts as a reclaim.
RECLAIM_WINDOW_S = 2
# Trace hours after which a job counts as kept waiting: 6 trace minutes, well
# above the 1-2 that whole-second timestamps can add at 60x.
KEPT_WAITING_H = 0.1


def cpu(record):
    return record["nodes"] * CPU_PER_NODE


def quota_changes(record):
    """[(time, change in CPU held)]. Quota goes back pod by pod as pods complete,
    so a job can hold less than its full size before it finishes. Without
    Kueue there is no quota: each pod holds its node while it runs ("pod_spans")."""
    if record.get("pod_spans") is not None:
        return [c for a, b in record["pod_spans"]
                for c in [(a, CPU_PER_NODE)] + ([(b, -CPU_PER_NODE)] if b is not None else [])]
    out, back = [], 0
    for a, b, _ in record["intervals"]:
        held = record["nodes"] - back
        out.append((a, held * CPU_PER_NODE))
        for t, total in record.get("released", []):
            if t >= a and (b is None or t < b) and total > back:
                out.append((t, (back - total) * CPU_PER_NODE))
                held, back = held - (total - back), total
        if b is not None:
            out.append((b, -held * CPU_PER_NODE))
    return out


def percentile(values, p):
    """Nearest rank: the smallest value with at least p% of values at or below it."""
    ordered = sorted(values)
    return ordered[max(1, math.ceil(len(ordered) * p / 100)) - 1]


def spread(values):
    if not values:
        return {"n": 0}
    return {"n": len(values), "p50": percentile(values, 50), "p99": percentile(values, 99), "max": max(values)}


def wait_h(record):
    """Queue wait: submission to the first time the job got its quota."""
    return (record["intervals"][0][0] - record["submitted"]) / 3600


def delay_h(record):
    """Turnaround beyond the job's own run time: waiting, requeueing and redone work."""
    return (record["intervals"][-1][1] - record["submitted"] - record["runtime_s"]) / 3600


def finished(record):
    return bool(record["intervals"]) and record["intervals"][-1][2] == "finished"


def timeline(records, start, end):
    """[(hours, {team: used CPU}, {team: demanded CPU})] for each stretch with no change.

    Demand is the CPU of pods submitted and not yet completed, running or not.
    """
    changes = defaultdict(list)
    for r in records:
        if r["submitted"] is None:
            continue
        changes[r["submitted"]].append((1, r["team"], cpu(r)))
        for t, delta in quota_changes(r):
            changes[t].append((0, r["team"], delta))
        if r.get("pod_spans") is not None:
            for _, b in r["pod_spans"]:
                if b is not None:
                    changes[b].append((1, r["team"], -CPU_PER_NODE))
            continue
        left = r["nodes"]
        for t, total in r.get("released", []):
            changes[t].append((1, r["team"], (r["nodes"] - total - left) * CPU_PER_NODE))
            left = r["nodes"] - total
        if finished(r):
            changes[r["intervals"][-1][1]].append((1, r["team"], -left * CPU_PER_NODE))
    used, demand = defaultdict(int), defaultdict(int)
    stretches, at = [], start
    for t in sorted(changes) + [end]:
        t = min(t, end)
        if t > at:
            stretches.append(((t - at) / 3600, dict(used), dict(demand)))
            at = t
        for kind, team, delta in changes.get(t, []):
            (used, demand)[kind][team] += delta
    return stretches


def utilisation(stretches, capacity):
    """CPU-hours held by jobs / CPU-hours the grid had."""
    hours = sum(h for h, _, _ in stretches)
    return sum(h * sum(used.values()) for h, used, _ in stretches) / (capacity * hours)


def share_of_entitlement(stretches, team, entitlement):
    """CPU-hours a team held / CPU-hours it is entitled to. Above 1: it borrowed."""
    hours = sum(h for h, _, _ in stretches)
    return sum(h * used.get(team, 0) for h, used, _ in stretches) / (entitlement * hours)


def entitlement_met(stretches, team, entitlement):
    """Of the CPU a team wanted and was entitled to, the part it got (0 to 1).

    A team that asks for little isn't treated unfairly by getting little, so
    what it was owed at any moment is min(demand, entitlement). Borrowing at
    one moment doesn't make up for being short at another. None: owed nothing.
    """
    owed = got = 0.0
    for h, used, demand in stretches:
        due = min(demand.get(team, 0), entitlement)
        owed += h * due
        got += h * min(used.get(team, 0), due)
    return got / owed if owed else None


def jain(values):
    """Jain's index: 1 when all values are equal, 1/n when one has everything."""
    squares = sum(v * v for v in values)
    return sum(values) ** 2 / (len(values) * squares) if squares else 1.0


def jain_by_window(records, start, end, entitlements, window_h):
    """Jain's index over teams' entitlement_met, for each window of the run."""
    out, step = [], window_h * 3600
    a = start
    while a + step <= end:
        stretches = timeline(records, a, a + step)
        met = [entitlement_met(stretches, t, e) for t, e in entitlements.items()]
        met = [m for m in met if m is not None]
        if len(met) > 1:
            out.append(jain(met))
        a += step
    return out


def met_by_window(records, start, end, team, entitlement, window_h):
    """entitlement_met for one team in each window of the run where it was owed anything."""
    out, step, a = [], window_h * 3600, start
    while a + step <= end:
        met = entitlement_met(timeline(records, a, a + step), team, entitlement)
        if met is not None:
            out.append(met)
        a += step
    return out


def partial_held_cpu_h(records, start, end):
    """Without Kueue: CPU-hours that pods held while their job waited for
    its other pods to start (from each pod's start to the job's start, or
    to the pod's own end: KWOK runs each pod for the job's run time whether
    or not the others have started, so a pod can finish before its job
    starts; m3-q3, 2026-12-19)."""
    total = 0.0
    for r in records:
        if r.get("pod_spans") and r["intervals"]:
            job_start = r["intervals"][0][0]
            for a, b in r["pod_spans"]:
                stop = min(job_start, end, b if b is not None else job_start)
                total += max(0, stop - max(a, start)) / 3600 * CPU_PER_NODE
    return total


def reclaim_waits(records, window_s):
    """{team: [wait in hours]} for jobs that started within window_s (trace
    seconds) after another team's job was evicted: the lender's wait when it
    had to take its quota back. API timestamps are whole seconds, so the
    window must allow a second or two. Only reclaims count: a job evicted
    for urgent work in its own queue (Q2) gives no other team anything back."""
    evictions = [(b, r["team"]) for r in records if "InCohortReclamation" in r.get("evicted_by", [])
                 for a, b, outcome in r["intervals"] if outcome == "evicted"]
    out = {}
    for r in records:
        if not r["intervals"]:
            continue
        start = r["intervals"][0][0]
        if any(0 <= start - b <= window_s and team != r["team"] for b, team in evictions):
            out.setdefault(r["team"], []).append(wait_h(r))
    return out


def thrown_away_cpu_h(records, start, end):
    """CPU-hours run by attempts that were evicted: no checkpoints, so all redone."""
    total = 0.0
    for r in records:
        for a, b, outcome in r["intervals"]:
            if outcome == "evicted":
                total += max(0, min(b, end) - max(a, start)) / 3600 * cpu(r)
    return total


def reserved_idle_cpu_h(records, start, end, tier, reserved_cpu):
    """CPU-hours of a slice reserved for `tier` that the tier left unused."""
    stretches = timeline([r for r in records if r["tier"] == tier], start, end)
    return sum(h * max(0, reserved_cpu - sum(used.values())) for h, used, _ in stretches)


def summarise(records, params, window_h=1.0, reserved=None):
    """All metrics for a run, as (metric name, {key: value}) pairs."""
    start, end = params["warmup_hours"] * 3600, params["hours"] * 3600
    entitlements = params["entitlement_cpu"]
    stretches = timeline(records, start, end)
    counted = [r for r in records if start <= r["submitted"] < end]
    out = []
    for team in entitlements:
        for tier in sorted({r["tier"] for r in counted if r["team"] == team}):
            group = [r for r in counted if r["team"] == team and r["tier"] == tier]
            for name, value in (("queue_wait_h", wait_h), ("delay_h", delay_h)):
                values = [value(r) for r in group]
                extra = {"mean": sum(values) / len(values),
                         "kept_waiting": sum(v > KEPT_WAITING_H for v in values) / len(values)}
                out.append((name, dict(team=team, tier=tier, **spread(values),
                                       **(extra if name == "queue_wait_h" else {}))))
    reclaims = reclaim_waits(counted, RECLAIM_WINDOW_S * params.get("time_scale", 60))
    for team in entitlements:
        if team in reclaims:
            out.append(("reclaim_wait_h", dict(team=team, **spread(reclaims[team]))))
    for team, entitlement in entitlements.items():
        out.append(("share", {
            "team": team,
            "of_entitlement": share_of_entitlement(stretches, team, entitlement),
            "entitlement_met": entitlement_met(stretches, team, entitlement),
            "entitlement_met_worst_window": min(met_by_window(records, start, end, team, entitlement, window_h),
                                                default=None),
        }))
    windows = jain_by_window(records, start, end, entitlements, window_h)
    out.append(("grid", {
        "utilisation": utilisation(stretches, sum(entitlements.values())),
        "jain_window_h": window_h,
        "jain_p50": percentile(windows, 50) if windows else None,
        "jain_min": min(windows) if windows else None,
        "thrown_away_cpu_h": thrown_away_cpu_h(records, start, end),
        "evictions": sum(1 for r in records for a, b, o in r["intervals"] if o == "evicted" and start <= b < end),
        "reserved_idle_cpu_h": reserved_idle_cpu_h(records, start, end, **reserved) if reserved else 0.0,
        "partial_held_cpu_h": partial_held_cpu_h(records, start, end),
        "jobs_completed": sum(1 for r in records if finished(r) and start <= r["intervals"][-1][1] < end),
    }))
    return out
