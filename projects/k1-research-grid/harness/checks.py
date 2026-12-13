"""Decides whether a run may be used (PRD K1-34, LAB-15).

Two kinds of check: the run was sound (every job ran, on time, on a grid that
kept up), and the policy the run is named after showed up in what happened. A
configuration file says what to expect (see configs/*.json):

  borrowing   "some": a team held more than its quota; "none": no team did.
              Either way, each team's CPU in Kueue's own ClusterQueue status
              must match the Workloads, give or take MAX_STATUS_LAG_S, or
              the records are missing something (or Kueue is).
  evictions   "some" or "none".
  eviction_reason  if set, every eviction must have this reason (for
              example InCohortReclamation: a lender taking back its quota).
  quota_binds true: a job waited while the rest of the grid had room for it.
              Without this, a strict-quota run where nobody hit a quota would
              pass while testing nothing.
"""

from metrics import cpu, finished, percentile, quota_changes

# Real seconds. API timestamps are whole seconds, so 1 s of each is rounding.
MAX_SUBMIT_LAG_S = 2
MAX_OVERHEAD_P99_S = 4
# Real seconds by which a figure in Kueue's ClusterQueue status may trail
# the Workloads. Kueue writes that status a little after the Workloads change,
# and a write can land after a newer one, so a stale figure can stay up until
# the next change. Every figure it shows must still be one the Workloads held
# within this many seconds. Set to twice the worst seen in three borrowing
# runs (1.02 s over 570 figures, 2026-12-13), before the runs that test it.
MAX_STATUS_LAG_S = 2.0
# A wall-clock step this big would make API timestamps (whole seconds) wrong
# by more than their rounding. WSL2 steps its clock back now and then.
MAX_CLOCK_STEP_S = 1.0


def held_within(usage, t, value):
    """Seconds from t to the nearest moment `usage` ([(time, CPU)] steps,
    0 before the first) held exactly `value`; infinity if it never did."""
    steps = [(float("-inf"), 0)] + list(usage)
    best = float("inf")
    for i, (a, v) in enumerate(steps):
        b = steps[i + 1][0] if i + 1 < len(steps) else float("inf")
        if v == value and b > a:
            best = min(best, 0 if a <= t < b else (a - t if t < a else t - b))
    return best


def unheld(usage, kueue):
    """[(seconds, time, Kueue's figure)] for each figure Kueue showed for one
    team, worst first, with how far it is from a moment the Workloads held it.
    If the two end on different figures, that counts as never held."""
    out = sorted(((held_within(usage, t, v), t, v) for t, v in kueue), reverse=True)
    if (usage[-1][1] if usage else 0) != (kueue[-1][1] if kueue else 0):
        out.insert(0, (float("inf"), kueue[-1][0] if kueue else 0, kueue[-1][1] if kueue else 0))
    return out


def borrowing_check(records, params, expect, observed):
    """policy-borrowing: borrowing happened as expected, and every figure in
    Kueue's own status was one the Workloads held within MAX_STATUS_LAG_S."""
    entitlements = params["entitlement_cpu"]
    seen = max(peaks(records, entitlements)["over_quota"].values())
    reported = max((v for s in observed["kueue_borrowed"].values() for _, v in s), default=0)
    worst = max(((u, team) for team in entitlements
                 for u in unheld(observed["usage"].get(team, []), observed["kueue_usage"].get(team, []))[:1]),
                key=lambda x: x[0][0], default=None)
    detail = "expect=%s peak_over_quota_cpu=%d kueue_reported_cpu=%d" % (expect["borrowing"], seen, reported)
    if worst:
        (seconds, at, value), team = worst
        detail += " kueue_figure_off_by_s=%.2f limit=%.1f team=%s at_s=%.1f cpu=%d" % (
            seconds, MAX_STATUS_LAG_S, team, at, value)
    borrowed = seen > 0 and reported > 0 if expect["borrowing"] == "some" else seen <= 0 and reported == 0
    return "policy-borrowing", borrowed and (worst is None or worst[0][0] <= MAX_STATUS_LAG_S), detail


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

    records carry late_s, how late the job was submitted (local clock).
    observed: per team, [(arrival time, CPU)] in real seconds on a clock that
    doesn't step: "usage" from the Workloads, "kueue_usage" and
    "kueue_borrowed" from the ClusterQueue status. "clock_steps": sizes of
    the wall-clock steps seen during the run (see run.py).
    """
    scale, entitlements = params["time_scale"], params["entitlement_cpu"]
    out = [("observation-complete", observed_fully, "")]
    done = sum(1 for r in records if r["submitted"] is not None and finished(r))
    out.append(("all-jobs-finished", done == len(records) > 0, "finished=%d/%d" % (done, len(records))))

    # Measured by the harness, not from creationTimestamp: a wall-clock step
    # can make an API timestamp look early.
    lag = max((r["late_s"] for r in records if r.get("late_s") is not None), default=float("inf"))
    out.append(("submitted-on-time", lag <= MAX_SUBMIT_LAG_S, "max_lag_s=%.1f limit=%d" % (lag, MAX_SUBMIT_LAG_S)))
    step = max(map(abs, observed["clock_steps"]), default=0)
    out.append(("clock-steady", step < MAX_CLOCK_STEP_S, "steps=%d largest_s=%.2f limit=%.1f" % (
        len(observed["clock_steps"]), step, MAX_CLOCK_STEP_S)))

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
    reasons = sorted({why for r in records for why in r.get("evicted_by", [])})
    right_reason = "eviction_reason" not in expect or reasons in ([], [expect["eviction_reason"]])
    out.append(("policy-evictions", (evictions > 0) == (expect["evictions"] == "some") and right_reason,
                "expect=%s evictions=%d reasons=%s" % (expect["evictions"], evictions, ",".join(reasons) or "none")))
    if expect.get("quota_binds"):
        out.append(("policy-quota-binds", peak["blocked_h"] > 0, "hours_blocked_with_room=%.2f" % peak["blocked_h"]))
    return out
