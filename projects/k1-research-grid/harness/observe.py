"""Turns Kueue Workload history into one record per job (PRD K1-31).

A Workload's conditions are overwritten when a job is evicted and admitted
again, so its final state can't say how often it ran or what was lost. This
reads every version seen by a watch. All times are the API objects' own
timestamps (whole seconds), never the time the watch delivered them.
"""

from datetime import datetime


# The field manager Kueue writes reclaimablePods with. The field has no
# timestamp of its own; the API server records when this manager last wrote.
RECLAIM_MANAGER = "kueue-reclaimable-pods"


def epoch(timestamp):
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp()


def cpus(quantity):
    """A CPU quantity as a number: 2400, "2400", "2k" and "500m" all occur,
    and admission fair sharing's decayed usage comes in nano-units ("4362310002n")."""
    text = str(quantity)
    factor = {"n": 1e-9, "u": 1e-6, "m": 0.001, "k": 1000}.get(text[-1])
    return float(text[:-1]) * factor if factor else float(text)


def conditions(workload):
    return {c["type"]: c for c in workload.get("status", {}).get("conditions", [])}


def run_intervals(versions):
    """[[start, end, outcome]]: each time the job held quota, in epoch seconds.

    outcome is "finished", "evicted", or "running" (end None) when the history
    stops before the interval does.
    """
    intervals, start = [], None
    for workload in versions:
        c = conditions(workload)
        admitted, finished = c.get("Admitted"), c.get("Finished")
        if start is None and admitted and admitted["status"] == "True" and not (intervals and intervals[-1][2] == "finished"):
            start = epoch(admitted["lastTransitionTime"])
        if start is None:
            continue
        if finished and finished["status"] == "True":
            intervals.append([start, epoch(finished["lastTransitionTime"]), "finished"])
            start = None
        elif admitted and admitted["status"] == "False":
            intervals.append([start, epoch(admitted["lastTransitionTime"]), "evicted"])
            start = None
    if start is not None:
        intervals.append([start, None, "running"])
    return intervals


def releases(versions):
    """[(time, pods)]: the running total of pods whose quota Kueue gave back early.

    Kueue frees a pod's quota when that pod completes, and may hand it to the
    next job seconds before the last pod completes and the job is Finished.
    """
    out = []
    for workload in versions:
        pods = sum(p["count"] for p in workload.get("status", {}).get("reclaimablePods") or [])
        if pods and (not out or pods != out[-1][1]):
            out.append((next(epoch(m["time"]) for m in workload["metadata"]["managedFields"]
                             if m["manager"] == RECLAIM_MANAGER), pods))
    return out


def eviction_reasons(versions):
    """Why the job was evicted, once per eviction: the reason on Kueue's
    Preempted condition (e.g. InCohortReclamation), or else on Evicted."""
    out, seen = [], set()
    for workload in versions:
        c = conditions(workload)
        evicted = c.get("Evicted")
        if evicted and evicted["status"] == "True" and evicted["lastTransitionTime"] not in seen:
            seen.add(evicted["lastTransitionTime"])
            preempted = c.get("Preempted")
            out.append(preempted["reason"] if preempted and preempted["status"] == "True" else evicted["reason"])
    return out


def held_pods(workload):
    """How many pods' quota a Workload version holds, as Kueue counts it:
    reserved and not finished, less the pods that have already completed."""
    c = conditions(workload)
    if c.get("QuotaReserved", {}).get("status") != "True" or c.get("Finished", {}).get("status") == "True":
        return 0
    return workload["pods"] - sum(p["count"] for p in workload["status"].get("reclaimablePods") or [])


def usage_timeline(arrivals, cpu_per_pod):
    """{ClusterQueue: [(time, CPU held)]}, a step for each change, in arrival
    order. A Workload counts against the ClusterQueue that admitted it
    (its "queue"); versions without one count against the team's name,
    which is its ClusterQueue's unless the configuration adds others.

    arrivals: Workload versions in the order the watch delivered them, each
    with "at" (arrival time), "uid", "team", "pods" and maybe "queue". The
    watch delivers them in the order the API server stored them, so unlike
    the API's whole-second timestamps this can order changes within a second.
    """
    held, where, used, out = {}, {}, {}, {}
    for v in arrivals:
        cpu = held_pods(v) * cpu_per_pod
        change = cpu - held.get(v["uid"], 0)
        if change:
            # Released where it was held: an evicted Workload loses its admission.
            key = where.get(v["uid"]) or v.get("queue") or v["team"]
            where[v["uid"]] = key if cpu else None
            held[v["uid"]] = cpu
            used[key] = used.get(key, 0) + change
            out.setdefault(key, []).append((v["at"], used[key]))
    return out


def eviction_times(arrivals):
    """Arrival times at which a Workload was first seen Evicted, in the
    watch's order. Kueue admits a preempting job once its victims are
    evicted; their quota shows as released only when their pods stop."""
    out, evicted = [], set()
    for v in arrivals:
        now = conditions(v).get("Evicted", {}).get("status") == "True"
        if now and v["uid"] not in evicted:
            out.append(v["at"])
        (evicted.add if now else evicted.discard)(v["uid"])
    return out


def job_records(trace_jobs, created, history, t0, scale):
    """One record per trace job, with times in trace seconds from the run's start.

    created: {job id: (uid, creationTimestamp)}; history: {job uid: [workload, ...]}.
    """
    def trace_time(t):
        return None if t is None else round((t - t0) * scale, 1)

    records = []
    for job in trace_jobs:
        uid, timestamp = created.get(job["id"], (None, None))
        records.append(dict(
            job,
            submitted=trace_time(epoch(timestamp)) if timestamp else None,
            intervals=[[trace_time(a), trace_time(b), outcome] for a, b, outcome in run_intervals(history.get(uid, []))],
            released=[[trace_time(t), pods] for t, pods in releases(history.get(uid, []))],
            evicted_by=eviction_reasons(history.get(uid, [])),
            priority=(history[uid][-1].get("spec", {}).get("priority") or 0) if history.get(uid) else None,
        ))
    return records


def pod_records(trace_jobs, created, spans, t0, scale):
    """Records for a run without Kueue, from each job's pods.

    The default scheduler places pods one by one, so a job may run some pods
    while the rest wait. Each pod holds its node from start to completion
    ("pod_spans"); the job starts when its last pod starts, and finishes
    when its last pod completes (one interval, as if admitted then).

    spans: {job id: {pod uid: (start, end)}}, API timestamps, end None while running.
    """
    def trace_time(t):
        return None if t is None else round((t - t0) * scale, 1)

    records = []
    for job in trace_jobs:
        _, timestamp = created.get(job["id"], (None, None))
        pods = sorted([trace_time(epoch(a)), trace_time(epoch(b)) if b else None]
                      for a, b in spans.get(job["id"], {}).values())
        intervals = []
        if len(pods) >= job["nodes"]:
            start = max(a for a, _ in pods)
            ends = [b for _, b in pods]
            done = None not in ends
            intervals = [[start, max(ends) if done else None, "finished" if done else "running"]]
        records.append(dict(
            job,
            submitted=trace_time(epoch(timestamp)) if timestamp else None,
            intervals=intervals, released=[], evicted_by=[], priority=None,
            pod_spans=pods,
        ))
    return records
