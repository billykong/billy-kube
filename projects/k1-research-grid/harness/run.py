#!/usr/bin/env python3
"""Runs a trace on the K1 grid under one or more queue configurations.

For each seed, each configuration replays the same trace, one after another.
Each run gets a directory in results/m2/ holding:
  run.txt      environment, checks, metrics and the result, as key=value lines
  trace.jsonl  the parameters, seed and jobs that were submitted
  jobs.jsonl   what happened to each job; the metrics can be recomputed from it
  timeline.json  CPU each team held by arrival time, from the Workloads and
               from Kueue's ClusterQueue status, and any wall-clock steps
A run whose checks fail is kept, marked fail, and left out by compare.py.

Deletes all Jobs in the team namespaces. Use harness/run.sh, which points
kubectl at the grid cluster and nothing else.

Usage: run.py [--trace traces/q1.json] [--configs strict,borrow] [--seeds 1,2,3]
       run.py --recompute <run dir>     (prints metrics from saved jobs.jsonl)
"""

import argparse
import http.client
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import checks
import metrics
import observe
import tracegen

HERE = Path(__file__).resolve().parent
K1_DIR = HERE.parent
REPO = K1_DIR.parent.parent
KUEUE = "/apis/kueue.x-k8s.io/v1beta2"
JOB_LABEL = "billy-kube/trace-job"
SIM_TOLERATION = {"key": "kwok.x-k8s.io/node", "operator": "Equal", "value": "fake", "effect": "NoSchedule"}


def log(message):
    print(datetime.now(timezone.utc).strftime("%H:%M:%S"), message, file=sys.stderr, flush=True)


def kubectl(*args, **kw):
    return subprocess.run(["kubectl", *args], check=True, capture_output=True, text=True, **kw).stdout


class Api:
    """Kubernetes API through `kubectl proxy` on a private unix socket.

    One process per request would cost more CPU than the grid being measured.
    """

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = self.dir.name + "/api.sock"
        self.proxy = subprocess.Popen(["kubectl", "proxy", "--unix-socket", self.path], stdout=subprocess.DEVNULL)
        for _ in range(50):
            if Path(self.path).exists():
                return
            time.sleep(0.1)
        raise RuntimeError("kubectl proxy did not start")

    def close(self):
        self.proxy.terminate()
        self.proxy.wait()
        self.dir.cleanup()

    def open(self, method, path, body=None, timeout=60):
        conn = http.client.HTTPConnection("localhost", timeout=timeout)
        conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.sock.settimeout(timeout)
        conn.sock.connect(self.path)
        conn.request(method, path, body and json.dumps(body), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status >= 300:
            raise RuntimeError("%s %s: %d %s" % (method, path, response.status, response.read(500)))
        return conn, response

    def call(self, method, path, body=None):
        conn, response = self.open(method, path, body)
        try:
            return json.load(response)
        finally:
            conn.close()


class Watch(threading.Thread):
    """Calls see(object) for every version of every object of one kind, in
    order: first those that exist, then each change, until stop()."""

    def __init__(self, api, path):
        super().__init__(daemon=True)
        listed = api.call("GET", path)
        for item in listed["items"]:
            self.see(item)
        self.conn, self.response = api.open(
            "GET", "%s%swatch=1&timeoutSeconds=14400&resourceVersion=%s" % (
                path, "&" if "?" in path else "?", listed["metadata"]["resourceVersion"]),
            timeout=14400)
        self.socket = self.conn.sock
        self.stopping, self.complete = False, True
        self.start()

    def run(self):
        try:
            for line in self.response:
                event = json.loads(line)
                if event["type"] == "ERROR":
                    break
                self.see(event["object"])
        except (OSError, ValueError, AttributeError):
            pass  # closed, by stop() or by the server
        if not self.stopping:
            self.complete = False
            log("a watch ended early; this run will fail its checks")

    def stop(self):
        self.stopping = True
        self.socket.shutdown(socket.SHUT_RDWR)  # wakes the blocked read


class WorkloadWatch(Watch):
    """Keeps every version of every Workload, in order, by Job UID."""

    def __init__(self, api):
        self.history, self.finished, self.arrivals = {}, set(), []
        super().__init__(api, KUEUE + "/workloads")
        if self.history:
            self.stop()
            raise RuntimeError("%d Workloads exist before the run" % len(self.history))

    def see(self, workload):
        meta, status = workload["metadata"], workload.get("status", {})
        uid = meta.get("labels", {}).get("kueue.x-k8s.io/job-uid")
        # Only what observe.py reads; the rest is bulk.
        version = {
            "at": time.monotonic(), "uid": uid, "team": meta["namespace"],
            "pods": sum(p["count"] for p in workload.get("spec", {}).get("podSets", [])),
            "spec": {"priority": workload.get("spec", {}).get("priority")},
            "queue": (status.get("admission") or {}).get("clusterQueue"),
            "metadata": {"managedFields": [{"manager": m["manager"], "time": m["time"]}
                                           for m in meta.get("managedFields", [])
                                           if m["manager"] == observe.RECLAIM_MANAGER]},
            "status": {k: status.get(k) or [] for k in ("conditions", "reclaimablePods")},
        }
        self.history.setdefault(uid, []).append(version)
        self.arrivals.append(version)
        if observe.conditions(version).get("Finished", {}).get("status") == "True":
            self.finished.add(uid)


def queue_team(cq):
    """Whose quota a ClusterQueue holds: its billy-kube/team label, else its name."""
    return cq["metadata"].get("labels", {}).get("billy-kube/team", cq["metadata"]["name"])


class QueueWatch(Watch):
    """CPU on sim-cpu in the status of each of the teams' ClusterQueues, as
    {ClusterQueue: [(arrival time, CPU)]}: "usage" (all it holds) and
    "borrowed" (the part over its quota). Kept per ClusterQueue, not per team:
    Kueue writes each one's status on its own, so a sum of two can be a
    figure that was never true. A watch, not a poll, so nothing is missed.
    Also the highest weighted share Kueue reported for each, when fair
    sharing is on ("fair_share").
    """

    def __init__(self, api, teams):
        self.teams = set(teams) | {"all"}
        self.series = {"usage": {}, "borrowed": {}}
        self.fair_share = {}
        super().__init__(api, KUEUE + "/clusterqueues")

    def see(self, cq):
        if queue_team(cq) not in self.teams:
            return
        name = cq["metadata"]["name"]
        share = (cq.get("status", {}).get("fairSharing") or {}).get("weightedShare")
        if share is not None:
            self.fair_share[name] = max(self.fair_share.get(name, 0), share)
        cpu = [res for flavor in cq.get("status", {}).get("flavorsReservation", []) if flavor["name"] == "sim-cpu"
               for res in flavor["resources"] if res["name"] == "cpu"]
        for kind, field in (("usage", "total"), ("borrowed", "borrowed")):
            value = sum(observe.cpus(res.get(field, "0")) for res in cpu)
            series = self.series[kind].setdefault(name, [])
            if not series or series[-1][1] != value:
                series.append((time.monotonic(), value))


class LocalQueueWatch(Watch):
    """The most CPU usage Kueue reported for each team's LocalQueues under
    admission fair sharing (status.fairSharing.admissionFairSharingStatus),
    as {namespace: CPU}. Nothing is reported when it is off."""

    def __init__(self, api):
        self.consumed = {}
        super().__init__(api, KUEUE + "/localqueues")

    def see(self, lq):
        afs = (lq.get("status", {}).get("fairSharing") or {}).get("admissionFairSharingStatus") or {}
        used = afs.get("consumedResources", {}).get("cpu")
        if used is not None:
            ns = lq["metadata"]["namespace"]
            self.consumed[ns] = max(self.consumed.get(ns, 0), observe.cpus(used))


class PodWatch(Watch):
    """For runs without Kueue: when each pod of each trace job started and
    completed, from KWOK's container status, as {job id: {pod uid: (start,
    end)}} (API timestamps; end None while running). sizes: {job id: pods}.

    A pod's first finish is kept. KWOK now and then writes a second, later
    finishedAt to a pod that has already completed, one run time after the
    first: three pods in m3-q3, each overlapping the pod the scheduler had
    put on its freed node (2026-12-19). Later finishes go to "rewritten"."""

    def __init__(self, api, sizes):
        self.sizes, self.spans, self.finished, self.rewritten = sizes, {}, set(), []
        super().__init__(api, "/api/v1/pods?labelSelector=" + JOB_LABEL)
        if self.spans:
            self.stop()
            raise RuntimeError("%d trace jobs have pods before the run" % len(self.spans))

    def see(self, pod):
        job = pod["metadata"]["labels"][JOB_LABEL]
        state = ((pod.get("status", {}).get("containerStatuses") or [{}])[0]).get("state", {})
        start = (state.get("running") or state.get("terminated") or {}).get("startedAt")
        end = (state.get("terminated") or {}).get("finishedAt")
        spans = self.spans.setdefault(job, {})
        uid = pod["metadata"]["uid"]
        first = spans.get(uid, (None, None))[1]
        if first and end != first:
            self.rewritten.append((job, uid, first, end))
        elif start:
            spans[uid] = (start, end)
        if sum(1 for _, e in spans.values() if e) >= self.sizes.get(job, float("inf")):
            self.finished.add(job)


class ClockWatch(threading.Thread):
    """Sizes of the wall-clock steps during a run, in seconds (WSL2 steps its
    clock to keep it in line with Windows). Measured against a clock that
    doesn't step."""

    def __init__(self):
        super().__init__(daemon=True)
        self.steps, self.done = [], threading.Event()
        self.start()

    def run(self):
        last = time.time() - time.monotonic()
        while not self.done.wait(0.1):
            offset = time.time() - time.monotonic()
            if abs(offset - last) > 0.05:
                self.steps.append(round(offset - last, 3))
            last = offset


def queue_specs(api):
    return {cq["metadata"]["name"]: cq["spec"] for cq in api.call("GET", KUEUE + "/clusterqueues")["items"]}


KUEUE_CONFIG = K1_DIR / "manifests/kueue-config.yaml"


def kueue_settings(config, params):
    """What a configuration adds to Kueue's own configuration. Admission fair
    sharing's times are given in trace time and run in Kueue's real time."""
    extra = dict(config.get("kueue_config", {}))
    afs = config.get("admission_fair_sharing")
    if afs:
        scale = params["time_scale"]
        extra["admissionFairSharing"] = {
            "usageHalfLifeTime": "%ds" % round(afs["half_life_trace_h"] * 3600 / scale),
            "usageSamplingInterval": "%ds" % round(afs["sampling_trace_min"] * 60 / scale)}
    return extra


def kueue_manifest(extra):
    """manifests/kueue-config.yaml with the extra settings added to the
    Configuration (a block in the ConfigMap, indented 4), as (manifest, the
    Configuration's text)."""
    text = KUEUE_CONFIG.read_text().rstrip("\n")
    text += "".join("\n    %s: %s" % (k, json.dumps(v)) for k, v in sorted(extra.items())) + "\n"
    block = text.split("controller_manager_config.yaml: |\n", 1)[1]
    return text, "".join(line[4:] + "\n" for line in block.splitlines())


def live_kueue():
    """(the Configuration Kueue's ConfigMap holds, the running controller pods' UIDs)."""
    cm = json.loads(kubectl("-n", "kueue-system", "get", "configmap", "kueue-manager-config", "-o", "json"))
    pods = kubectl("-n", "kueue-system", "get", "pods", "-l", "control-plane=controller-manager",
                   "--field-selector=status.phase=Running", "-o", "jsonpath={.items[*].metadata.uid}")
    return cm["data"]["controller_manager_config.yaml"], pods.split()


def wait_for_kueue(timeout_s=300):
    """Until Kueue's webhook answers: a server-side dry run of the queues succeeds."""
    for _ in range(timeout_s // 5):
        try:
            kubectl("apply", "--server-side", "--force-conflicts", "--dry-run=server",
                    "-f", str(K1_DIR / "manifests/cluster-queues.yaml"))
            return
        except subprocess.CalledProcessError:
            time.sleep(5)
    raise RuntimeError("Kueue's webhook did not come back")


def set_kueue(extra):
    """Give Kueue the configuration with these settings, restarting it if
    that changes anything. Fair sharing is global to Kueue, so this is how a
    configuration turns it on and the next one turns it off. Returns the
    Configuration's text, to check against at the end of the run."""
    manifest, want = kueue_manifest(extra)
    if live_kueue()[0] != want:
        kubectl("apply", "--server-side", "--force-conflicts", "-f", "-", input=manifest)
        kubectl("-n", "kueue-system", "rollout", "restart", "deploy/kueue-controller-manager")
        kubectl("-n", "kueue-system", "rollout", "status", "deploy/kueue-controller-manager", "--timeout=300s")
        wait_for_kueue()
    return want


def remove_extras():
    """Delete queues an earlier configuration added (label billy-kube/experiment)."""
    kubectl("delete", "localqueues,clusterqueues", "-A", "-l", "billy-kube/experiment=true", "--wait=true")


def configure(api, config, entitlements):
    """Reset the queues to M1's, apply the configuration's patches and extra
    queues (patched by "queue_patch"), and return the specs. A team's sim-cpu quota, over all its
    ClusterQueues, must still be what the trace assumes."""
    remove_extras()
    kubectl("apply", "--server-side", "--force-conflicts", "-f", str(K1_DIR / "manifests/cluster-queues.yaml"))
    for team in entitlements:
        for patch in (config["patch"], config.get("team_patch", {}).get(team)):
            if patch:
                kubectl("patch", "clusterqueue", team, "--type=json", "-p", json.dumps(patch))
    for path in config.get("extra_manifests", []):
        kubectl("apply", "--server-side", "-f", str(K1_DIR / path))
    for queue, patch in config.get("queue_patch", {}).items():
        kubectl("patch", "clusterqueue", queue, "--type=json", "-p", json.dumps(patch))
    cqs = api.call("GET", KUEUE + "/clusterqueues")["items"]
    for team, cpu in entitlements.items():
        nominal = sum(observe.cpus(r["nominalQuota"]) for cq in cqs if queue_team(cq) == team
                      for f in cq["spec"]["resourceGroups"][0]["flavors"] if f["name"] == "sim-cpu"
                      for r in f["resources"] if r["name"] == "cpu")
        if nominal != cpu:
            raise RuntimeError("%s: the trace assumes %d CPU, the cluster's quota is %s" % (team, cpu, nominal))
    return queue_specs(api)


def clean(teams):
    """Delete every Job in the team namespaces and their no-Kueue twins."""
    kubectl("apply", "--server-side", "-f", str(K1_DIR / "manifests/no-kueue.yaml"))
    namespaces = list(teams) + ["no-kueue-" + t for t in teams]
    for ns in namespaces:
        kubectl("-n", ns, "delete", "jobs", "--all", "--wait=true")
    for _ in range(90):
        if not any(kubectl("-n", ns, "get", "pods,workloads", "-o", "name").strip() for ns in namespaces):
            return
        time.sleep(1)
    raise RuntimeError("old pods or Workloads are still there")


def job_manifest(job, scale, config=None):
    """The Job for a trace job. The configuration may send a tier to another
    LocalQueue ("queues") and give it a priority class ("priority_classes").
    Without a queue ("no_queue"), the Job goes to a namespace Kueue doesn't
    manage ("namespace_prefix" + team), and its pods carry the trace job's
    id, so the harness can follow them."""
    cpu, config = tracegen.CPU_PER_NODE, config or {}
    labels = {JOB_LABEL: job["id"], "billy-kube/tier": job["tier"]}
    if not config.get("no_queue"):
        labels["kueue.x-k8s.io/queue-name"] = config.get("queues", {}).get(job["tier"], job["team"])
    if job["tier"] in config.get("priority_classes", {}):
        labels["kueue.x-k8s.io/priority-class"] = config["priority_classes"][job["tier"]]
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": job["id"], "namespace": config.get("namespace_prefix", "") + job["team"],
                     "labels": labels},
        "spec": {
            "parallelism": job["nodes"], "completions": job["nodes"],
            "template": {
                "metadata": {"annotations": {"pod-complete.stage.kwok.x-k8s.io/delay": "%ds" % (job["runtime_s"] // scale)},
                             "labels": {JOB_LABEL: job["id"]} if config.get("no_queue") else {}},
                "spec": {
                    "restartPolicy": "Never",
                    # Keeps CPU jobs off the GPU nodes, so capacity is exactly the CPU quota.
                    "nodeSelector": {"billy-kube/node-type": "cpu"},
                    # Kueue adds the sim-cpu flavor's toleration on admission
                    # (manifests/flavors.yaml); without Kueue the Job carries it.
                    **({"tolerations": [SIM_TOLERATION]} if config.get("no_queue") else {}),
                    "containers": [{"name": "sim", "image": "sim", "resources": {
                        "requests": {"cpu": str(cpu), "memory": "%dGi" % (cpu * 2)}}}],
                },
            },
        },
    }


def replay(api, jobs, params, config):
    """Submit the jobs on schedule, wait for them, return what was observed."""
    teams, scale = params["entitlement_cpu"], params["time_scale"]
    watch, queues, clock = WorkloadWatch(api), QueueWatch(api, teams), ClockWatch()
    lqs = LocalQueueWatch(api)
    pods = PodWatch(api, {j["id"]: j["nodes"] for j in jobs}) if config.get("no_queue") else None
    done = pods.finished if pods else watch.finished
    created, late, errors = {}, {}, []

    def submit(job):
        try:
            manifest = job_manifest(job, scale, config)
            got = api.call("POST", "/apis/batch/v1/namespaces/%s/jobs" % manifest["metadata"]["namespace"], manifest)
            late[job["id"]] = round(time.monotonic() - (m0 + job["t"] / scale), 3)
            created[job["id"]] = (got["metadata"]["uid"], got["metadata"]["creationTimestamp"])
        except Exception as e:  # reported below; the job then counts as missing
            errors.append("%s: %s" % (job["id"], e))

    t0 = int(time.time()) + 3  # a whole second, like the API's timestamps
    m0 = time.monotonic() + (t0 - time.time())  # the same moment on a clock that doesn't step
    with ThreadPoolExecutor(16) as pool:
        # On schedule whatever the grid is doing: waiting for it to catch up
        # would hide the very queueing this measures.
        for job in jobs:
            time.sleep(max(0, m0 + job["t"] / scale - time.monotonic()))
            pool.submit(submit, job)
    for e in errors[:5]:
        log("submit failed: %s" % e)
    deadline = m0 + 4 * params["hours"] * 3600 / scale
    watches = [w for w in (watch, queues, lqs, pods) if w]
    while len(done) < len(created) and all(w.is_alive() for w in watches) and time.monotonic() < deadline:
        time.sleep(1)
    time.sleep(3)  # the last status updates
    for w in watches:
        w.stop()
        w.join(30)
    clock.done.set()

    def since_m0(series):
        return {team: [(round(t - m0, 3), v) for t, v in steps] for team, steps in series.items()}
    observed = {
        "usage": since_m0(observe.usage_timeline(watch.arrivals, tracegen.CPU_PER_NODE)),
        "evictions": [round(t - m0, 3) for t in observe.eviction_times(watch.arrivals)],
        "kueue_usage": since_m0(queues.series["usage"]),
        "kueue_borrowed": since_m0(queues.series["borrowed"]),
        "clock_steps": clock.steps,
        "workloads": len(watch.history),
        "fair_share": queues.fair_share,
        "afs_consumed": lqs.consumed,
    }
    if pods:
        observed["pod_end_rewrites"] = pods.rewritten
        records = observe.pod_records(jobs, created, pods.spans, t0, scale)
    else:
        records = observe.job_records(jobs, created, watch.history, t0, scale)
    for r in records:
        r["late_s"] = late.get(r["id"])
    return records, observed, all(w.complete for w in watches)


def kv_line(record, values):
    def show(v):
        return "%.4f" % v if isinstance(v, float) else v
    return "%s %s" % (record, " ".join("%s=%s" % (k, show(v)) for k, v in values.items()))


def metric_lines(records, params, config):
    return [kv_line("metric", dict(name=name, **values))
            for name, values in metrics.summarise(records, params, reserved=config.get("reserved"))]


def run_one(api, name, config, params, seed, out_root):
    jobs = tracegen.generate(params, seed)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = out_root / ("%s-%s-%s-s%d" % (stamp, params["name"], name, seed))
    env = subprocess.run([str(REPO / "scripts/env-record.sh"), "k1-%s-%s" % (params["name"], name)],
                         check=True, capture_output=True, text=True, cwd=REPO).stdout.strip()
    log("%s: %d jobs, about %d min plus draining" % (out.name, len(jobs), params["hours"] * 60 / params["time_scale"]))
    clean(params["entitlement_cpu"])
    want = set_kueue(kueue_settings(config, params))
    _, kueue_pods = live_kueue()
    specs = configure(api, config, params["entitlement_cpu"])
    records, observed, complete = replay(api, jobs, params, config)
    results = checks.check_run(records, params, config["expect"], observed, queue_specs(api) == specs, complete)
    live, pods_after = live_kueue()
    results.append(("kueue-config-unchanged", live == want and pods_after == kueue_pods,
                    "settings=%s restarted=%s" % (",".join(sorted(kueue_settings(config, params))) or "none",
                                                  "yes" if pods_after != kueue_pods else "no")))
    passed = all(ok for _, ok, _ in results)

    load = tracegen.offered_load(params, jobs)
    lines = [env, kv_line("run", dict(config=name, trace=params["name"], seed=seed, digest=tracegen.digest(jobs),
                                      jobs=len(jobs), time_scale=params["time_scale"],
                                      **{"load_" + t: v for t, v in load.items()}))]
    lines += ["check name=%s result=%s%s" % (n, "pass" if ok else "fail", detail and " " + detail) for n, ok, detail in results]
    if dict((n, ok) for n, ok, _ in results)["all-jobs-finished"]:
        lines += metric_lines(records, params, config)
    lines.append("summary result=%s" % ("pass" if passed else "fail"))
    out.mkdir(parents=True)
    (out / "run.txt").write_text("\n".join(lines) + "\n")
    header = {"params": params, "seed": seed, "digest": tracegen.digest(jobs), "config": config}
    (out / "trace.jsonl").write_text("\n".join(map(json.dumps, [header] + jobs)) + "\n")
    (out / "jobs.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")
    (out / "timeline.json").write_text(json.dumps(observed) + "\n")
    print("\n".join(lines[1:]), flush=True)
    return passed


def recompute(run_dir):
    header = json.loads((run_dir / "trace.jsonl").read_text().splitlines()[0])
    records = [json.loads(line) for line in (run_dir / "jobs.jsonl").read_text().splitlines()]
    print("\n".join(metric_lines(records, header["params"], header["config"])))
    if (run_dir / "timeline.json").exists():
        observed = json.loads((run_dir / "timeline.json").read_text())
        name, ok, detail = checks.borrowing_check(records, header["params"], header["config"]["expect"], observed)
        print("check name=%s result=%s %s" % (name, "pass" if ok else "fail", detail))
    for name, ok, detail in checks.on_time_checks(records, header["params"], header["config"]["expect"]):
        print("check name=%s result=%s %s" % (name, "pass" if ok else "fail", detail))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--trace", type=Path, default=HERE / "traces/q1.json")
    p.add_argument("--configs", default="strict,borrow")
    p.add_argument("--seeds", default="1,2,3")
    p.add_argument("--out", type=Path, default=K1_DIR / "results/m2")
    p.add_argument("--recompute", type=Path, metavar="RUN_DIR")
    a = p.parse_args()
    if a.recompute:
        return recompute(a.recompute)
    if not kubectl("config", "current-context").strip().endswith("-grid"):
        sys.exit("refusing to run: kubectl doesn't point at a grid cluster (use harness/run.sh)")
    params = json.loads(a.trace.read_text())
    configs = {c: json.loads((HERE / "configs" / (c + ".json")).read_text()) for c in a.configs.split(",")}
    api, ok = Api(), True
    try:
        for seed in map(int, a.seeds.split(",")):
            for name, config in configs.items():
                ok = run_one(api, name, config, params, seed, a.out) and ok
        clean(params["entitlement_cpu"])
        remove_extras()
        kubectl("apply", "--server-side", "--force-conflicts", "-f", str(K1_DIR / "manifests/cluster-queues.yaml"))
    finally:
        api.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
