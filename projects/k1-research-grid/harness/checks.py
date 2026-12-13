"""Decides whether a run may be used (PRD K1-34, LAB-15).

Two kinds of check: the run was sound (every job ran, on time, on a grid that
kept up), and the policy the run is named after showed up in what happened. A
configuration file says what to expect (see configs/*.json):

  borrowing   "some": a team held more than its quota; "none": no team did.
              Either way, each team's peak must be the same in the records
              and in Kueue's own ClusterQueue status, or the records are
              missing something (or Kueue is).
  evictions   "some" or "none".
  quota_binds true: a job waited while the rest of the grid had room for it.
              Without this, a strict-quota run where nobody hit a quota would
              pass while testing nothing.
"""

from metrics import cpu, finished, percentile, quota_changes

# Real seconds. API timestamps are whole seconds, so 1 s of each is rounding.
MAX_SUBMIT_LAG_S = 2
MAX_OVERHEAD_P99_S = 4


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


def check_run(records, params, expect, reported_borrowed, spec_unchanged, observed_fully):
    """[(check name, passed, detail)] for one run.

    reported_borrowed: {team: peak CPU that Kueue's own ClusterQueue status
    called borrowed}, a second source for what the records say. Teams whose
    two figures differ are named in the detail as team=records/kueue.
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

    seen = max(peak["over_quota"].values())
    differ = sorted(t for t in entitlements if peak["over_quota"][t] != reported_borrowed.get(t, 0))
    detail = "expect=%s peak_over_quota_cpu=%d kueue_reported_cpu=%d" % (
        expect["borrowing"], seen, max(reported_borrowed.values(), default=0))
    detail += "".join(" %s=%d/%d" % (t, peak["over_quota"][t], reported_borrowed.get(t, 0)) for t in differ)
    borrowed = seen > 0 if expect["borrowing"] == "some" else seen <= 0
    out.append(("policy-borrowing", borrowed and not differ, detail))

    evictions = sum(1 for r in records for i in r["intervals"] if i[2] == "evicted")
    out.append(("policy-evictions", (evictions > 0) == (expect["evictions"] == "some"),
                "expect=%s evictions=%d" % (expect["evictions"], evictions)))
    if expect.get("quota_binds"):
        out.append(("policy-quota-binds", peak["blocked_h"] > 0, "hours_blocked_with_room=%.2f" % peak["blocked_h"]))
    return out
