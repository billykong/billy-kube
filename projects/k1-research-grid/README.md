# K1 - Research compute grid

Share one batch grid between research teams so that idle capacity gets used, urgent work gets through and no team starves the others, and measure that it does. Kueue does the queueing; KWOK simulates a grid of hundreds of nodes on a laptop; a real kind worker runs actual containers.

Requirements and status: [docs/prd/projects/k1-research-compute-grid.md](../../docs/prd/projects/k1-research-compute-grid.md).

**Status:** milestones 1 (grid and queues) and 2 (measurement harness) are built, with a first result for Q1. Next is M3: reclaim by preemption, which Q1 needs for its full answer.

## Questions

The PRD has the full questions, with predictions written before any run. In short:

1. **Q1:** should teams lend idle quota to each other? Strict quotas, borrowing and borrowing with reclaim compared below on one trace shape; the sweep (M4) is still to come.
2. **Q2:** what does urgent work cost, and who should pay for it? Not started.
3. **Q3:** does fair sharing stop the loudest team from winning? Not started.

## Q1, with reclaim: lenders taking their quota back

**Reclaim works, and on this trace it changes almost nothing.** When a team wanted back quota it had lent, its job started within 2 s (2 trace minutes) instead of up to 12. That cost the borrower 0-17 evictions a run, and under 0.4% of the CPU-hours it ran was thrown away. Everything else, including the lenders' p99 wait, came out the same as borrowing without reclaim, because the lenders' long waits came from their own bursts, which reclaim can't help.

Reclaim is `reclaimWithinCohort: Any` (`harness/configs/reclaim.json`), on the same three traces as below. Cells are the median of three seeds (min to max).

| | Strict quotas | Borrowing | Borrowing + reclaim |
| --- | --- | --- | --- |
| Grid utilisation | 70% (61 to 76) | 77% (70 to 82) | 77% (70 to 83) |
| Equities p99 wait (borrower) | 3.37 h (1.87 to 3.78) | 0.20 h (0.17 to 0.25) | 0.20 h (0.17 to 0.25) |
| Futures p99 wait (lender) | 0.28 h (0 to 0.63) | 0.20 h (0 to 0.22) | 0.18 h (0 to 0.22) |
| Options p99 wait (lender) | 0.80 h (0.65 to 1.02) | 0.22 h (0.05 to 0.22) | 0.13 h (0.12 to 0.20) |
| Jobs owed their own quota that waited over 1 trace min, per seed | 0, 0, 0 | 4, 0, 13 (worst 12 min) | 0, 0, 1 (worst 2 min) |
| Borrowed jobs evicted, per seed | none | none | 5, 0, 17 |
| CPU-hours thrown away, per seed | none | none | 19, 0, 149 (at most 0.35% of the job CPU-hours) |

A job is **owed** its own quota if, when submitted, its team's CPU in use plus its own queued jobs plus this one fit in the team's quota.

| Prediction | Result |
| --- | --- |
| With reclaim, the lender's p99 wait stays close to the strict baseline | **Moot here.** Borrowing alone already left it below the strict baseline (see the first look below), and reclaim kept it there. The options difference between the last two columns is run-to-run noise: it shows on seed 2, where nothing was evicted |
| With reclaim, the cost moves to thrown-away borrowed work | **Right, and small.** Kueue evicted borrowed jobs that had run only 0-7 trace minutes, so little work was lost. The 22 evictions hit 18 jobs (some twice); all 18 requeued and finished |
| Would surprise us: the lender's p99 wait rising noticeably even with reclaim | **Didn't happen** |

**Why reclaim barely shows.** Most of the lenders' long waits came when they were themselves over quota, for example options at 3,488 CPU against its 2,000 on seed 2. Reclaim only gives a team back its *own* share, so those jobs waited under every policy that lends. On seed 2 no lender ever wanted its own share back while it was lent, and Kueue rightly evicted nothing.

**What this doesn't show.** As in the first look, the grid was seldom full and the borrower's jobs were short (median 1 h), so a lender kept waiting without reclaim lost at most 12 minutes. Reclaim's value grows with the borrower's job length, which is the M4 sweep.

The runs are in `results/m3/`: strict, borrowing and reclaim on seed 3 from commit `b3181e7`, and reclaim on seeds 1 and 2 from `05d7b67`. Between the two commits only the checks changed (see "How a run is measured"), so the runs themselves are the same. Two earlier reclaim runs on seeds 1 and 2 failed the grid-keeps-up check and are kept there, left out of the table (see "Findings so far").

## Q1, first look: strict quotas against borrowing

**On this trace, borrowing helped the busy team a lot and cost the lenders almost nothing. Both of the predictions tested here were wrong.** This isn't the full answer to Q1: reclaim by preemption isn't built yet (M3), and the borrower's job length hasn't been swept (M4).

Equities asks for about 1.2 times its quota all day. Futures and options are quieter and submit in bursts. Each trace lasts 8 hours (the first is warm-up), and each policy replays the same three traces. Times are trace time; cells are the median of three seeds (min to max).

| | Strict quotas | Borrowing, no reclaim | Difference, per seed |
| --- | --- | --- | --- |
| Grid utilisation | 70% (61 to 76) | 77% (70 to 82) | +6.6 points (+6.5 to +8.8) |
| Equities p99 wait (borrower) | 3.68 h (1.88 to 3.78) | 0.20 h (0.17 to 0.25) | -3.52 h (-3.58 to -1.63) |
| Futures p99 wait (lender) | 0.28 h (0 to 0.63) | 0.18 h (0 to 0.22) | -0.07 h (-0.45 to 0) |
| Options p99 wait (lender) | 0.80 h (0.65 to 1.02) | 0.22 h (0.05 to 0.23) | -0.60 h (-0.80 to -0.57) |

| Prediction | Result |
| --- | --- |
| Borrowing raises utilisation by 15-30% | **Below the range.** 9%, 14% and 9% relative to strict quotas, for seeds 1 to 3 |
| Without reclaim, the lender's p99 wait grows to about the borrower's job length (median 1 h) | **Wrong here.** It fell or stayed at zero in every seed |

**Why the lenders weren't hurt.** Comparing each lender job with itself under the other policy, 21 of 561 started more than a minute later with borrowing, and the worst by 13 minutes. Two things explain it:

- The grid had less than four nodes free only 7-16% of the time, so a lender rarely found its quota in use.
- When it did, it waited for the *next* job to finish, not for a whole job. With about 40 running, one finishes every one to two minutes of trace time.

The lenders also burst past their own quotas, so they gained from borrowing too.

**What this doesn't show.** The grid was never under sustained pressure. With busier lenders, or a borrower running a few large, long jobs, the predicted harm could still appear; that's what the M4 sweep is for. Bursts make the lenders' actual load vary by seed (futures 0.24 to 0.69 of its quota). With 41 to 143 jobs per team and run, p99 is close to the single worst wait.

The full table comes from `make k1-compare`. The runs are in `results/m2/`, all from commit `8cb0a99`.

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

The three nominal quotas add up to the 6400 CPUs of the simulated CPU nodes; memory is 4 GiB per CPU. GPU quotas (`sim-gpu`) are 32, 32 and 64 GPUs, each able to borrow 32. Flavors are tried in order, so CPU-only jobs land on `sim-cpu` and GPU jobs on `sim-gpu`; only pods that select `billy-kube/pool=grid-real` can use the `real` flavor. No preemption yet: a team can't take back what it lent until reclaim is added for Q1 (M3).

## Running it

```bash
make k1-up        # cluster, Kueue, KWOK, 216 fake nodes, queues (about 1.5-3.5 min)
make k1-verify    # milestone 1 checks, saved to results/verify-<timestamp>.txt
make k1-run       # replay a trace per policy and seed, saved to results/m3/ (about 13 min per run)
make k1-compare   # medians, spread and per-seed differences as a table
make k1-down
```

`make k1-run` takes `K1_TRACE`, `K1_CONFIGS`, `K1_SEEDS` and `K1_RESULTS` (defaults `q1`, `strict,borrow,reclaim`, `1,2,3` and `m3`; `make k1-compare` reads the same folder). It deletes all Jobs in the team namespaces first. Don't run `k1-verify` at the same time.

`K1_CPU_NODES` and `K1_GPU_NODES` resize the simulated grid (`make k1-nodes`); the quotas assume the defaults. `K1_CLUSTER` changes the cluster name. The scripts use a kubeconfig holding only the grid cluster, so they can't act on another cluster by accident.

**Resources:** the grid uses about 2 GB of memory with 216 fake nodes. On a 16 GB WSL2 machine, stop other kind clusters first.

## How a run is measured

`harness/` replays a seeded trace against the grid and works out the metrics from the API objects' own timestamps.

- **Traces** (`tracegen.py`, `traces/`): each team's jobs come from their own random stream. Load is set as a fraction of the team's quota, so changing the run time doesn't change the load.
- **Time runs 60 times faster**: a trace hour is a real minute. API timestamps are whole seconds, so a trace minute is the finest step any wait can show.
- **Jobs are submitted on schedule**, however far behind the grid is. Waiting for it would hide the queueing.
- **History comes from a watch.** Kueue overwrites a Workload's conditions when a job is evicted and admitted again, so the final state can't say how often it ran.
- **A run has to prove itself** (`checks.py`). It fails if a job is lost, the grid falls behind, or the policy named on the run didn't take effect: nobody borrowed in a borrowing run, or a strict run where no quota ever held a job back. In a reclaim run, every job owed its team's own quota must start within 4 s, and every eviction must be a reclaim. Failed runs are left out of comparisons.
- **The records are checked against Kueue's own books.** A watch on the ClusterQueues records each team's CPU as Kueue reports it. Every figure Kueue shows must be one the Workloads really held within 2 s, and the two must end on the same figure. Kueue's status can be a moment stale, so exact agreement can't be required (see "Findings so far"). On simulated records bugs, the rule caught a job missing from the records in 117 of 120 trials, and releases recorded 0.5 s late in every run (`results/borrow-check/`).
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

## Findings so far

- **A Workload is found by its Job's UID, not its name.** Kueue labels each Workload `kueue.x-k8s.io/job-uid`; there is no job-name label.
- **kindnet and kube-proxy tolerate every taint** (`operator: Exists`), so without the node-affinity patch in `scripts/up.sh` they would put a pod on every KWOK node: 432 extra pods at the default grid size.
- **Admission policies apply to cluster admins too.** The queue-name guard needs no RBAC changes and can't be skipped by the person running the tests, so the negative controls are real.
- **Neither of KWOK's ready-made pod-complete stages fits a trace.** The "fast" one completes pods at once; the "general" one reads a delay annotation but adds up to 5 s of random jitter. K1's stage reads the annotation with no jitter, so run times are exact.

- **The controller manager's default limit of 20 API calls a second slows a simulated grid.** It makes a call for every finished pod, so jobs finishing together ran up to 7 s long. `cluster/kind/grid.yaml` raises the limit to 300, which brought the p99 down to 2 s. This fix is what made the M2 reruns pass.
- **Kueue gives quota back pod by pod.** When a pod completes, its quota can go to the next job seconds before its own job is marked Finished (`reclaimablePods` in the Workload's status). With the controller manager throttled, a job's pods finished over several seconds, so this happened often. Counting quota as held until Finished made strict runs look up to 432 CPU over quota, and failed the first batch of runs. *Correction (2026-12-13):* M2 said counting these releases fixed that. In fact, once the limit was raised, a job's pods finished in the same second and Kueue stopped releasing early: none of the runs since has recorded an early release. The harness still accounts for them, but only its unit tests exercise that code.
- **Kueue's ClusterQueue status can be stale for seconds.** It's written a little after the Workloads change, and one write can land after a newer one. Once, Kueue showed the right figure, replaced it 0.08 s later with an older one, and kept that for 8.6 s, until the next change. Compare it with the Workloads allowing for that, or read it after things settle.
- **WSL2 steps its clock back** by about 0.7 s every 32 s after a few hours' uptime. API timestamps then make jobs look submitted up to 2 s early. Time anything that matters with a monotonic clock.
- **Whether reclaim evicts anything depends on the trace.** M3's first check required every reclaim run to evict something, and seed 2 failed it although Kueue did the right thing. Check the policy's promise instead: owed jobs start on time. That check fails borrowing without reclaim on seeds 1 and 3, and passes all reclaim runs.
- **Runs right after a reboot can fall behind.** Two reclaim runs had a burst of 6-8 jobs each finishing 4-7 s late, and failed the grid-keeps-up check. One started 3 minutes after the machine booted. Reruns on a settled machine passed, so `make k1-run` should wait a few minutes after boot. The cause of the other burst wasn't found.
- **KWOK nodes need an address the cluster can route to.** By default they got KWOK's own pod IP, and after a restart kindnet crashed on it and took the pod network down. `scripts/nodes.sh` gives them the Docker network's gateway instead.

## Caveats

- Traces are invented, not taken from a real grid, and every job is made of whole-node pods.

- KWOK pods use no CPU or memory. Queue wait, fairness and utilisation are logical measures that depend on the policies and the trace, not on the host. Control-plane throughput does depend on the host, and belongs to K1a.
- The pod guard trusts the Job controller's identity (`system:serviceaccount:kube-system:job-controller`). JobSet and other integrations (M3) will need their controllers added.
- When `sim-cpu` is full, a CPU-only job can spill onto `sim-gpu` nodes (Kueue tries the next flavor). The harness pins its jobs to CPU nodes so that this can't happen in a measured run.

## Pinned versions

| Component | Version |
| --- | --- |
| kind | v0.33.0 (tested) |
| Kubernetes (`kindest/node`) | v1.37.0, `sha256:a1ed56cf...` |
| Kueue | v0.20.7 (`install/versions.env`) |
| KWOK | v0.8.0 (`install/versions.env`) |
| CRD schemas for lint | Kueue: datreeio/CRDs-catalog at `04af58d`; KWOK: generated into `schemas/` by `scripts/crd-to-schema.py` |
