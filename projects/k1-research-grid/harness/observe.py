"""Turns Kueue Workload history into one record per job (PRD K1-31).

A Workload's conditions are overwritten when a job is evicted and admitted
again, so its final state can't say how often it ran or what was lost. This
reads every version seen by a watch. All times are the API objects' own
timestamps (whole seconds), never the time the watch delivered them.
"""

from datetime import datetime


def epoch(timestamp):
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp()


def cpus(quantity):
    """A CPU quantity as a number: 2400, "2400", "2k" and "500m" all occur."""
    text = str(quantity)
    factor = {"m": 0.001, "k": 1000}.get(text[-1])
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
        ))
    return records
