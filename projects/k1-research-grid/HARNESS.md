# K1 grid and harness

How the simulated grid is built, how a run is measured and proves itself, and what building it taught. The results are in the [README](README.md), and each experiment is in [EXPERIMENTS.md](EXPERIMENTS.md).

## Setup

| Piece | What | Where |
| --- | --- | --- |
| Cluster | kind, control plane + one worker, `kindest/node:v1.37.0` pinned by digest | `cluster/kind/grid.yaml` |
| Queueing | Kueue v0.20.7; manages Jobs only in team namespaces | `manifests/kueue-config.yaml` |
| Simulated grid | KWOK v0.8.0: 200 CPU nodes (32 CPU, 128 GiB) and 16 GPU nodes (32 CPU, 256 GiB, 8 GPUs) | `scripts/nodes.sh` |
| Simulated run time | A Job pod on a KWOK node succeeds after the duration in its `pod-complete.stage.kwok.x-k8s.io/delay` annotation | `manifests/kwok-stages.yaml` |
| Flavors | `sim-cpu`, `sim-gpu` (KWOK nodes; Kueue adds the KWOK toleration) and `real` (the kind worker) | `manifests/flavors.yaml` |
| Teams | `equities`, `futures`, `options`: a namespace, a LocalQueue and a ClusterQueue each, all in cohort `research` | `manifests/teams.yaml`, `manifests/cluster-queues.yaml` |
| Guard | A ValidatingAdmissionPolicy: in team namespaces, Jobs must name a queue and Pods may only come from the Job controller | `manifests/queue-policy.yaml` |

Kueue and KWOK release files are downloaded once to `~/.cache/billy-kube` and checked against the SHA-256 sums in `install/versions.env` before they are applied.

### Quotas (`sim-cpu`)

| Team | Nominal CPU | Borrowing limit | Most it can hold |
| --- | --- | --- | --- |
| equities | 2400 | 1600 | 4000 |
| futures | 2000 | 1600 | 3600 |
| options | 2000 | 1600 | 3600 |

The three nominal quotas add up to the 6400 CPUs of the simulated CPU nodes; memory is 4 GiB per CPU. GPU quotas (`sim-gpu`) are 32, 32 and 64 GPUs, each able to borrow 32. Flavors are tried in order, so CPU-only jobs land on `sim-cpu` and GPU jobs on `sim-gpu`; only pods that select `billy-kube/pool=grid-real` can use the `real` flavor. There is no preemption in the base manifest: reclaim (Q1) and urgent preemption (Q2) are turned on per configuration in `harness/configs/`.

## How a run is measured

`harness/` replays a seeded trace against the grid and works out the metrics from the API objects' own timestamps.

- **Traces** (`tracegen.py`, `traces/`): each team's jobs come from their own random stream. Load is set as a fraction of the team's quota, so changing the run time doesn't change the load.
- **Time runs 60 times faster**: a trace hour is a real minute. API timestamps are whole seconds, so a trace minute is the finest step any wait can show.
- **Jobs are submitted on schedule**, however far behind the grid is. Waiting for it would hide the queueing.
- **History comes from a watch.** Kueue overwrites a Workload's conditions when a job is evicted and admitted again, so the final state can't say how often it ran.
- **A run has to prove itself** (`checks.py`). It fails if a job is lost, the grid falls behind, or the policy named on the run didn't take effect: nobody borrowed in a borrowing run, or a strict run where no quota ever held a job back. In a reclaim run, every job owed its team's own quota must start within 4 s, and every eviction must be a reclaim. Failed runs are left out of comparisons.
- **The records are checked against Kueue's own books.** A watch on the ClusterQueues records each queue's CPU as Kueue reports it. Every figure Kueue shows must be one the Workloads in that queue really held within 2 s, and the two must end on the same figure. Kueue's status can be a moment stale, and it may apply changes that land within 0.1 s of each other in either order, so exact agreement can't be required (see [Findings](#findings)). On simulated records bugs in 23 saved runs, the rule caught a job missing from the records in 228 of 230 trials, and releases recorded 0.5 s late in every run.
- **Times come from a clock that doesn't step.** Arrival times, and how late each job was submitted, use a monotonic clock. A run fails if the wall clock steps by a second or more.
- **The metrics are tested on made-up jobs with known answers** (`harness_test.py`, part of `make test`).

`harness/run.sh --recompute <run dir>` works out the metrics again from a saved run.

## Milestone 1 checks

`make k1-verify` runs these on the live cluster, as cluster admin, and prints one line per check:

| Check | What it shows |
| --- | --- |
| `kueue-ready`, `kwok-ready` | Both controllers are available, at the pinned images |
| `kwok-nodes` | 200 CPU and 16 GPU fake nodes are Ready |
| `no-daemonsets-on-fake-nodes` | kindnet and kube-proxy were kept off the fake nodes |
| `queues-active` | Three active ClusterQueues in cohort `research`, each with a LocalQueue |
| `policy-rejects-unqueued-job`, `policy-rejects-bare-pod` | Nothing bypasses the queues, even for a cluster admin (server-side dry run) |
| `policy-ignores-other-namespaces` | The policy is scoped to team namespaces |
| `team-job-admitted` (x3) | Each team's queued job is admitted on `sim-cpu` |
| `sim-run-time` | A simulated pod ran for the 15 s its annotation asked for |
| `borrow-idle-quota` | Equities gets 3200 CPU against a 2400 quota; the ClusterQueue records 800 borrowed |
| `owner-uses-own-quota` | Futures still gets 1920 CPU of its own quota while equities borrows |
| `borrowing-limit-holds` | A further 928 CPU for equities would reach 4128, past its 4000 ceiling; it waits, and Kueue's message says 128 more CPU are needed |
| `gpu-job-on-gpu-flavor` | A GPU job is assigned `sim-gpu` and lands on GPU nodes |
| `real-job-on-real-flavor` | A busybox job runs on the kind worker through the `futures` queue |

All 17 passed on three consecutive runs against a cluster rebuilt from scratch on WSL2 on 2026-11-24 (`results/verify-*.txt`, each starting with its environment record), and on four runs on 2026-12-13 after two fixes:

- **`borrow-idle-quota` failed intermittently.** It read the ClusterQueue's `borrowed` figure as soon as the job was admitted, but Kueue writes that status a little later. It now waits up to 15 s for the figure.
- **The policy checks passed with the binding set to `Warn`.** They only looked for the policy's name in kubectl's output, and a warning names it too. They now also need the request to be refused. With the binding on `Warn`, both fail as they should (`results/verify-under-warn-*.txt`).

To try the `Warn` case yourself, patch the binding to `Warn`, then put it back with `kubectl patch ... -p '{"spec":{"validationActions":["Deny"]}}'`. Re-applying the manifest with server-side apply won't work: `kubectl patch` now owns the list, so the two get merged into `["Warn","Deny"]`, which the API rejects.

## Findings

- **A Workload is found by its Job's UID, not its name.** Kueue labels each Workload `kueue.x-k8s.io/job-uid`; there is no job-name label.
- **kindnet and kube-proxy tolerate every taint** (`operator: Exists`), so without the node-affinity patch in `scripts/up.sh` they would put a pod on every KWOK node: 432 extra pods at the default grid size.
- **Admission policies apply to cluster admins too.** The queue-name guard needs no RBAC changes and can't be skipped by the person running the tests, so the negative controls are real.
- **Neither of KWOK's ready-made pod-complete stages fits a trace.** The "fast" one completes pods at once; the "general" one reads a delay annotation but adds up to 5 s of random jitter. K1's stage reads the annotation with no jitter, so run times are exact.

- **The controller manager's default limit of 20 API calls a second slows a simulated grid.** It makes a call for every finished pod, so jobs finishing together ran up to 7 s long. `cluster/kind/grid.yaml` raises the limit to 300, which brought the p99 down to 2 s. This fix is what made the M2 reruns pass.
- **Kueue gives quota back pod by pod.** When a pod completes, its quota can go to the next job seconds before its own job is marked Finished (`reclaimablePods` in the Workload's status). With the controller manager throttled, a job's pods finished over several seconds, so this happened often. Counting quota as held until Finished made strict runs look up to 432 CPU over quota, and failed the first batch of runs. *Correction (2026-12-13):* M2 said counting these releases fixed that. In fact, once the limit was raised, a job's pods finished in the same second and Kueue stopped releasing early: none of the runs since has recorded an early release. The harness still accounts for them, but only its unit tests exercise that code.
- **Kueue's ClusterQueue status can be stale for seconds.** It's written a little after the Workloads change, and one write can land after a newer one. Once, Kueue showed the right figure, replaced it 0.08 s later with an older one, and kept that for 8.6 s, until the next change. Compare it with the Workloads allowing for that, or read it after things settle.
- **WSL2 steps its clock back** by about 0.7 s every 32 s after a few hours' uptime. API timestamps then make jobs look submitted up to 2 s early. Time anything that matters with a monotonic clock. *Cause and fix (2026-12-22):* Ubuntu's `systemd-timesyncd` was stepping the clock back while something else, almost certainly WSL's own sync with Windows, pulled it forward. The steps grew to 1.8 s and failed nine Q3a runs. With `sudo systemctl disable --now systemd-timesyncd` the steps stopped, and the 12 runs after it all passed.
- **Whether reclaim evicts anything depends on the trace.** M3's first check required every reclaim run to evict something, and seed 2 failed it although Kueue did the right thing. Check the policy's promise instead: owed jobs start on time. That check fails borrowing without reclaim on seeds 1 and 3, and passes all reclaim runs.
- **An evicted job is waiting again, so count it as queued.** The on-time check treated a team's job as queued only until its first start. With lending and urgent eviction both on, two runs failed over a job that was rightly waiting behind evicted jobs of its own team. The check now counts them. Judged again, all 95 saved runs with an on-time check keep their verdict except the one it had failed wrongly. `run.sh --recompute` prints these checks for a saved run.
- **Runs right after a reboot can fall behind.** Two reclaim runs had a burst of 6-8 jobs each finishing 4-7 s late, and failed the grid-keeps-up check. One started 3 minutes after the machine booted. Reruns on a settled machine passed, so `make k1-run` should wait a few minutes after boot. The cause of the other burst wasn't found.
- **Compare Kueue's figures per ClusterQueue, never summed per team.** Each ClusterQueue's status is written on its own and can be stale on its own, so the sum of a team's two queues (research and the urgent slice) showed totals that were never true. A slice trial failed the books check by 14.8 s for that reason alone.
- **Kueue may apply near-simultaneous changes in the other order.** When one job finished and another was admitted 0.002-0.05 s apart, Kueue's figure sometimes showed the second change without the first: a total that only exists in its order. Three Q2 runs failed the books check by 8-23 s on that, although nothing was wrong. The check now treats changes within 0.1 s of each other as one moment, in any order, and still catches the simulated bugs above.
- **Server-side apply keeps a field that `kubectl patch` set.** Re-applying the ClusterQueue manifest didn't remove a preemption setting a previous configuration had patched in, so the manifest now writes out the preemption defaults explicitly.
- **Judge capacity by the watch's order, not by timestamps.** Kueue may stamp an admission a second before the finish that freed room for it, although the finish reached the API first. By timestamps, Q3 runs looked up to 288 CPU over the grid. The watch delivers changes in the order the API stored them, so the capacity and borrowing checks now add up the Workloads in that order.
- **Under preemption Kueue admits before the victims' quota shows as released.** It admits the preempting job once its victims are evicted; their quota is released when their pods stop, up to 0.24 s later in Q3. Their pods hold their nodes until then, so pods never outnumber nodes. The capacity check allows a stretch over capacity of up to 2 s only when a Workload was evicted just before or during it.
- **KWOK sometimes writes a second, later finish time to a pod that has already completed.** Without Kueue, the harness times jobs from their pods, and three pods looked as if they had run for twice their run time, on nodes the scheduler had already given to other pods. The pod watch keeps a pod's first finish and records any later one (`pod_end_rewrites`); one of the four no-Kueue runs since had one.
- **Kueue reports admission fair-sharing usage in nano-units** (`"4362310002n"`), which the quantity parser didn't handle; the first trial's LocalQueue watch died on it.
- **Without Kueue, the default scheduler mostly starts the newest pods.** In a long queue the oldest pods are not next in line: with 3,000 or more pods started a run, three quarters were among the newest 3% waiting (Q3b at 3x). The scheduler's back-off is the likely cause, and the 60x time scale would exaggerate it.
- **A task that finishes just as its Job is evicted can run again.** One did, having ended 0.17 s before the eviction (M5). A finish only counts once it is recorded.
- **Kueue evicts a whole Job, however little quota is wanted back.** Reclaiming 2 CPUs stopped all 6 of a sweep's tasks, and it restarted only when all 6 fitted again (M5).
- **Jobs outside Kueue need the KWOK toleration themselves.** Kueue's flavor adds it on admission, so the first no-Kueue trial's pods sat unscheduled.
- **A busy laptop steps its clock more.** Q3's runs saw 20-30 clock steps each. In one batch of eight, the largest step in every run was 1.3-2 s and all eight failed `clock-steady`; two other kind clusters, which start on boot, were probably running. With them stopped, steps stayed under 1 s, often none. The laptop sleeping mid-run voided three more runs.
- **KWOK nodes need an address the cluster can route to.** By default they got KWOK's own pod IP, and after a restart kindnet crashed on it and took the pod network down. `scripts/nodes.sh` gives them the Docker network's gateway instead.

## Limits of the harness

- Traces are invented, not taken from a real grid, and every job is made of whole-node pods.
- KWOK pods use no CPU or memory. Queue wait, fairness and utilisation are logical measures that depend on the policies and the trace, not on the host. Control-plane throughput does depend on the host, and belongs to K1a.
- The pod guard trusts the Job controller's identity (`system:serviceaccount:kube-system:job-controller`). JobSet and other integrations (M3) will need their controllers added.
- Without Kueue, KWOK runs each pod of a multi-node job for the job's full run time as soon as it is placed, as if it could work without the rest. A real job would wait, holding its nodes idle, so the no-Kueue configuration looks better than it would be.
- When `sim-cpu` is full, a CPU-only job can spill onto `sim-gpu` nodes (Kueue tries the next flavor). The harness pins its jobs to CPU nodes so that this can't happen in a measured run.

## Pinned versions

| Component | Version |
| --- | --- |
| kind | v0.33.0 (tested) |
| Kubernetes (`kindest/node`) | v1.37.0, `sha256:a1ed56cf...` |
| Kueue | v0.20.7 (`install/versions.env`) |
| KWOK | v0.8.0 (`install/versions.env`) |
| CRD schemas for lint | Kueue: datreeio/CRDs-catalog at `04af58d`; KWOK: generated into `schemas/` by `scripts/crd-to-schema.py` |
