#!/usr/bin/env python3
"""Runs the real backtest sweep on the grid's one real node (PRD K1-40).

33 runs: see plan(). Each gets a directory in results/m5/ holding:
  run.txt     environment, checks, metrics and the result, as key=value lines
  pods.jsonl  every pod of the sweep, and of the job that evicts it
  jobs.json   the Jobs submitted, and what Kueue did with them
Runs that already have a passing result are skipped, so running it again
carries on. To stop after the current run, touch the file named by --help.

Deletes all Jobs in the team namespaces. Use sweep.sh, which points kubectl
at the grid cluster and nothing else.

Usage: sweep.py [--list] [--limit N] [--out DIR]
       sweep.py --recompute <run dir>
"""

import argparse
import json
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
K1_DIR = HERE.parent
sys.path.insert(0, str(K1_DIR / "harness"))
import observe  # noqa: E402
import run as harness  # noqa: E402

CLUSTER = os.environ.get("K1_CLUSTER", "billy-kube-grid")
WORKER = CLUSTER + "-worker"
IMAGE = "billy-kube/backtest:dev"
DATA = "/data/itch"                     # on the worker
LABEL = "billy-kube/backtest"
TEAMS = ("equities", "futures", "options")
QUOTA = 2                               # each team's CPUs on the real node, so 6 in all
EVICT_AT = {1: 75, 2: 90, 3: 105}       # seconds after the sweep's submission, by repeat
STOP = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "billy-kube/backtest-stop"
NEED_MB = 5000
TIMEOUT_S = 2400


def plan():
    """The 33 runs in order: {by, tasks, at_once, evict, repeat}. Two that try out
    everything come first; the rest are shuffled within each repeat (the same way
    every time), so that a slow drift of the laptop doesn't favour one of them."""
    kinds = [("setting", 18, p, False) for p in (1, 3, 6)] + [("symbol", 18, p, False) for p in (1, 3, 6)]
    kinds += [("setting", n, 6, False) for n in (72, 6)] + [("setting", n, 6, True) for n in (72, 18, 6)]
    out = []
    for repeat in (1, 2, 3):
        order = kinds[:]
        random.Random(repeat).shuffle(order)
        out += [dict(zip(("by", "tasks", "at_once", "evict"), k), repeat=repeat) for k in order]
    trial = [r for r in out if r["repeat"] == 1 and r["at_once"] == 6 and
             (r["by"], r["tasks"], r["evict"]) in (("setting", 18, True), ("symbol", 18, False))]
    return trial + [r for r in out if r not in trial]


def name(r):
    return "by-%s-%dx%d%s-r%d" % (r["by"], r["tasks"], r["at_once"], "-evicted" if r["evict"] else "", r["repeat"])


def passed(out, r):
    return any("summary result=pass" in f.read_text() for f in out.glob("*Z-%s/run.txt" % name(r)))


def job(team, title, by, tasks, at_once, completions=None):
    """An Indexed Job of backtest tasks on the real node, one CPU each."""
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": title, "namespace": team, "labels": {
            "kueue.x-k8s.io/queue-name": team, LABEL: title}},
        "spec": {
            "completionMode": "Indexed", "completions": completions or tasks, "parallelism": at_once,
            # Room for the pods of an eviction, in case they count as failures; check()
            # still fails a run in which a task failed by itself.
            "backoffLimit": 12,
            "template": {
                "metadata": {"labels": {LABEL: title}},
                "spec": {
                    "restartPolicy": "Never", "terminationGracePeriodSeconds": 5,
                    "nodeSelector": {"billy-kube/pool": "grid-real"},
                    "containers": [{
                        "name": "backtest", "image": IMAGE, "imagePullPolicy": "Never",
                        "args": ["/data", by, str(tasks)],
                        "resources": {"requests": {"cpu": "1", "memory": "512Mi"}, "limits": {"memory": "512Mi"}},
                        "volumeMounts": [{"name": "data", "mountPath": "/data", "readOnly": True}],
                    }],
                    "volumes": [{"name": "data", "hostPath": {"path": DATA, "type": "Directory"}}],
                }}}}


def queue_patch(spec):
    """Gives a ClusterQueue QUOTA real CPUs and turns on reclaim."""
    at = next(i for i, f in enumerate(spec["resourceGroups"][0]["flavors"]) if f["name"] == "real")
    base = "/spec/resourceGroups/0/flavors/%d/" % at
    return [{"op": "test", "path": base + "resources/0/name", "value": "cpu"},
            {"op": "test", "path": base + "resources/1/name", "value": "memory"},
            {"op": "replace", "path": base + "resources/0/nominalQuota", "value": str(QUOTA)},
            {"op": "replace", "path": base + "resources/1/nominalQuota", "value": "%dGi" % QUOTA},
            {"op": "replace", "path": "/spec/preemption/reclaimWithinCohort", "value": "Any"}]


class PodWatch(harness.Watch):
    """What happened to each pod, by when the watch delivered it, on the
    monotonic clock: the API's own timestamps are whole seconds. A finished
    task's own report (its termination message) is on the same clock."""

    def __init__(self, api):
        self.pods = {}
        super().__init__(api, "/api/v1/pods?labelSelector=" + LABEL)

    def see(self, pod):
        now, meta, status = time.monotonic(), pod["metadata"], pod.get("status", {})
        p = self.pods.setdefault(meta["uid"], {
            "job": meta["labels"][LABEL], "created": now, "running": None, "ended": None, "deleted": None,
            "exit": None, "node": None, "report": None,
            "task": int(meta.get("annotations", {}).get("batch.kubernetes.io/job-completion-index", -1))})
        p["node"] = pod["spec"].get("nodeName") or p["node"]
        state = ((status.get("containerStatuses") or [{}])[0]).get("state", {})
        if meta.get("deletionTimestamp") and p["deleted"] is None:
            p["deleted"] = now
        if state.get("running") and p["running"] is None:
            p["running"] = now
        end = state.get("terminated")
        if end and p["ended"] is None:
            p["ended"], p["exit"] = now, end["exitCode"]
            if end["exitCode"] == 0:
                p["report"] = json.loads(end.get("message") or "null")


class WorkloadWatch(harness.Watch):
    """For each Job: the flavors it was admitted on, and its evictions."""

    def __init__(self, api):
        self.jobs = {}
        super().__init__(api, harness.KUEUE + "/workloads")

    def see(self, w):
        owner = next((o["name"] for o in w["metadata"].get("ownerReferences", []) if o["kind"] == "Job"), None)
        j = self.jobs.setdefault(owner, {"admitted": [], "flavors": [], "evictions": [], "finished": None, "last": {}})
        now, c = time.monotonic(), observe.conditions(w)
        on = {k: v["status"] == "True" for k, v in c.items()}
        if on.get("Admitted") and not j["last"].get("Admitted"):
            j["admitted"].append(now)
            for a in w["status"]["admission"]["podSetAssignments"]:
                j["flavors"].append(a["flavors"]["cpu"])
        if on.get("Evicted") and not j["last"].get("Evicted"):
            j["evictions"].append([now, c["Preempted"]["reason"] if on.get("Preempted") else c["Evicted"]["reason"]])
        if on.get("Finished") and not j["finished"]:
            j["finished"] = now
        j["last"] = on


def most_at_once(pods):
    """The most containers seen running together."""
    steps = [(p["running"], 1) for p in pods if p["running"]]
    steps += [(min(t for t in (p["ended"], p["deleted"]) if t), -1) for p in pods if p["running"] and (p["ended"] or p["deleted"])]
    now = most = 0
    for _, change in sorted(steps):     # at the same instant, an end comes first
        now += change
        most = max(most, now)
    return most


def figures(r, pods, jobs, submitted):
    """The run's metrics, from its pods and Workloads."""
    sweep = [p for p in pods if p["job"] == "sweep"]
    good = [p for p in sweep if p["exit"] == 0 and p["report"]]
    times = sorted(p["report"]["ended"] - p["report"]["began"] for p in good)
    starts = sorted(p["report"]["began"] - p["created"] for p in good)
    ran = [p["task"] for p in good]
    middle = lambda v: (v[(len(v) - 1) // 2] + v[len(v) // 2]) / 2
    out = {
        "sweep_s": max(p["report"]["ended"] for p in good) - submitted["sweep"],
        "task_mean_s": sum(times) / len(times), "task_median_s": middle(times), "task_max_s": times[-1],
        "task_cpu_s": sum(p["report"]["cpu_s"] for p in good),
        "load_mean_s": sum(p["report"]["load_s"] for p in good) / len(good),
        "start_median_s": middle(starts), "start_max_s": starts[-1],
        "finished_again": len(ran) - len(set(ran)),
    }
    if r["evict"] and jobs.get("sweep", {}).get("evictions"):
        at = jobs["sweep"]["evictions"][0][0]
        spent = lost = 0.0
        stopped = []
        for p in sweep:
            if p["created"] < at:
                ok = p["exit"] == 0
                # A task that finished just before the eviction can be run again: its first run was lost too.
                redone = ok and any(q["task"] == p["task"] and q["created"] >= at for q in sweep)
                held = min(at, p["report"]["ended"] if ok and p["report"] else at) - p["created"]
                spent, lost = spent + held, lost + (0 if ok and not redone else held)
                if not ok:
                    stopped.append((p["ended"] or p["deleted"] or at) - at)
        back = [p["created"] for p in sweep if p["created"] >= at]
        out.update(evicted_at_s=at - submitted["sweep"], pods_lost=len(stopped), spent_pod_s=spent, lost_pod_s=lost,
                   lost_share=lost / spent, last_stop_s=max(stopped, default=0.0),
                   resumed_after_s=min(back) - at if back else -1.0)
    return out


def check(r, pods, jobs, want, complete, unchanged):
    """[(name, passed, detail)]: did the run do what it was meant to?"""
    sweep = [p for p in pods if p["job"] == "sweep"]
    first = {}
    for p in sweep:
        if p["exit"] == 0 and p["report"]:
            first.setdefault(p["task"], p["report"])
    total, passes = sum(x["sum"] for x in first.values()), sum(x["passes"] for x in first.values())
    failed = [p["task"] for p in pods if p["exit"] not in (0, None) and not p["deleted"]]
    nodes = {p["node"] for p in pods if p["running"]}
    flavors = {f for j in jobs.values() for f in j["flavors"]}
    reasons = [why for _, why in jobs.get("sweep", {}).get("evictions", [])]
    others = [n for n, j in jobs.items() if n != "sweep" and j["evictions"]]
    most = most_at_once(sweep)
    return [
        ("observation-complete", complete, ""),
        ("all-tasks-finished", len(first) == r["tasks"], "finished=%d/%d" % (len(first), r["tasks"])),
        ("same-results", (total, passes) == (want["sum"], want["passes"]), "sum=%d passes=%d" % (total, passes)),
        ("no-task-failed", not failed, "failed=%d" % len(failed)),
        ("on-the-real-node", nodes == {WORKER} and flavors == {"real"},
         "nodes=%s flavors=%s" % (",".join(sorted(map(str, nodes))), ",".join(sorted(flavors)))),
        ("tasks-at-once", most == r["at_once"], "most=%d expect=%d" % (most, r["at_once"])),
        ("policy-evictions", reasons == (["InCohortReclamation"] if r["evict"] else []) and not others,
         "expect=%d evictions=%d reasons=%s" % (r["evict"], len(reasons), ",".join(reasons) or "none")),
        ("policy-unchanged-during-run", unchanged, ""),
    ]


def data_sums():
    """{symbol: sha256} of the files on the worker."""
    text = subprocess.run(["docker", "exec", WORKER, "sh", "-c", "cd %s && sha256sum *.itch" % DATA],
                          check=True, capture_output=True, text=True).stdout
    return {line.split()[1][:-len(".itch")]: line.split()[0] for line in text.splitlines()}


def ready():
    """Reasons not to start: another cluster, or too little memory."""
    names = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], check=True, capture_output=True, text=True)
    others = [n for n in names.stdout.split() if not n.startswith(CLUSTER + "-")]
    free = next(int(x.split()[1]) // 1024 for x in open("/proc/meminfo") if x.startswith("MemAvailable"))
    out = ["other containers are running: " + ", ".join(others)] if others else []
    return out + (["only %d MB of memory is available, %d needed" % (free, NEED_MB)] if free < NEED_MB else [])


def observe_run(api, r):
    """Submit the sweep, and in an eviction run the job that takes futures' quota back."""
    pods, loads = PodWatch(api), WorkloadWatch(api)
    if pods.pods or loads.jobs:
        raise RuntimeError("old pods or Workloads are still there")
    todo = [(0, job("equities", "sweep", r["by"], r["tasks"], r["at_once"]))]
    if r["evict"]:
        todo.append((EVICT_AT[r["repeat"]], job("futures", "reclaim", "setting", 18, 2, completions=2)))
    start, submitted = time.monotonic(), {}
    for after, manifest in todo:
        time.sleep(max(0, start + after - time.monotonic()))
        meta = manifest["metadata"]
        submitted[meta["name"]] = time.monotonic()
        api.call("POST", "/apis/batch/v1/namespaces/%s/jobs" % meta["namespace"], manifest)
    while time.monotonic() < start + TIMEOUT_S and pods.is_alive() and loads.is_alive():
        if all(loads.jobs.get(n, {}).get("finished") for n in submitted):
            break
        time.sleep(0.5)
    time.sleep(2)                       # the last status updates
    for w in (pods, loads):
        w.stop()
        w.join(30)
    return list(pods.pods.values()), loads.jobs, submitted, pods.complete and loads.complete


def lines_for(r, pods, jobs, submitted, want, complete, unchanged):
    results = check(r, pods, jobs, want, complete, unchanged)
    out = ["check name=%s result=%s%s" % (n, "pass" if ok else "fail", detail and " " + detail) for n, ok, detail in results]
    if dict((n, ok) for n, ok, _ in results)["all-tasks-finished"]:
        out.append(harness.kv_line("metric", dict(name="sweep", **figures(r, pods, jobs, submitted))))
    return out + ["summary result=%s" % ("pass" if all(ok for _, ok, _ in results) else "fail")]


def run_one(api, r, want, out_root):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = out_root / ("%s-%s" % (stamp, name(r)))
    env = subprocess.run([str(harness.REPO / "scripts/env-record.sh"), "k1-backtest-" + name(r)],
                         check=True, capture_output=True, text=True, cwd=harness.REPO).stdout.strip()
    image = subprocess.run(["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"],
                           check=True, capture_output=True, text=True).stdout.strip()
    harness.log(out.name)
    harness.clean(TEAMS)
    specs = harness.queue_specs(api)
    pods, jobs, submitted, complete = observe_run(api, r)
    body = lines_for(r, pods, jobs, submitted, want, complete, harness.queue_specs(api) == specs)
    out.mkdir(parents=True)
    head = [env, harness.kv_line("run", dict(r, name=name(r), image=image, data=want["data"], until_ns=want["until_ns"]))]
    (out / "run.txt").write_text("\n".join(head + body) + "\n")
    (out / "pods.jsonl").write_text("".join(json.dumps(p) + "\n" for p in pods))
    for j in jobs.values():
        j.pop("last", None)
    (out / "jobs.json").write_text(json.dumps(dict(run=r, submitted=submitted, jobs=jobs, want=want)) + "\n")
    print("\n".join([name(r)] + body), flush=True)
    return body[-1].endswith("pass")


def recompute(folder):
    saved = json.loads((folder / "jobs.json").read_text())
    pods = [json.loads(x) for x in (folder / "pods.jsonl").read_text().splitlines()]
    print("\n".join(lines_for(saved["run"], pods, saved["jobs"], saved["submitted"], saved["want"], True, True)))


def main():
    p = argparse.ArgumentParser(epilog="stop file: %s" % STOP)
    p.add_argument("--list", action="store_true", help="show the runs still to do")
    p.add_argument("--limit", type=int, default=99, help="do at most this many runs")
    p.add_argument("--out", type=Path, default=K1_DIR / "results/m5")
    p.add_argument("--recompute", type=Path, metavar="RUN_DIR")
    a = p.parse_args()
    if a.recompute:
        return recompute(a.recompute)
    todo = [r for r in plan() if not passed(a.out, r)]
    if a.list:
        return print("\n".join(map(name, todo)))
    if not harness.kubectl("config", "current-context").strip().endswith("-grid"):
        sys.exit("refusing to run: kubectl doesn't point at a grid cluster (use sweep.sh)")
    want = json.loads((HERE / "expected.json").read_text())
    if data_sums() != want["files"]:
        sys.exit("the data on %s isn't what expected.json lists (run prepare.sh)" % WORKER)
    if ready():
        sys.exit("not starting: " + "; ".join(ready()))
    api = harness.Api()
    try:
        harness.set_kueue({})
        harness.remove_extras()
        queues = ["apply", "--server-side", "--force-conflicts", "-f", str(K1_DIR / "manifests/cluster-queues.yaml")]
        harness.kubectl(*queues)
        for team, spec in harness.queue_specs(api).items():
            if team in TEAMS:
                harness.kubectl("patch", "clusterqueue", team, "--type=json", "-p", json.dumps(queue_patch(spec)))
        for r in todo[:a.limit]:
            if STOP.exists():
                harness.log("stop file found, stopping between runs")
                break
            if ready():
                sys.exit("stopping between runs: " + "; ".join(ready()))
            # A failed run stops everything: with real work, the next would likely fail too.
            if not run_one(api, r, want, a.out):
                sys.exit("%s failed its checks, stopping" % name(r))
        harness.clean(TEAMS)
        harness.kubectl(*queues)
    finally:
        api.close()
    left = [name(r) for r in plan() if not passed(a.out, r)]
    print("still to do: %d %s" % (len(left), " ".join(left)))


if __name__ == "__main__":
    main()
