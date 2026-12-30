# K1 - Research compute grid

Several research teams share one batch grid. Should they lend each other idle capacity, how should urgent work get in, and what stops the loudest team from taking over? This project answers each question with measurements, and names the setting each answer decides.

**The answers, for a grid run by [Kueue](https://kueue.sigs.k8s.io/):**

| Question | Answer | Setting |
| --- | --- | --- |
| **Q1.** Should teams lend idle quota? | **Yes, if they can take it back.** Lending raised grid use from 68% to 82%. Lending without reclaim usually made the lenders wait longer; with reclaim they waited less than if nobody lent | a cohort with `borrowingLimit` above 0, and `reclaimWithinCohort: Any` |
| **Q2.** How should urgent work get in? | **Let it evict the same team's research.** Every urgent job started within 3 trace minutes. A reserved slice big enough to come close cost 2.5 to 7.7 times as much | `withinClusterQueue: LowerPriority`, with a priority class for urgent work |
| **Q3.** What stops the loudest team? | **Quotas with reclaim.** Fair sharing on top gave nearly the same shares for more repeated work. Without Kueue the loud team took 2.5 times its quota | leave `fairSharing` off |

These hold for the job mixes tested, listed under [Caveats](#caveats). The grid is simulated, and a [real sweep](#are-the-simulated-jobs-realistic) was run to check it.

Requirements and status: [the PRD](../../docs/prd/projects/k1-research-compute-grid.md). Every experiment in full: [EXPERIMENTS.md](EXPERIMENTS.md). How the grid and harness work: [HARNESS.md](HARNESS.md).

## Hypothesis

**A shared grid's fairness is something you measure, not something you configure.** The same settings can be fair for one mix of jobs and unfair for another, so having turned on fair sharing isn't evidence. A replayed day of jobs, with each team's waits and share, is.

So each question got predictions, written down and committed before its runs. These were the first ones, before anything had been measured:

| | Predicted | Found |
| --- | --- | --- |
| Q1 | Lending raises utilisation by 15 to 30% | **Depends on the mix.** 9 to 14% on a quiet day, 16 to 24% on a busy one |
| | Without reclaim, a lender's longest waits grow to about the length of the borrower's jobs | **Wrong.** A lender waits for the *next* job to finish, not for a whole one |
| | With reclaim, lenders wait about as long as with strict quotas, and the cost becomes repeated work | **Right** |
| Q2 | Eviction is cheaper with short research jobs, a reserved slice once they run for hours | **Wrong up to 6-hour jobs.** Eviction stayed cheaper throughout |
| | Both start urgent work within seconds | **Right for eviction only.** Bursts filled the slice, and urgent jobs queued inside it |
| Q3 | Without Kueue, the loud team's share follows how fast it submits | **Right** |
| | Fair sharing under-serves the team with long jobs | **Wrong.** That team got 96% or more of what it asked for, though the 6-hour case was only weakly tested |
| | Admission fair sharing corrects that | **Nothing to correct,** and it served large jobs worse |

Only two of the eight held up in full, which is the case for measuring. Later experiments had predictions of their own, mostly from queue models checked against the earlier runs; EXPERIMENTS.md scores each one.

## Method

- **The grid:** 200 simulated nodes of 32 CPUs, 6,400 in all, on one laptop. [KWOK](https://kwok.sigs.k8s.io/) fakes the nodes and the pods' run times; the Kubernetes scheduler and Kueue are the real ones. Time runs 60 times faster, so a trace hour takes a minute. Waits below are in trace time.
- **The teams:** equities has a quota of 2,400 CPUs, futures and options 2,000 each. Each has its own queue, and in the lending configurations may borrow up to 1,600 more.
- **The jobs:** made-up days of jobs, drawn at random from a seed. Every configuration replays the same days, normally three seeds, so differences come from the settings and not from the jobs.
- **The sweeps:** each question names what is most likely to change its answer (how long jobs run, how much urgent work there is, how fast the loud team submits), and that is varied.
- **Every run has to prove itself.** It fails if a job is lost, the grid falls behind, the records disagree with Kueue's own books, or the setting under test didn't take effect. Failed runs are kept but left out of the results.

The results come from 189 passing runs: 156 on the simulated grid and 33 of a real sweep. Each records the commit it ran from.

## Results

### Q1: lend idle quota, with reclaim

Equities asks for 1.6 times its quota all day and borrows. The other two are quiet, then both rush for two hours before the open. The table is for equities' 3-hour jobs; with 1 and 6-hour jobs the ranking was the same.

| Median of three seeds | Strict quotas | Lending | Lending + reclaim |
| --- | --- | --- | --- |
| Grid utilisation | 68% | 82% | 82% |
| Lenders' mean wait in the rush | 0.16 h | 0.26 h | 0.13 h |
| Equities' mean wait | 2.0 h | 0.2 h | 0.2 h |
| Work thrown away, CPU-hours | none | none | 795 |

- **Lending alone can hurt the lender.** The rush waited longer than under strict quotas in 7 of 9 seed-by-seed comparisons.
- **Reclaim fixes that.** The rush waited less than under strict quotas in all 9.
- **The price is repeated work,** mostly the borrower's, and it tends to grow with job length: equal to 3% of what equities ran with 1-hour jobs and 8% with 6-hour ones. Equities' jobs still finished sooner than without lending.

**Decision:** lend, and let lenders take quota back by eviction. [Full results](EXPERIMENTS.md#sweep-lending-ahead-of-a-pre-open-rush)

### Q2: let urgent work evict research

Equities gets a stream of short urgent jobs on top of its research. Priority alone wasn't enough: it cut the longest urgent waits (p99) from 81 to 18 trace minutes, because an urgent job still had to wait for research to finish. That left two ways to start urgent work at once. This is their cost with 3-hour research jobs, and urgent jobs that waited over 6 trace minutes:

| Urgent work, share of quota | Evict research: thrown away | 256 CPU slice: left idle | Slice sized for the job: left idle |
| --- | --- | --- | --- |
| 2% | 417 CPU-hours, 0 of 46 late | 1,334, 3 of 46 | 2,230, 1 of 46 |
| 4% | 604, 0 of 98 | 944, 31 of 98 | 2,724, 2 of 98 |
| 8% | 1,115, 0 of 169 | 334, 92 of 169 | 4,027, 0 of 169 |

- **Compare costs only at equal service.** The small slice looks cheapest at 8%, where it is failing over half of the urgent jobs.
- **Urgent work comes in bursts,** so a slice that can absorb them sits idle most of the time.
- **Equities' own research pays** under every option. The other teams didn't notice.
- **Longer jobs didn't change the answer.** With 6-hour research jobs eviction cost 1,086 CPU-hours at 4% and 1,334 at 8%.

**Decision:** evict, rather than reserve. [Full results](EXPERIMENTS.md#q2-sweep-longer-research-jobs-more-urgent-work)

### Q3: quotas with reclaim stop the loud team

Options submits up to three times as fast as in the base case, until it asks for 4.5 times its quota. At that rate:

| Average of three seeds | No Kueue | Reclaim | Fair sharing | Admission fair sharing |
| --- | --- | --- | --- | --- |
| Options (loud), share of its quota | 247% | 130% | 127% | 140% |
| Futures, of what it asked for | 28% | 99% | 99% | 99% |
| Equities, of what it asked for | 41% | 97% | 99% | 87% |
| Work thrown away, CPU-hours | none | 155 | 300 | none |

"Of what it asked for" counts demand up to the team's quota.

- **Under reclaim or fair sharing, submitting faster gained the loud team nothing.** Its share stayed within 3 points from the base rate to three times it. The extra jobs only made its own queue longer.
- **Quotas do the work, not the fairness mechanism.** Fair sharing did a little better by equities, in its worst hour too, but threw away about twice as much.
- **Admission fair sharing was worst for large jobs.** It puts all teams in one queue that never evicts, so 16-node jobs waited hours for enough nodes to come free.
- **A team over its quota with long jobs was not under-served** by fair sharing. An eviction takes what the team borrowed, not what it is owed.

**Decision:** quotas, borrowing and reclaim. Add fair sharing only if a team's worst hour matters more than the repeated work. Full results: [five configurations](EXPERIMENTS.md#one-trace-shape-five-configurations), [the quiet team over its quota](EXPERIMENTS.md#sweep-q3a-the-quiet-team-asks-for-more-than-its-quota), [the loud team submits faster](EXPERIMENTS.md#sweep-q3b-the-loud-team-submits-faster)

### Are the simulated jobs realistic?

Simulated jobs lose everything when evicted. To check that, a real parameter sweep (a toy backtest on one day of public Nasdaq order data) ran as Kubernetes Jobs on a real node and was evicted partway:

| The same sweep, cut into | 72 tasks | 18 tasks | 6 tasks |
| --- | --- | --- | --- |
| Lost to one eviction, of the work so far | 14% | 36% | 100% |
| Time to finish, uninterrupted | 236 s | 169 s | 154 s |
| Time to finish, evicted once | 293 s | 246 s | 287 s |

**The simulation overstates what an eviction costs a sweep,** because finished tasks stay finished (all but one did, in nine evictions). The thrown-away work above is right for one long job without checkpoints and an upper limit for a sweep, which favours reclaim and eviction further. Very short tasks aren't free either: each cost about 8 seconds to start and load its data. [Full results](EXPERIMENTS.md#the-real-backtest-do-the-simulated-jobs-behave-like-real-ones)

## Caveats

- **The jobs are invented.** They aren't from a real grid, and every simulated job takes whole nodes. A real grid's own history is the trace to replay before trusting these answers there.
- **The recommended settings were run together on one trace shape only.** Lending, reclaim and urgent eviction at once threw away 0.69 of what they do apart, added up, with no late urgent job ([details](EXPERIMENTS.md#all-together-lending-reclaim-and-urgent-eviction-at-once)). By seed that ran from 0.51 to 1.04, and only 3-hour jobs with urgent work at 4% of quota were tried.
- **Three seeds per case.** Seeds often differ more than settings do, so comparisons are made seed by seed where possible, and single runs shouldn't be compared.
- **No Kueue looks better than it would be.** KWOK runs each pod of a multi-node job as if it could work alone; a real one would hold its nodes idle until the rest arrive.
- **No Kueue may also look worse,** because the 60 times faster clock exaggerates the default scheduler's delay before it retries a waiting pod. This wasn't tested.
- **Simulated pods use no CPU, memory or network,** so nothing here measures how nodes, disks or the control plane hold up.
- **The real sweep ran on one laptop under WSL2,** with one eviction a run. Its speeds aren't bare-metal ones.

**Where the answers could change:**

| Answer | Could change if |
| --- | --- |
| Lend with reclaim | jobs run much longer than 6 hours without checkpoints, so that each eviction wastes more |
| Evict for urgent work | research jobs run for days: eviction's cost was still growing at 6 hours, the longest tested |
| Reclaim without fair sharing | the loud team submits large or long jobs, which hold borrowed nodes for longer. Only small, short ones were tested |

## Takeaways

- **Set quotas and allow borrowing, with reclaim.** Those two settings did most of what the fairness features promise.
- **Prefer evicting to reserving** when urgent work is rare and bursty. Reserving enough capacity to start urgent work on time cost at least 2.5 times as much as the work repeated after evictions.
- **Set the service target before comparing costs.** An undersized option looks cheap because it is failing.
- **Checkpoint, or cut work into tasks minutes long.** Eviction is what makes sharing work, and this is what makes eviction cheap.
- **Check that a policy took effect before believing its numbers.** Several early runs failed those checks, and some of the faults were in the harness itself. [The findings](HARNESS.md#findings) list them.

## Running it

```bash
make k1-up        # cluster, Kueue, KWOK, 216 fake nodes, queues (about 1.5-3.5 min)
make k1-verify    # milestone 1 checks, saved to results/verify-<timestamp>.txt
make k1-run       # replay a trace per policy and seed, saved to results/m3/ (about 13 min per run)
make k1-compare   # medians, spread and per-seed differences as a table
make k1-down
```

`make k1-run` takes `K1_TRACE`, `K1_CONFIGS`, `K1_SEEDS` and `K1_RESULTS` (defaults `q1`, `strict,borrow,reclaim`, `1,2,3` and `m3`; `make k1-compare` reads the same folder). For Q2: `make k1-run K1_TRACE=q2 K1_CONFIGS=baseline,priority,preempt,slice K1_RESULTS=m3-q2`. For Q3: `make k1-run K1_TRACE=q3 K1_CONFIGS=no-kueue,strict,reclaim,fairshare,afs K1_RESULTS=m3-q3` (about 20 min per run). It deletes all Jobs in the team namespaces first. Don't run `k1-verify` at the same time.

**The real backtest** (K1-40) is in `backtest/`: `data.py` makes the data from a public Nasdaq day, `backtest.py` is one task of the sweep, and `sweep.py` runs and checks the 33 runs.

```bash
make k1-backtest-data    # streams the start of one ITCH day, keeps 18 symbols
make k1-backtest-image   # image and data onto the kind worker; runs nothing
make k1-backtest         # the runs, saved to results/m5/ (about 3 hours)
```

It uses real CPU, so stop every other cluster first; it refuses to start otherwise. `backtest/expected.json` holds the data's checksums and the sum every run's results must add up to.

`K1_CPU_NODES` and `K1_GPU_NODES` resize the simulated grid (`make k1-nodes`); the quotas assume the defaults. `K1_CLUSTER` changes the cluster name. The scripts use a kubeconfig holding only the grid cluster, so they can't act on another cluster by accident.

**Resources:** the grid uses about 2 GB of memory with 216 fake nodes. On a 16 GB WSL2 machine, stop other kind clusters first.

## What's here

| Path | What |
| --- | --- |
| [EXPERIMENTS.md](EXPERIMENTS.md) | every experiment: tables, predictions, what each doesn't show, and which runs it used |
| [HARNESS.md](HARNESS.md) | setup and quotas, how a run is measured and checked, findings, limits, pinned versions |
| `harness/` | trace generator, replayer, checks and metrics; one file per configuration in `harness/configs/` |
| `backtest/` | the real sweep |
| `manifests/`, `scripts/`, `install/` | the grid, Kueue and KWOK |
| `results/` | every saved run |
