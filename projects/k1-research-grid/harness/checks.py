"""Decides whether a run may be used (PRD K1-34, LAB-15).

Two kinds of check: the run was sound (every job ran, on time, on a grid that
kept up), and the policy the run is named after showed up in what happened. A
configuration file says what to expect (see configs/*.json):

  borrowing   "some": a team held more than its quota; "none": no team did;
              "pool": a team held more than its entitlement in a queue
              shared by all teams, where Kueue reports nothing borrowed.
              Either way, each ClusterQueue's CPU in Kueue's own status
              must match the Workloads, give or take MAX_STATUS_LAG_S, or
              the records are missing something (or Kueue is).
              "unmanaged": no Kueue at all; there must be no Workload.
  evictions   "some", "none" or "any". Reclaim runs say "any": whether a
              lender ever wants its quota back while it is lent depends on
              the trace, so a run with no evictions can still be sound.
  eviction_reason  if set, every eviction must have this reason (for
              example InCohortReclamation: a lender taking back its quota),
              or one of these reasons, if a list.
  every_reason  true: each reason in that list must also have occurred, so a
              run of two kinds of eviction together really had both.
  fair_sharing  true: Kueue reported a weighted share above 0 for some
              ClusterQueue, so fair sharing was on and somebody borrowed.
  admission_fair_sharing  true: Kueue reported consumed CPU for every
              team's LocalQueue, so its usage was being tracked.
  reclaim     true: every job that fitted in its team's own quota when it
              was submitted started within MAX_RECLAIM_S, evicting
              borrowers if it had to (PRD K1-11). Without reclaim, such a job
              waits for borrowed work to finish, so this fails on any trace
              where a lender wanted its quota back.
  urgent_on_time  {"tier", "capacity_cpu": {team: CPU}}: as reclaim, but
              for that tier's jobs only, against that capacity: the team's
              whole quota when the tier may evict lower priorities, or the
              slice reserved for it (PRD K1-12, K1-13).
  tier_cap    {"team", "tier", "cpu"}: that tier never held more, for example
              research kept out of a reserved slice.
  priorities  {tier: value}: the priority Kueue gave each job of the tier
              (0: no priority class), so a priority run really had them.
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
# Real seconds an owed job (see owed_waits) may wait with reclaim on: Kueue
# evicts the borrower, waits for its pods to go and admits the job. Twice
# the worst seen in the two clean reclaim runs (2 s over 397 owed jobs,
# 2026-12-14). With borrowing and no reclaim, the same traces showed 5-12 s.
MAX_RECLAIM_S = 4
# Real seconds within which Workload changes count as one moment, in any
# order. Kueue applied a job finishing and another starting, 0.002-0.05 s
# apart, in the other order from the API, and showed the in-between total
# (3 of 8 Q2 runs, 2026-12-14). Twice the widest gap seen.
TOGETHER_S = 0.1
# A wall-clock step this big would make API timestamps (whole seconds) wrong
# by more than their rounding. WSL2 steps its clock back now and then.
MAX_CLOCK_STEP_S = 1.0


def held_intervals(usage):
    """[(start, end, CPU)]: when the Workloads held each figure. Changes
    that arrive within TOGETHER_S of each other count as one group, during
    which any partial total of the group, in any order, counts as held:
    Kueue may apply them in another order than the API stored them."""
    steps = [(float("-inf"), 0)] + list(usage)
    out = []
    for i, (a, v) in enumerate(steps):
        b = steps[i + 1][0] if i + 1 < len(steps) else float("inf")
        if b > a:
            out.append((a, b, v))
    i = 1
    while i < len(steps):
        j = i
        while j + 1 < len(steps) and steps[j + 1][0] - steps[j][0] < TOGETHER_S:
            j += 1
        if j > i:
            base, sums = steps[i - 1][1], {0}
            for k in range(i, j + 1):
                change = steps[k][1] - steps[k - 1][1]
                sums |= {x + change for x in sums}
            out += [(steps[i][0], steps[j][0], base + x) for x in sums]
        i = j + 1
    return out


def held_within(usage, t, value):
    """Seconds from t to the nearest moment `usage` ([(time, CPU)] steps,
    0 before the first) held exactly `value`; infinity if it never did."""
    best = float("inf")
    for a, b, v in held_intervals(usage):
        if v == value:
            best = min(best, 0 if a <= t <= b else (a - t if t < a else t - b))
    return best


def over_capacity(usage, capacity):
    """(most CPU held across all ClusterQueues at once, adding up each
    queue's steps in the order the watch saw them (see usage_timeline);
    [(start, end)] of each stretch over capacity, end inf if it never ended)."""
    steps = sorted((t, queue, v) for queue, series in usage.items() for t, v in series)
    held, peak, stretches, since = {}, 0, [], None
    for t, queue, v in steps:
        held[queue] = v
        total = sum(held.values())
        peak = max(peak, total)
        if total > capacity and since is None:
            since = t
        elif total <= capacity and since is not None:
            stretches.append((since, t))
            since = None
    if since is not None:
        stretches.append((since, float("inf")))
    return peak, stretches


def watch_peak(usage, capacity=float("inf")):
    """(peak CPU, seconds the longest stretch over capacity lasted)."""
    peak, stretches = over_capacity(usage, capacity)
    return peak, max((b - a for a, b in stretches), default=0)


def unexplained(stretches, evictions):
    """Stretches over capacity that are neither changes in either order
    (shorter than TOGETHER_S) nor a preemption: Kueue admits the preempting
    job once its victims are evicted, and their quota shows as released
    when their pods stop, 0.24 s later in q3-reclaim-s2 (2026-12-21). The
    victims' pods hold their nodes until then. So a stretch up to
    MAX_STATUS_LAG_S long passes if a Workload was evicted within
    MAX_STATUS_LAG_S before it began, or while it lasted."""
    return [(a, b) for a, b in stretches
            if b - a >= TOGETHER_S and not (
                b - a <= MAX_STATUS_LAG_S and any(a - MAX_STATUS_LAG_S <= e <= b for e in evictions))]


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
    over = peaks(records, entitlements)["over_quota"]
    # By the watch's order where it has the team's own queue, as for
    # within-capacity: by whole-second timestamps a strict queue looked 48
    # CPU over that the watch never saw (q3-strict-s1, 2026-12-19). A shared
    # queue (admission fair sharing's pool) has no team figure: timestamps.
    for team, series in observed.get("usage", {}).items():
        if team in over:
            over[team] = max(v for _, v in series) - entitlements[team] if series else 0
    seen = max(over.values())
    reported = max((v for s in observed["kueue_borrowed"].values() for _, v in s), default=0)
    # Per ClusterQueue (a team's name, unless a configuration adds queues).
    queues = sorted(set(observed["usage"]) | set(observed["kueue_usage"]))
    worst = max(((u, queue) for queue in queues
                 for u in unheld(observed["usage"].get(queue, []), observed["kueue_usage"].get(queue, []))[:1]),
                key=lambda x: x[0][0], default=None)
    detail = "expect=%s peak_over_quota_cpu=%d kueue_reported_cpu=%d" % (expect["borrowing"], seen, reported)
    if worst:
        (seconds, at, value), queue = worst
        detail += " kueue_figure_off_by_s=%.2f limit=%.1f queue=%s at_s=%.1f cpu=%d" % (
            seconds, MAX_STATUS_LAG_S, queue, at, value)
    borrowed = {"some": seen > 0 and reported > 0, "none": seen <= 0 and reported == 0,
                "pool": seen > 0 and reported == 0}[expect["borrowing"]]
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


def waiting(record, at):
    """Whether the job is queued at that moment: submitted and not yet
    started, or evicted and not yet started again."""
    if record["submitted"] is None or record["submitted"] > at:
        return False
    started = [i for i in record["intervals"] if i[0] <= at]
    return not started or (started[-1][2] == "evicted" and started[-1][1] <= at)


def owed_waits(records, entitlements, tier=None):
    """[(wait in trace seconds, record)] for each job that fitted in its
    team's own quota when it was submitted: the CPU the team held, plus its
    other jobs queued by then (see waiting), plus this one, came to no more
    than the team's quota. With tier, only that tier's jobs count, held or
    queued, and entitlements is the capacity the tier is promised. Counting
    the team's queued jobs, even ones submitted at the same moment or evicted
    earlier, leaves out jobs that may rightly wait behind their own team's.
    A job that never started waits forever."""
    records = [r for r in records if tier is None or r["tier"] == tier]
    changes = {team: sorted(c for r in records if r["team"] == team for c in quota_changes(r)) for team in entitlements}
    started = {r["id"]: r["intervals"][0][0] if r["intervals"] else float("inf") for r in records}
    out = []
    for r in records:
        s, team = r["submitted"], r["team"]
        if s is None or team not in entitlements:
            continue
        held = sum(delta for t, delta in changes[team] if t <= s)
        queued = sum(cpu(q) for q in records if q is not r and q["team"] == team and waiting(q, s))
        if held + queued + cpu(r) <= entitlements[team]:
            out.append((started[r["id"]] - s, r))
    return out


def peak_held(records, team, tier):
    """Most CPU the team's jobs of that tier held at once."""
    held = peak = 0
    # At one moment, releases before admissions.
    for _, delta in sorted((c for r in records if r["team"] == team and r["tier"] == tier for c in quota_changes(r)),
                           key=lambda c: (c[0], c[1])):
        held += delta
        peak = max(peak, held)
    return peak


def on_time_checks(records, params, expect):
    """The checks that owed jobs start on time (see owed_waits). They need
    only the records, so a saved run can be judged again."""
    scale, entitlements, out = params["time_scale"], params["entitlement_cpu"], []
    if expect.get("reclaim"):
        owed = owed_waits(records, entitlements)
        late = [w for w, _ in owed if w / scale > MAX_RECLAIM_S]
        wait, worst = max(owed, key=lambda o: o[0], default=(0, {"id": "none"}))
        out.append(("policy-reclaim-on-time", not late, "owed_jobs=%d late=%d worst_s=%.1f job=%s limit=%d" % (
            len(owed), len(late), wait / scale, worst["id"], MAX_RECLAIM_S)))
    if expect.get("urgent_on_time"):
        u = expect["urgent_on_time"]
        owed = owed_waits(records, u["capacity_cpu"], u["tier"])
        late = [w for w, _ in owed if w / scale > MAX_RECLAIM_S]
        wait, worst = max(owed, key=lambda o: o[0], default=(0, {"id": "none"}))
        out.append(("policy-urgent-on-time", bool(owed) and not late,
                    "tier=%s owed_jobs=%d late=%d worst_s=%.1f job=%s limit=%d" % (
                        u["tier"], len(owed), len(late), wait / scale, worst["id"], MAX_RECLAIM_S)))
    return out


def check_run(records, params, expect, observed, spec_unchanged, observed_fully):
    """[(check name, passed, detail)] for one run.

    records carry late_s, how late the job was submitted (local clock).
    observed: per team, [(arrival time, CPU)] in real seconds on a clock that
    doesn't step, per ClusterQueue: "usage" from the Workloads, "kueue_usage" and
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
    # The records' times are whole API seconds, and Kueue may stamp an
    # admission a second before the finish that made room for it, although
    # the finish reached the API first (Q3 trial, 2026-12-18). So judge by
    # the watch's order where there is one; without Kueue there is none.
    # Under preemption Kueue may also admit a job before the watch sees its
    # victims' release (see unexplained). Pods never outnumber nodes: the
    # victims' pods hold theirs until they stop.
    if observed.get("usage"):
        held, stretches = over_capacity(observed["usage"], capacity)
    else:
        held = peak["grid"]
        stretches = [(0, float("inf"))] if held > capacity else []
    bad = unexplained(stretches, observed.get("evictions", []))
    longest = max((b - a for a, b in stretches), default=0)
    out.append(("within-capacity", not bad,
                "peak_cpu=%d peak_cpu_by_timestamps=%d capacity=%d over_capacity_s=%.3f stretches=%d unexplained=%d" % (
                    held, peak["grid"], capacity, longest, len(stretches), len(bad))))
    out.append(("policy-unchanged-during-run", spec_unchanged, ""))

    if expect["borrowing"] == "unmanaged":
        out.append(("policy-no-kueue", observed.get("workloads") == 0, "workloads=%s" % observed.get("workloads")))
    else:
        out.append(borrowing_check(records, params, expect, observed))

    evictions = sum(1 for r in records for i in r["intervals"] if i[2] == "evicted")
    reasons = sorted({why for r in records for why in r.get("evicted_by", [])})
    allowed = expect.get("eviction_reason")
    allowed = [allowed] if isinstance(allowed, str) else allowed
    right_reason = allowed is None or set(reasons) <= set(allowed)
    if expect.get("every_reason"):
        right_reason = set(reasons) == set(allowed)
    count_ok = expect["evictions"] == "any" or (evictions > 0) == (expect["evictions"] == "some")
    out.append(("policy-evictions", count_ok and right_reason,
                "expect=%s evictions=%d reasons=%s" % (expect["evictions"], evictions, ",".join(reasons) or "none")))
    out += on_time_checks(records, params, expect)
    if expect.get("tier_cap"):
        c = expect["tier_cap"]
        top = peak_held(records, c["team"], c["tier"])
        out.append(("policy-tier-cap", top <= c["cpu"], "team=%s tier=%s peak_cpu=%d cap=%d" % (
            c["team"], c["tier"], top, c["cpu"])))
    if "priorities" in expect:
        wrong = [r["id"] for r in records if r["tier"] in expect["priorities"] and r.get("priority") is not None
                 and r["priority"] != expect["priorities"][r["tier"]]]
        out.append(("policy-priorities", not wrong, "expect=%s wrong=%d%s" % (
            ",".join("%s:%s" % kv for kv in sorted(expect["priorities"].items())), len(wrong),
            " first=" + wrong[0] if wrong else "")))
    if expect.get("fair_sharing"):
        shares = observed.get("fair_share", {})
        top = max(shares.values(), default=0)
        out.append(("policy-fair-sharing", top > 0, "max_weighted_share=%s queues_reporting=%d" % (top, len(shares))))
    if expect.get("admission_fair_sharing"):
        consumed = observed.get("afs_consumed", {})
        missing = sorted(t for t in entitlements if not consumed.get(t))
        out.append(("policy-admission-fair-sharing", not missing, "consumed_cpu=%s missing=%s" % (
            ",".join("%s:%d" % (t, consumed.get(t, 0)) for t in sorted(entitlements)), ",".join(missing) or "none")))
    if expect.get("quota_binds"):
        out.append(("policy-quota-binds", peak["blocked_h"] > 0, "hours_blocked_with_room=%.2f" % peak["blocked_h"]))
    return out
