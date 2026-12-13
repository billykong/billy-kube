"""Decides whether a run may be used (PRD K1-34, LAB-15).

Two kinds of check: the run was sound (every job ran, on time, on a grid that
kept up), and the policy the run is named after showed up in what happened. A
configuration file says what to expect (see configs/*.json):

  borrowing   "some": a team held more than its quota; "none": no team did.
              Either way, Kueue's own ClusterQueue status must agree with
              the Workloads moment by moment, apart from short lags, or the
              records are missing something (or Kueue is).
  evictions   "some" or "none".
  quota_binds true: a job waited while the rest of the grid had room for it.
              Without this, a strict-quota run where nobody hit a quota would
              pass while testing nothing.
"""

from metrics import cpu, finished, percentile, quota_changes

# Real seconds. API timestamps are whole seconds, so 1 s of each is rounding.
MAX_SUBMIT_LAG_S = 2
MAX_OVERHEAD_P99_S = 4
# Real seconds that Kueue's ClusterQueue status may differ from the
# Workloads at a stretch. It is updated after the Workloads, and may skip a
# level that lasts less than this.
MAX_STATUS_LAG_S = 1.0


def disagreements(usage, borrowed, entitlement):
    """[(start, seconds, records' CPU over quota, Kueue's)] for each stretch
    where Kueue's borrowed figure differs from what the Workloads held over
    the team's quota. Both are [(time, value)] steps; the values are those at
    the start of the stretch. A stretch still open at the end never ends.
    """
    # By time only: each series keeps its own order within one moment.
    steps = sorted([(t, 0, v) for t, v in usage] + [(t, 1, v) for t, v in borrowed], key=lambda s: s[:2])
    now, out, start = [0, 0], [], None
    for i, (t, source, v) in enumerate(steps):
        now[source] = v
        if i + 1 < len(steps) and steps[i + 1][0] == t:
            continue  # take every change at one moment together
        over = max(0, now[0] - entitlement)
        if over != now[1] and start is None:
            start = (t, over, now[1])
        elif over == now[1] and start is not None:
            out.append((start[0], t - start[0], start[1], start[2]))
            start = None
    if start is not None:
        out.append((start[0], float("inf"), start[1], start[2]))
    return out


def borrowing_check(records, params, expect, observed):
    """policy-borrowing: borrowing happened as expected, and Kueue's figure
    agreed with the Workloads apart from lags up to MAX_STATUS_LAG_S."""
    entitlements = params["entitlement_cpu"]
    seen = max(peaks(records, entitlements)["over_quota"].values())
    reported = max((v for s in observed["kueue_borrowed"].values() for _, v in s), default=0)
    worst = max(((d, team) for team, e in entitlements.items()
                 for d in disagreements(observed["usage"].get(team, []), observed["kueue_borrowed"].get(team, []), e)),
                key=lambda x: x[0][1], default=None)
    detail = "expect=%s peak_over_quota_cpu=%d kueue_reported_cpu=%d" % (expect["borrowing"], seen, reported)
    if worst:
        (start, seconds, over, kueue), team = worst
        detail += " longest_disagreement_s=%.2f limit=%.1f team=%s at_s=%.1f records=%d kueue=%d" % (
            seconds, MAX_STATUS_LAG_S, team, start, over, kueue)
    borrowed = seen > 0 and reported > 0 if expect["borrowing"] == "some" else seen <= 0 and reported == 0
    agree = worst is None or worst[0][1] <= MAX_STATUS_LAG_S
    return "policy-borrowing", borrowed and agree, detail


def peaks(records, entitlements):
    """From the records: peak CPU over quota per team, peak grid use, and
    whether a waiting job would have fitted in the grid's free CPU."""
    capacity = sum(entitlements.values())
    events = []
    for r in records:
        # At one timestamp: releases first, then admissions, then new arrivals.
        for t, delta in quota_changes(r):
            events.append((t, 1 if delta > 0 else 0, r["team"], delta, r))
        for _, b, outcome in r["intervals"]:
            if outcome == "evicted":
                events.append((b, 2, r["team"], 0, r))
        if r["submitted"] is not None:
            events.append((r["submitted"], 2, r["team"], 0, r))
    events.sort(key=lambda e: e[:2])
    used, waiting = dict.fromkeys(entitlements, 0), {}
    over, grid_peak, blocked_s = dict.fromkeys(entitlements, 0), 0, 0
    last = None
    for t, kind, team, delta, r in events:
        if last is not None and t > last:
            free = capacity - sum(used.values())
            if any(cpu(w) <= free and used[w["team"]] + cpu(w) > entitlements[w["team"]] for w in waiting.values()):
                blocked_s += t - last
        last = t
        used[team] += delta
        if kind == 1:
            waiting.pop(r["id"], None)
        elif kind == 2 and not any(a <= t and (b is None or t < b) for a, b, _ in r["intervals"]):
            waiting[r["id"]] = r
        over[team] = max(over[team], used[team] - entitlements[team])
        grid_peak = max(grid_peak, sum(used.values()))
    return {"over_quota": over, "grid": grid_peak, "blocked_h": blocked_s / 3600}


def check_run(records, params, expect, observed, spec_unchanged, observed_fully):
    """[(check name, passed, detail)] for one run.

    observed: timelines by arrival, in real seconds: "usage", the CPU each
    team held according to its Workloads, and "kueue_borrowed", what Kueue's
    own ClusterQueue status called borrowed (see run.py).
    """
    scale, entitlements = params["time_scale"], params["entitlement_cpu"]
    out = [("observation-complete", observed_fully, "")]
    done = sum(1 for r in records if r["submitted"] is not None and finished(r))
    out.append(("all-jobs-finished", done == len(records) > 0, "finished=%d/%d" % (done, len(records))))

    lags = [(r["submitted"] - r["t"]) / scale for r in records if r["submitted"] is not None]
    lag = max(map(abs, lags), default=float("inf"))
    out.append(("submitted-on-time", lag <= MAX_SUBMIT_LAG_S, "max_lag_s=%.1f limit=%d" % (lag, MAX_SUBMIT_LAG_S)))

    over = [(r["intervals"][-1][1] - r["intervals"][-1][0] - r["runtime_s"]) / scale for r in records if finished(r)]
    overhead = percentile(over, 99) if over else float("inf")
    out.append(("grid-keeps-up", overhead <= MAX_OVERHEAD_P99_S, "overhead_p50_s=%.1f overhead_p99_s=%.1f limit=%d" % (
        percentile(over, 50) if over else float("inf"), overhead, MAX_OVERHEAD_P99_S)))

    peak = peaks(records, entitlements)
    capacity = sum(entitlements.values())
    out.append(("within-capacity", peak["grid"] <= capacity, "peak_cpu=%d capacity=%d" % (peak["grid"], capacity)))
    out.append(("policy-unchanged-during-run", spec_unchanged, ""))

    out.append(borrowing_check(records, params, expect, observed))

    evictions = sum(1 for r in records for i in r["intervals"] if i[2] == "evicted")
    out.append(("policy-evictions", (evictions > 0) == (expect["evictions"] == "some"),
                "expect=%s evictions=%d" % (expect["evictions"], evictions)))
    if expect.get("quota_binds"):
        out.append(("policy-quota-binds", peak["blocked_h"] > 0, "hours_blocked_with_room=%.2f" % peak["blocked_h"]))
    return out
