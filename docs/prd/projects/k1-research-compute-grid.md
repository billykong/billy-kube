# K1 - Research compute grid

**Goal:** answer three questions a platform team has to settle before several research teams share one batch grid. Each question has a measured answer and names the setting it decides. The grid (Kueue, a KWOK-simulated grid of hundreds of nodes, and one real kind worker) is how the questions get answered. It isn't the result.

**The idea the write-up argues:** a shared grid's fairness is something you measure, not something you configure. The same quota settings can be fair under one workload and unfair under another, so "we turned on fair sharing" isn't evidence. A per-team queue-wait distribution from a replayed trace is.

This is the first of the "Kubernetes for trading firms" projects (billy-notes `career/low-latency-trading-roadmap.md`). Trading firms mostly keep the hot path off Kubernetes, but research compute (backtests, simulations, training) is a common Kubernetes workload there, and researcher turnaround is what the platform is judged on.

Implementation and findings: [projects/k1-research-grid/](../../../projects/k1-research-grid/README.md). The README is the short account; "details in the project README" below means its [EXPERIMENTS.md](../../../projects/k1-research-grid/EXPERIMENTS.md).

## What counts as a result

- **A result** is a measured answer to one of the decision questions below, from recorded runs of a stated trace, together with a check that the policy under test really applied (K1-34). A null result counts too. "Borrowing changed nothing for this trace" is a finding if the runs show why.
- **Not a result:** Kueue behaving as its documentation says. Milestone 1 (quotas hold, borrowing stops at its limit, unqueued jobs are rejected) is plumbing. It's needed so the experiments can be trusted, but it isn't what K1 shows.
- **Every answer depends on the trace.** Each question names the trace parameter most likely to flip its answer, and that parameter is swept (K1-35). A conclusion that holds for only one value of it is reported that way.

## Decision questions

Each question gives the decision it informs, the configurations compared, the metric that answers it, a prediction made before any run, and what would surprise us. Predictions are written down now so the results can contradict them.

### Q1. Should teams lend idle quota to each other?

- **Decision:** turn on cohort borrowing or not; if so, set `borrowingLimit` and whether the lender may take quota back by preemption.
- **Compare:** strict per-team quotas; borrowing with no reclaim; borrowing with reclaim by preemption (`reclaimWithinCohort`).
- **Answered by:** grid utilisation against the **lending** team's p99 queue wait, both from the same runs. Plus, for reclaim, CPU-hours of borrowed work thrown away.
- **Swept:** run time of the borrower's jobs (minutes to hours).
- **Prediction:** borrowing raises utilisation by 15-30% on a bursty trace. Without reclaim, the lender's p99 wait grows to roughly the borrower's job length. With reclaim it stays close to the strict-quota baseline, and the cost moves to thrown-away borrowed work.
- **Would surprise us:** the lender's p99 wait rising noticeably *even with* reclaim; or a small utilisation gain because the teams' idle periods rarely overlap with others' bursts. Either would argue for strict quotas plus a shared backfill pool instead of borrowing.
- **So far (2026-12-13):** strict against borrowing without reclaim, one trace shape, three seeds. Utilisation rose 9-14%, below the prediction. The lenders' p99 wait didn't grow, so that prediction was wrong for this trace. The grid was seldom full, so the sweep needs a trace with busier lenders as well as longer borrower jobs. Details in the project README.
- **With reclaim (2026-12-14):** three seeds. Reclaim worked: jobs owed their own quota started within 2 trace minutes instead of up to 12, for 0-17 evictions a run and at most 0.35% of job CPU-hours thrown away. Lender p99 waits matched borrowing without reclaim, already below strict, because their long waits came from their own bursts past quota. The prediction about reclaim is moot on this trace; the borrower-job-length sweep (M4) is where it can matter.
- **Sweep, with a pre-open rush (decided 2026-12-23, before any rush run):**
  - *Why:* on Q1's trace the grid was seldom full, so lending could hardly hurt the lenders and reclaim had almost nothing to take back. Here the borrower fills the grid first, and then both lenders want their quota at once.
  - *Trace* (`harness/traces/q1-rush-*.json`): equities, the borrower, asks for 1.6 times its quota all day. Futures and options, the lenders, ask for 0.2 of theirs, then for 1.5 times it from hour 10 to 12, together. Lenders' jobs have a median of 30 minutes and Q1's sizes. 13 trace hours, 6 of warm-up.
  - *Swept:* equities' job length, median 1, 3 and 6 hours (from a third of the median up to twice it).
  - *Rush jobs have their own tier* (`rush`) so that their waits are reported apart. It has no priority.
  - *Configurations:* strict, borrowing, borrowing with reclaim. 3 lengths x 3 configurations x 3 seeds = 27 runs, about 17-30 minutes each.
  - *Answered by:* the rush jobs' mean wait and the share of them kept waiting more than 6 trace minutes, compared seed by seed; grid utilisation; equities' mean wait; CPU-hours thrown away. Not the p99: with about 60 rush jobs a team it is the single worst job.
  - *Prediction,* from a queue model that matched Q1's nine runs (billy-notes, `kubernetes/job-queueing-models.md`), replaying 30 seeds of these traces. Rush figures are for both lenders together:

    | | Strict | Borrowing | Borrowing + reclaim |
    | --- | --- | --- | --- |
    | Rush mean wait, equities' jobs 1 h / 3 h / 6 h | 0.28 / 0.28 / 0.28 h | 0.37 / 0.48 / 0.55 h | 0.22 / 0.23 / 0.24 h |
    | Rush jobs kept waiting, 1 h / 3 h / 6 h | 45 / 45 / 45% | 52 / 65 / 62% | 30 / 31 / 33% |
    | Grid utilisation, 1 h / 3 h / 6 h | 68 / 68 / 68% | 83 / 82 / 80% | 83 / 81 / 79% |
    | CPU-hours thrown away, 1 h / 3 h / 6 h | 0 | 0 | 350 / 860 / 1,550 |

    So borrowing alone makes the rush wait longer than strict quotas do, more so as the borrower's jobs lengthen. Reclaim keeps the utilisation and brings the rush back to strict quotas or slightly better, for a cost that grows with job length. Seeds differ more than policies do, and the model expects borrowing and strict to tie on seed 3 at 6 hours.
  - *Would surprise us:* the rush waiting longer with reclaim than under strict quotas on most seeds; or borrowing alone not hurting the rush at 3 and 6 hours. The first would argue against lending at all, the second for lending without reclaim.
- **Sweep result (2026-12-24):** 27 passing runs, three seeds per configuration and length. **Lend, with reclaim.** Lending raised utilisation from about 68% to 82%. Alone, it made the rush wait longer than strict quotas in 7 of 9 seed-by-seed pairs; with reclaim the rush waited less than under strict quotas in all 9. Reclaim threw away 529, 964 and 1,460 CPU-hours a run on average for equities' jobs of 1, 3 and 6 hours, against 350, 860 and 1,550 predicted. Neither surprise happened, and the answer didn't flip at any length. One prediction was only partly right: borrowing's harm grew from 1 to 3 hours but not from 3 to 6. Details in the project README.

### Q2. What does urgent work cost, and who should pay for it?

- **Decision:** give the "pre-open urgent" tier a reserved slice of quota, or let it preempt ordinary research when it arrives.
- **Compare:** a reserved slice for urgent work (idle when there's none); urgent preempting lower priority within the team (`withinClusterQueue: LowerPriority`); urgent with no special treatment (baseline).
- **Answered by:** urgent jobs' p99 time to admission, against the cost of each option in the same unit, CPU-hours: idle reserved capacity for the slice, thrown-away work for preemption.
- **Swept:** run time of the jobs that get preempted, and how often urgent work arrives.
- **Prediction:** preemption is cheaper when ordinary jobs are short, and the reserved slice is cheaper once they run for hours. Both meet a "seconds to admission" target.
- **Would surprise us:** preemption costing more than the slice even with short jobs (for example because one urgent job evicts many small ones); or admission taking more than seconds under preemption.
- **Setup (decided 2026-12-15, before any Q2 run):**
  - *Strict quotas underneath* (`borrowingLimit: 0`), so the only thing that differs between configurations is how urgent work is treated. With borrowing on, an urgent job could also wait for another team's borrowed work, which is Q1's question.
  - *Urgent work goes to equities only*, the team that asks for 1.2 times its quota all day, so its queue is never empty and urgent work can't get in by luck. Urgent jobs are 1-8 nodes and 5-30 minutes long, about 4% of equities' quota on average (roughly 100 CPU, a few jobs an hour); futures and options are as in Q1.
  - *Four configurations*, one change at a time: **baseline** (urgent jobs have no priority, first come first served); **priority** (`pre-open-urgent` priority class, so urgent jobs jump the queue but evict nothing); **preempt** (priority plus `withinClusterQueue: LowerPriority`); **slice** (a 256 CPU ClusterQueue for equities' urgent work that lends nothing, carved out of equities' 2400, with no priority or preemption). *Priority* isn't in the comparison above; it's there because queue-jumping alone may already meet the target, and then the other two would have to beat it.
  - *Each run proves its policy:* preempt runs' evictions must all be `InClusterQueue`, and every urgent job that fits in equities' quota once research work is evicted must start within 4 s. Slice runs must never let research use the slice, and every urgent job that fits in the slice must start within 4 s.
  - *Cost* in CPU-hours: thrown-away research work for preempt, the slice's idle CPU-hours for slice.
- **So far (2026-12-15):** one trace shape (research jobs of about an hour), three seeds. Preemption got every urgent job started within 3 trace minutes, as near to "at once" as the harness resolves, and threw away 130 CPU-hours (67-301), 0.3-1.2% of equities' work. The 256 CPU slice left 1,169 CPU-hours idle (644-1,232) and still missed the target: urgent bursts filled it, and urgent jobs queued inside it for up to 84 minutes. Priority alone cut the urgent p99 from 81 to 18 minutes. Equities' research paid under every option (p99 2.5 h to 3.9 h, 4.6 h with the slice); futures and options didn't notice. The first prediction held for short jobs; the second held for preemption only. Where the answer flips needs the run-time and urgent-rate sweep (M4). Details in the project README.
- **Sweep, research job length and urgent rate (decided 2026-12-24, before any sweep run):**
  - *Why:* Q2 had research jobs of about an hour and one urgent rate. The prediction that a reserved slice becomes cheaper than preemption is about research jobs that run for hours.
  - *Cost only means something at equal service.* Q2's 256 CPU slice missed the target. The busier urgent work is, the less that slice sits idle, so it looks cheaper exactly when it is failing. So each urgent rate also gets a slice big enough to meet the target. **The target:** at most about 1% of urgent jobs wait more than 6 trace minutes. The preferred option is the cheapest one that meets it.
  - *Trace* (`harness/traces/q2-<length>-u<rate>.json`): Q2's, with three changes. Research jobs have a median of 1, 3 or 6 hours (from a third of the median up to twice it). Research asks for 1.6 times equities' quota instead of 1.2, because at 1.2 two of the three seeds' 6-hour traces came out below 1; with 1.6, every seed asks for at least 1.40 times. 13 trace hours, 6 of warm-up. Urgent work is 2, 4 or 8% of equities' quota, with Q2's job sizes. Futures and options are as in Q2.
  - *Swept one at a time from a middle point:* job length 1, 3 and 6 hours at 4% urgent; urgent rate 2, 4 and 8% at 3 hours; and the corner where preemption should do worst, 6 hours at 8%.
  - *Configurations:* **preempt** on all six traces. **slice** (256 CPU) and a **sized slice** (384, 512 and 768 CPU for 2, 4 and 8% urgent) on the three 3-hour traces only. A slice has its own ClusterQueue, so its urgent waits and idle time don't depend on the research jobs, and the urgent jobs are the same at every length (unit-tested); its figures stand for the other lengths. 12 combinations x 3 seeds = 36 runs, about 25 minutes each.
  - *Answered by:* the share of urgent jobs kept waiting over 6 trace minutes, and cost in CPU-hours over the 7 measured hours: thrown away for preempt, idle for a slice. Equities' queue is never empty, so an hour of either is an hour of research lost. Each run keeps Q2's checks.
  - *Prediction,* from a queue model of equities (billy-notes, `kubernetes/urgent-work-model.md`), replaying 60 seeds of these traces. On Q2's own runs it put the thrown-away work at 444 CPU-hours over three seeds against 498 measured, and idle time within 1%.

    | Cost, CPU-hours (urgent jobs kept waiting) | Preempt | Slice, 256 CPU | Sized slice |
    | --- | --- | --- | --- |
    | 1 h jobs, 4% urgent | 200 (0%) | 1,110 (18%) | 2,910 (1%), 512 CPU |
    | 3 h jobs, 4% urgent | 510 (0%) | as above | as above |
    | 6 h jobs, 4% urgent | 740 (0%) | as above | as above |
    | 3 h jobs, 2% urgent | 250 (0%) | 1,440 (8%) | 2,340 (1%), 384 CPU |
    | 3 h jobs, 8% urgent | 900 (0%) | 440 (49%) | 3,990 (0.4%), 768 CPU |
    | 6 h jobs, 8% urgent | 1,290 (0%) | as above | as above |

    1. *Preemption is the cheapest option that meets the target on all six traces,* by 3 times or more. **This goes against the first prediction** above, that the slice wins once research jobs run for hours.
    2. *Preemption's cost grows with both,* by about 3.6 times from 1 to 6-hour jobs and from 2 to 8% urgent.
    3. *The 256 CPU slice becomes cheaper than preemption at 8% urgent, by failing:* about half of urgent jobs are kept waiting.

    Single seeds vary by about half either way, so 2 is judged on the average of the three seeds.
  - *Would surprise us:* a sized slice costing less than preemption on the average of three seeds, on any trace; or preemption keeping any urgent job waiting over 6 minutes. The first would bring back the original prediction; the second would leave the slice as the only option that meets the target.

- **Sweep result (2026-12-26):** 36 passing runs, three seeds per combination. **Let urgent work evict research.** Preemption met the target on all six traces (no urgent job waited over 3 trace minutes) and threw away 355 to 1,334 CPU-hours a run on average. The slices sized to meet the target left 2,230 to 4,027 idle, 2.5 to 7.7 times as much. Neither surprise happened, and the answer didn't flip with research jobs of up to 6 hours, so the first prediction was wrong. The 256 CPU slice was cheaper only at 8% urgent, where it kept 54% of urgent jobs waiting. Two predictions were only partly right: preemption's lead was 2.5 times, not 3, at 6 h and 4%, and its cost grew by about 3 times with each swept value, not 3.6. Preemption cost more than the model said in all six cases. Details in the project README.

### Q3. Does fair sharing stop the loudest team from winning?

- **Decision:** which fairness mechanism to run (none, weighted fair sharing, or usage-decay admission fair sharing, Slurm-style), and whether the simpler one is enough.
- **Compare:** default scheduler with no Kueue; strict quotas; borrowing with fair sharing; borrowing with admission fair sharing. One team submits 10x more jobs than the others, and one team runs few, long jobs.
- **Answered by:** each team's share of the grid against its entitlement over time (and Jain's index over a window), plus each team's p99 queue wait.
- **Swept:** the loud team's submission rate, and the quiet team's job length.
- **Prediction:** with no Kueue, the loud team's share follows its submission rate. Fair sharing holds shares close to entitlement at any moment but under-serves the team with long jobs. Admission fair sharing corrects that over a window of hours.
- **Would surprise us:** plain fair sharing being as good as admission fair sharing for every swept value. That would make the more complex mechanism not worth running.
- **Setup (decided 2026-12-18, before any Q3 run):**
  - *A trace where the grid is full all day*, or there is nothing to share out. Equities as in Q1 (load 1.2, about 17 jobs an hour). **Options is the loud team:** small, short jobs (1-2 nodes, median 20 minutes) at 1.5 times its quota, about 200 jobs an hour, 10 times equities' count. **Futures is the quiet team:** few, long jobs (4-8 nodes, median 3 hours, up to 6) at 0.9 of its quota, about 3 an hour. Demand adds up to about 7,700 CPU against 6,400. 8 trace hours, as before. About 3 submissions a real second is six times Q2's rate, so a 3-hour trial must pass the grid-keeps-up check first; if it doesn't, Q3 runs at half speed (a trace hour is 2 real minutes).
  - *Five configurations.* **No Kueue:** the same Jobs in three extra namespaces that Kueue and the queue-name guard don't cover, so the default scheduler places pods as they come (the guard on the team namespaces stays on). **Strict** and **borrow** (borrowing with reclaim) as in Q1. **Fair sharing:** borrow plus Kueue's `fairSharing` (preemption strategies `LessThanOrEqualToFinalShare`, `LessThanInitialShare`), weight 1 per team, since a team's share is already measured against its own quota. **Admission fair sharing:** one ClusterQueue for the whole grid with a LocalQueue per team, weighted 1.2, 1 and 1 by entitlement, ordered by usage that decays with a half-life of 2 trace hours.
  - *Admission fair sharing changes two things at once.* Kueue applies it only between LocalQueues of the same ClusterQueue, so it can't run on the three team ClusterQueues; the teams have to share one queue. That queue has no per-team quota and doesn't preempt, so a team gets its share only through the order of admission. Comparing it with fair sharing compares both changes together, and the write-up must say so.
  - *Kueue's clock isn't the trace's.* Usage decay runs in real time, so the half-life is 2 real minutes (2 trace hours) and usage is sampled every 5 real seconds (5 trace minutes) instead of the 5-minute default. The fair-sharing settings are global to Kueue, so the harness rewrites its configuration and restarts it for each configuration, and waits for its webhook.
  - *Without Kueue there are no Workloads*, so the harness also watches Pods. A job starts when its last pod is running; pods that start early hold their nodes while waiting for the rest, and those CPU-hours are recorded as held but idle. *(As run: KWOK runs each early pod for the job's full run time instead of idling it, so those CPU-hours were worked, not idle, and no-Kueue looks better than a real grid would.)*
  - *Each run proves its policy:* no Workload at all in a no-Kueue run; in a fair-sharing run, Kueue reports a weighted share for every ClusterQueue that borrows; in an admission fair-sharing run, each team's LocalQueue reports consumed usage, and the live Kueue configuration has the half-life asked for. Strict and borrow keep Q1's checks.
  - *Answered by:* each team's share against entitlement per trace hour and over the whole run, Jain's index per hour, and each team's p99 wait. "Under-serves the team with long jobs" is futures' share of entitlement over the run.
- **So far (2026-12-22):** one trace shape (futures asking for 0.9 of its quota), three seeds per configuration. Without Kueue the loud team took 143% of its quota and the quiet team got 85% of what it asked for (67% in its worst hour), as predicted. Every Kueue configuration kept all three teams at 93% or more of what they asked for. Fair sharing was the fairest: it didn't under-serve the long-job team (99.5%), so the second prediction was half wrong, and admission fair sharing had nothing to correct. Admission fair sharing did worse than plain fair sharing: equities' 16-node jobs waited up to 6.1 hours, because its one shared queue doesn't preempt and 16 nodes rarely came free at once. That is the "would surprise us" case, and more. Fair sharing's cost was 393 CPU-hours thrown away (212 evictions), against 160 for reclaim alone. The comparison of admission fair sharing changes two things at once (one shared queue, no preemption) and can't separate them. The prediction about long jobs needs the quiet team asking for more than its quota, in the M4 sweep. Details in the project README.
- **Sweep Q3a, the quiet team over its quota (decided 2026-12-22, before any Q3a run):**
  - *Why:* in Q3, futures asked for 0.9 of its quota, so it was seldom over its share and fair sharing had no reason to evict it. The prediction that fair sharing under-serves the team with long jobs is about a team that *is* over its share. So futures asks for 1.2 times its quota here, and its job length is swept.
  - *Trace* (`harness/traces/q3a-*.json`): Q3's, except futures at load 1.2, with jobs of median 1, 3 and 6 hours (from a third of the median up to twice it; 4-8 nodes as before). That is about 130, 45 and 25 futures jobs a seed. Demand adds up to about 8,300 CPU against 6,400. 12 trace hours with 2 of warm-up, so that 6-hour jobs can reach a steady state; all three values use the same length.
  - *Configurations:* reclaim, fair sharing and admission fair sharing, as in Q3. No Kueue and strict quotas are left out: Q3 settled that without Kueue the loud team wins, and "of what it asked" already measures each team against its quota. 3 lengths x 3 configurations x 3 seeds = 27 runs, about 25-30 minutes each.
  - *Prediction:* fair sharing evicts futures' jobs whenever futures is over its share, and each eviction throws away more as the jobs get longer. So futures gets less of what it asked for under fair sharing as its jobs lengthen, falling below 90% at 6 hours, while reclaim and admission fair sharing (which never evicts) stay above it. Equities and options are unaffected by the sweep.
  - *Would surprise us:* fair sharing still serving futures as well as admission fair sharing at 6 hours. Then the prediction was wrong, not just untested, and the simpler mechanism wins across the sweep.
  - *Answered by:* futures' share of what it asked for, over the run and in its worst hour, its p99 wait and its CPU-hours thrown away, per configuration and length. Each run keeps Q3's checks.
- **Q3a so far (2026-12-23):** three seeds per configuration and length, 27 passing runs. The prediction was wrong at 1 and 3 hours: fair sharing gave futures 96 and 97% of what it asked for, the same as reclaim. At 6 hours it gave 98%, but there the test was weak: the seeds' actual loads were 1.08, 1.30 and 0.85 times quota, and futures was over its quota for 45, 37 and 0% of the window. Evictions take what a team borrowed, not its quota, so they cost repeated work rather than share. Fair sharing threw away 1.4 to 2 times as much as reclaim. Admission fair sharing served futures as well or slightly better (96-99%) and threw nothing away, but left the loud team at 87-92% of what it was owed. So reclaim alone was enough here. Details in the project README.
- **Sweep Q3b, the loud team submits faster (decided 2026-12-26, before any Q3b run):**
  - *Why:* Q3 had the loud team at one rate, about 200 jobs an hour. The prediction that its share follows its submission rate without Kueue, and that quotas stop that, needs more than one.
  - *Trace:* Q3's, with options submitting once, twice and three times as fast (`harness/traces/q3.json`, `q3b-2x.json`, `q3b-3x.json`), so it asks for 1.5, 3 and 4.5 times its quota. That is about 11, 22 and 33 times as many jobs as equities. The other teams' jobs are exactly the same at every rate (unit-tested). Futures still asks for about 0.9 of its quota and equities for 1.2.
  - *Not faster than three times:* a team can hold at most its quota plus 1,600 CPU, so options' backlog drains slowly once submissions stop. At four times the rate the last job would finish at about 31.8 real minutes, and the harness gives up at 32.
  - *Configurations:* no Kueue, reclaim, fair sharing and admission fair sharing. Strict quotas are left out: options can't exceed its quota there at any rate. **Q3's 12 passing runs are the first point.** Their configurations, manifests and trace haven't changed since; the harness has, slightly, so their metrics are recomputed from the saved jobs. New: 2 rates x 4 configurations x 3 seeds = 24 runs, about 20 to 30 minutes each, 10 hours in all.
  - *First, a trial:* at three times the rate the harness submits about 10 jobs a real second, against Q3's 3.7. The first two runs are no Kueue and fair sharing at that rate, seed 1. If either fails `submitted-on-time` or `grid-keeps-up`, the sweep stops there. The fallback is half speed (a trace hour is 2 real minutes), and then Q3's point has to be rerun too.
  - *Answered by:* options' share of its quota, and what futures and equities got of what they asked for, over the run and in the worst hour, plus CPU-hours thrown away. Each run keeps Q3's checks.
  - *Prediction,* from a model of all four configurations (billy-notes, `kubernetes/loud-team-model.md`) on the same three seeds. On Q3's own runs its shares were mostly within 2 points of the measured averages and at most 7 out, except futures' worst hour without Kueue (83% against 73% measured). Averages of three seeds:

    | | No Kueue | Reclaim | Fair sharing | Admission fair sharing |
    | --- | --- | --- | --- | --- |
    | Options, share of its quota, at 1x / 2x / 3x | 134 / 190 / 222% | 131 / 137 / 138% | 127 / 129 / 129% | 125 / 135 / 130% |
    | Futures, of what it asked | 90 / 58 / 43% | 99 / 99 / 99% | 99 / 99 / 99% | 98 / 98 / 98% |
    | Equities, of what it asked | 97 / 72 / 52% | 98 / 97 / 97% | 99 / 100 / 99% | 94 / 91 / 96% |
    | Equities, worst hour | 90 / 62 / 43% | 95 / 94 / 93% | 99 / 99 / 99% | 84 / 78 / 87% |

    1. *Without Kueue the loud team's share keeps climbing with its rate,* and at three times the rate the other two get about half of what they ask for.
    2. *With any Kueue configuration the rate hardly matters.* At 1x options already asks for more than it can get, so submitting faster only makes its own queue longer. Futures and equities stay above 95% under reclaim and fair sharing.
    3. *Admission fair sharing stays the worst of the three for equities,* at 90 to 96%, because its large jobs wait behind small ones. The three seeds vary too much to predict a trend; over 20 seeds the model has it 1 to 3 points lower at the faster rates than at 1x.
    4. *Work thrown away doesn't grow with the rate:* about Q3's averages, 140 CPU-hours a run for reclaim and 390 for fair sharing. The model gives half those figures but shows no trend.

  - *Would surprise us:* futures or equities falling below 90% of what they asked for under reclaim or fair sharing, at any rate. Then quotas alone don't hold back a loud team, which would change the answer to Q3. Or admission fair sharing serving equities as well as fair sharing at three times the rate, or the quiet teams keeping more than 75% without Kueue there.

- **Q3b result (2026-12-27):** 24 passing runs, plus Q3's 12 as the first point. **Submitting faster gets the loud team nothing once there are quotas; without Kueue it takes the grid.** At 1x, 2x and 3x the rate, options' share of its quota was 140, 209 and 247% without Kueue, against 127, 129 and 130% under reclaim and 124, 127 and 127% under fair sharing. Futures and equities got 28 and 41% of what they asked for without Kueue at 3x, and at least 97% in every reclaim and fair-sharing run. None of the surprises happened. Two figures were off: no Kueue was worse than predicted (futures 28% against 43%), because the default scheduler mostly starts the newest pods and the model picked at random; and admission fair sharing gave equities 87% at 3x, below the predicted 90 to 96%. The 60x time scale may exaggerate the first. Details in the project README.

### Real backtest: do the simulated jobs behave like real ones?

- **Why:** Q1 to Q3 rest on simulated jobs. Each has a fixed run time, runs at the same speed however busy the grid is, and loses everything when it is evicted. A real parameter sweep is an Indexed Job of many tasks, and may break all three. If it does, this says which answers move.
- **Decision:** how a researcher should divide a sweep into tasks, and whether K1's thrown-away figures can be used as they are.
- **Setup (decided 2026-12-28, before any real run):**
  - *Data:* one public day, `12302019.NASDAQ_ITCH50.gz` (3.5 GB compressed). It is streamed from the start and cut off after 10:30, probably under 1 GB, and not kept. Kept: the 18 symbols with the most order messages between 09:30 and 10:30, one file each, on the kind worker. The data isn't committed; the script that makes it is, with the files' checksums in every result.
  - *Backtest:* a toy, in Python's standard library. It rebuilds one symbol's order book and trades against moves of the mid price away from its moving average, with two parameters. Whether it makes money isn't reported.
  - *Total work is the same in every run:* 72 parameter settings on all 18 symbols, 720 CPU-seconds on an idle laptop. The time window is trimmed once, before any run, so that one setting on all symbols takes 10 seconds.
  - *Where:* the `real` flavor on the kind worker, one CPU and 512 MiB a task, through the team queues. Each team's `real` quota goes from 1 to 2 CPU for these runs, so a team can borrow up to 6. Real time, not 60x. Only the grid cluster runs.
  - *As built (2026-12-28, before any run; the predictions below are unchanged):*
    - The window ends at 10:22: 5.5 million messages, about 9 to 10 seconds a setting. The download was 918 MB.
    - Each task also loads its data, about 2.5 seconds for all 18 symbols. The model left this out, so prediction 4 is probably too kind to short tasks. It is measured on its own (`load_mean_s`).
    - The busiest symbol (QQQ) has 2.17 times the average messages; the model assumed 1.92, from before the open.
- **Part 1, shape and speed:** the sweep as 18 tasks, 1, 3 or 6 at a time, divided *by parameter* (4 settings on every symbol, so tasks are equal) or *by symbol* (every setting on one symbol, so they aren't). 3 x 2 x 3 repeats = 18 runs.
- **Part 2, eviction:** 6 at a time, divided by parameter into 72, 18 or 6 tasks (10, 40 or 120 CPU-seconds each). Equities runs the sweep on 4 borrowed CPUs, with reclaim on. Futures then asks for its 2 CPUs back, 75, 90 or 105 seconds in, one time per repeat. 3 x 3 = 9 runs, plus 6 uninterrupted runs at 72 and 6 tasks (part 1 has those for 18). **33 runs in all, about 4 hours.**
- **Answered by:** task run times and the time the whole sweep takes; pod-seconds lost to the eviction, as a share of those run until then; and finished tasks that ran again (there should be none).
- **Each run proves its setup:** every pod on the kind worker and the `real` flavor; the intended number running at once; the same results from every task whatever the division; in part 2, exactly one eviction, for `InCohortReclamation`, and none in the others.
- **Prediction,** from a small model (billy-notes, `kubernetes/backtest-task-length.md`). Its inputs are the prototype's speed, about 550,000 messages a second, the symbols' message counts before the open on the same day, a guess of 2 seconds to start a pod, and a guess at the slowdown in 1:

    1. *Real tasks slow each other down.* Against one at a time, a task takes about 1.07 times as long with 3 running and 1.4 times (1.2 to 1.6) with 6, because the laptop has 4 cores with two threads each. The simulated jobs don't do this.
    2. *Dividing by symbol leaves stragglers.* The longest task is about twice the average one. With 6 at a time the sweep takes about 210 seconds (190 to 235), against 175 divided by parameter. One at a time there is no difference.
    3. *An evicted sweep loses only the tasks that were running.* The simulated jobs lose all of it:

       | Tasks | Uninterrupted | Lost, of the pod-seconds run so far |
       | --- | --- | --- |
       | 72 of 10 s | 190 s | 11% |
       | 18 of 40 s | 175 s | 34% |
       | 6 of 120 s | 170 s | 100% |

    4. *Short tasks cost little.* 72 tasks take about 13% longer than 6 when nothing is evicted. If 2 seconds a task is right, the best length is the square root of (2 x start-up time x time between evictions): about 5 minutes for a job evicted every 6 hours.

- **If 3 holds,** the CPU-hours thrown away in Q1 to Q3 are an upper limit for sweeps of short tasks, and eviction looks better still against a reserved slice in Q2.
- **Would surprise us:** Kueue or the Job controller running finished tasks again after an eviction, which would make the simulated jobs right; 6 at a time finishing no sooner than 3; or the 72-task sweep losing more than 25% to an eviction.
- **Result (2026-12-29, 33 runs, all passed;** full tables in the project README**):**
    1. *Slowdown:* 1.20 times with 3 at once (predicted 1.07, too low) and 1.41 to 1.48 with 6 (predicted 1.4).
    2. *Stragglers:* wrong. By symbol took 163 s against 169 by parameter, because the busiest symbols started first; the model assumed a random order.
    3. *Eviction:* right. It lost 14, 36 and 100% of the work so far for 72, 18 and 6 tasks. One task that ended 0.17 s before the eviction ran again, one of the listed surprises; tasks must be safe to run twice.
    4. *Short tasks:* wrong. 72 tasks took 53% longer than 6. A task costs about 8 seconds of overhead, not 2, so the best length for a job evicted every 6 hours is about 10 minutes.
    - **Decision:** tasks of minutes, longest first. The thrown-away figures in Q1 to Q3 are an upper limit for sweeps, and right for one long job without checkpoints.
- **What it won't show:** real clusters' start-up times (image pulls, remote data), sweeps bigger than one node, or speeds that hold for bare metal. The runs are on WSL2 and are labelled so (NFR-15).

## Model

| Thing | In K1 |
| --- | --- |
| Teams | `equities`, `futures`, `options`: one namespace and one LocalQueue each |
| Grid | One cohort, `research`, with one ClusterQueue per team |
| Capacity | ResourceFlavors: `sim-cpu` and `sim-gpu` (KWOK nodes, the scale grid) and `real` (kind worker, runs real containers) |
| Jobs | Kubernetes Jobs (Indexed for sweeps); simulated jobs carry their run time as a KWOK annotation |
| Priority | WorkloadPriorityClasses: `pre-open-urgent` > `research` > `backfill` |

## User stories

- As a **platform lead**, I can say whether to turn on borrowing, how to serve urgent work, and which fairness mechanism to run, and point at the runs that back each answer.
- As a **researcher**, I submit to my team's queue and my job either runs or waits with a reason I can see; it never fails just because the grid is busy.
- As a **reviewer**, every number in the README comes from a recorded run tied to a commit, with a check that the policy it claims to test applied.

## Functional requirements

### M1. Grid and queues (plumbing)

| ID | Requirement | Priority | Status |
| --- | --- | --- | --- |
| K1-01 | `make k1-up` creates a kind cluster (`cluster/kind/grid.yaml`) and installs pinned Kueue and KWOK; `make k1-down` deletes it. | Must | **Done**: `scripts/up.sh`, about 1.5-3.5 min from scratch; validated 2026-11-24 by `make k1-verify` (17/17, three runs on a rebuilt cluster, WSL2), checks `kueue-ready`, `kwok-ready` |
| K1-02 | KWOK simulates a configurable grid (`K1_CPU_NODES`, `K1_GPU_NODES`; default 200 CPU nodes and 16 GPU nodes), labelled and tainted so only grid workloads land on them. | Must | **Done**: `scripts/nodes.sh`; check `kwok-nodes`, plus `no-daemonsets-on-fake-nodes` |
| K1-03 | Simulated pods complete after the duration in their `pod-complete.stage.kwok.x-k8s.io/delay` annotation, so jobs have run times without using CPU. | Must | **Done**: `manifests/kwok-stages.yaml`; check `sim-run-time` (15 s asked, 15 s run) |
| K1-04 | Three team namespaces, each with a LocalQueue pointing at its team's ClusterQueue; the three ClusterQueues share the `research` cohort, with nominal quotas for `cpu`, `memory` and `nvidia.com/gpu`. | Must | **Done**: `manifests/cluster-queues.yaml`, `teams.yaml`; checks `queues-active`, `team-job-admitted` x3 |
| K1-05 | A team can borrow idle quota from the cohort up to a `borrowingLimit`; a job that would exceed it waits. | Must | **Done**: checks `borrow-idle-quota` (800 CPU borrowed), `owner-uses-own-quota`, `borrowing-limit-holds` (Kueue: 128 more CPU needed) |
| K1-06 | A Job in a team namespace without a queue name is rejected at admission (ValidatingAdmissionPolicy), so nothing bypasses the quotas. Negative and positive control. | Must | **Done**: `manifests/queue-policy.yaml`; checks `policy-rejects-unqueued-job`, `policy-rejects-bare-pod` (as cluster admin), `policy-ignores-other-namespaces` |
| K1-07 | `make k1-verify` checks the above on a running cluster and prints one `check=... result=pass/fail` line per check. | Must | **Done**: `scripts/verify.sh`, output in `results/verify-*.txt` |
| K1-08 | The `real` flavor maps to a kind worker, so a small job runs a real container through the same queues. | Should | **Done**: check `real-job-on-real-flavor` (busybox on the kind worker through the `futures` queue) |

### M2. Measurement harness

Built before any new policy, so the first comparison (strict quotas against borrowing, Q1) can run as soon as it exists.

| ID | Requirement | Priority | Status |
| --- | --- | --- | --- |
| K1-30 | A load generator submits jobs per team from a seeded trace (arrival rate, size and run-time distributions per team, a loud team, an urgent stream). The trace parameters and seed are saved with the results. | Must | **Done**: `harness/tracegen.py`, `traces/q1.json`; trace, parameters and seed saved in each run. `traces/q2.json` adds the urgent stream (Q2). `traces/q3.json` adds the loud and quiet teams (Q3) |
| K1-31 | Per run, derived by script from the API objects' timestamps (not from dashboards): queue wait p50/p99/max per team and priority, utilisation over time, each team's share against entitlement over time and Jain's index, CPU-hours thrown away by preemption, CPU-hours of reserved capacity left idle, jobs completed. | Must | **Done**: `harness/observe.py`, `metrics.py`; `make k1-run`, output in `results/m2/`. Jain's index is per one-hour window |
| K1-34 | A run fails if the policy it claims to test didn't apply: no workload borrowed in a borrowing run, no eviction in a preemption run, shares unchanged when fair sharing is on (LAB-15). | Must | **Done**: `harness/checks.py` covers borrowing, strict quotas, evictions and their reasons, reclaim (owed jobs start within 4 s; required evictions were dropped because they depend on the trace), priorities, urgent work on time and the slice's cap; runs that fail are left out by `make k1-compare`. Q3 adds no-Kueue (no Workloads), fair-sharing (Kueue reports a weighted share) and admission fair-sharing (every team's LocalQueue reports usage; live Kueue configuration as asked) checks |
| K1-36 | The metric scripts are tested on a hand-made set of workloads whose answers are known (for example one job waiting exactly 60 s), so a wrong metric fails a test, not a conclusion. | Must | **Done**: `harness/harness_test.py`, run by `make test` |

### M3. Configurations under test

Each configuration is added when a question needs it, not as a feature in its own right.

| ID | Requirement | For | Priority | Status |
| --- | --- | --- | --- | --- |
| K1-10 | WorkloadPriorityClasses `pre-open-urgent`, `research` and `backfill`. | Q2 | Must | **Done**: `manifests/priority-classes.yaml` (1000, 100, 10), installed by `scripts/up.sh`; set per job by the Job label, checked per run (`policy-priorities`). `backfill` is defined but no trace uses it yet |
| K1-11 | Reclaim of lent quota by preempting the borrower (`reclaimWithinCohort`), with reclaim time recorded. | Q1 | Must | **Done**: `harness/configs/reclaim.json`; reclaim wait recorded (`reclaim_wait_h`) and checked (`policy-reclaim-on-time`) |
| K1-12 | Urgent work preempts lower priority within a team (`withinClusterQueue: LowerPriority`). | Q2 | Must | **Done**: `harness/configs/preempt.json`; every eviction must be `InClusterQueue` and every urgent job that fits once research is evicted must start within 4 s (`policy-urgent-on-time`) |
| K1-13 | A reserved slice for urgent work, as an alternative to K1-12. | Q2 | Must | **Done**: `manifests/urgent-slice.yaml` and `harness/configs/slice.json` (256 CPU carved out of equities' 2400, lending nothing); research must stay within 2,144 CPU (`policy-tier-cap`) and urgent jobs that fit in the slice must start within 4 s |
| K1-14 | Preempted jobs requeue and complete; none are lost (checked per run). | Q1, Q2 | Must | **Done**: `all-jobs-finished` in every run. Reclaim: all 18 evicted jobs in `results/m3/` (22 evictions) finished. Urgent preemption: all 40 evicted research jobs in `results/m3-q2/` (48 evictions) finished |
| K1-20 | Fair sharing across the cohort with per-team weights. | Q3 | Must | **Done**: `harness/configs/fairshare.json` (reclaim plus Kueue's `fairSharing`, weight 1 per team); checked per run (`policy-fair-sharing`) |
| K1-21 | Usage-decay admission fair sharing (`admissionFairSharing`). | Q3 | Must | **Done**: `harness/configs/afs.json`, `manifests/afs-grid.yaml` (one ClusterQueue, LocalQueues weighted 1.2, 1, 1, half-life 2 trace hours); checked per run (`policy-admission-fair-sharing`, `kueue-config-unchanged`) |
| K1-37 | A configuration with no Kueue (default scheduler) for the same trace. | Q3 | Must | **Done**: `harness/configs/no-kueue.json`, `manifests/no-kueue.yaml`; jobs timed from their pods; checked per run (`policy-no-kueue`) |

### M4. Experiments

| ID | Requirement | Priority | Status |
| --- | --- | --- | --- |
| K1-32 | Each question's configurations run against the same trace, one change at a time (NFR-13). | Must | **Done**: strict, borrowing and reclaim for Q1 (`results/m3/`); baseline, priority, preempt and slice for Q2 (`results/m3-q2/`); no Kueue, strict, reclaim, fair sharing and admission fair sharing for Q3 (`results/m3-q3/`); reclaim, fair sharing and admission fair sharing for sweep Q3a (`results/m4-q3a-*/`); strict, borrowing and reclaim for Q1's rush sweep (`results/m4-q1-rush-*/`); preempt and two slice sizes for Q2's sweep (`results/m4-q2-*/`); no Kueue, reclaim, fair sharing and admission fair sharing for sweep Q3b (`results/m4-q3b-*/`) |
| K1-33 | Each configuration runs 3 or more times with different seeds; results are medians with spread (NFR-11). | Must | **Done**: 3 seeds each for Q1's three configurations, Q2's four and Q3's five, and for each of the nine combinations in sweep Q3a and in Q1's rush sweep, for each of the twelve in Q2's sweep, and for each of the eight new ones in sweep Q3b |
| K1-35 | Each question's swept parameter is run at 3 or more values, so the write-up can say where the answer flips, if it does. | Must | **Done**: futures' job length for Q3 (1, 3 and 6 h, `results/m4-q3a-*/`): no flip at 1 and 3 h, weakly tested at 6 h. Q1's borrower job length ahead of a pre-open rush (1, 3 and 6 h, `results/m4-q1-rush-*/`): no flip. Q2's research job length (1, 3 and 6 h) and urgent rate (2, 4 and 8%, `results/m4-q2-*/`): no flip among options that meet the target. Q3's loud-team rate (1, 2 and 3 times, `results/m3-q3/` and `results/m4-q3b-*/`): no flip |
| K1-38 | Each question's result is written next to its prediction, saying whether the prediction held. | Must | **Done**: Q1, Q2 and Q3, each on one trace shape, sweeps Q3a and Q3b, Q1's rush sweep and Q2's sweep, in the project README |
| K1-39 | The recommended settings (lending, reclaim and urgent eviction) run together on one trace, against each alone and neither, to show whether their costs add up. | Should | **Done** (2026-12-30): together they throw away 0.69 of the two apart, added up (0.51 to 1.04 by seed), with no late urgent job; `harness/traces/all-3h-u4.json`, five seeds of four configurations |

### M5. Real workload

| ID | Requirement | Priority | Status |
| --- | --- | --- | --- |
| K1-40 | A parameter-sweep backtest (Indexed Job) over a slice of the public Nasdaq ITCH 5.0 sample file runs on the `real` flavor through a team queue, to check the simulated job shapes against a real one. | Should | **Done** (2026-12-29): 33 runs, all passed. Sweeps of short tasks lose far less to an eviction than the simulated jobs do |
| K1-41 | When the C++ order book exists, the backtest uses it. | Could | Planned |
| K1-22 | Multi-worker jobs (JobSet) admitted all-or-nothing (`waitForPodsReady`), with the default scheduler's partial-allocation deadlock shown. Known behaviour, so a demonstration, not a question. | Could | Planned |

### M6. Writeup

| ID | Requirement | Priority | Status |
| --- | --- | --- | --- |
| K1-50 | Project README: the three questions, predictions, method, results against predictions, caveats, and the decision each result supports (NFR-60). | Must | **Done** (2026-12-29): the README tells the whole story; the experiments and the harness each have their own file |
| K1-51 | Blog post arguing that a shared grid's fairness is measured, not configured, with Q1-Q3 as the evidence, and saying where the answers would change. | Should | Planned |

## Acceptance criteria

K1 is done when every **Must** above is *Done*, and the README answers Q1-Q3 from recorded runs: for each question, the measured answer, the prediction it confirms or contradicts, the swept parameter's effect, and a check that each policy applied.

## Environment

Queue wait, fairness and utilisation here are *logical* measures: KWOK pods use no CPU, so these numbers depend on the policies and the trace, not on the host. Results from WSL2 are therefore valid for K1 core, labelled with their environment (NFR-10). What doesn't carry over: scheduler and controller latency at real scale, and the cost of preempting a real process (checkpoints, partial output). Control-plane throughput is host-dependent and belongs to K1a, which publishes from bare metal.

## Depth projects (after the core)

| Project | Scope |
| --- | --- |
| K1a Scheduling at scale | 100k short jobs: scheduler throughput, API server and etcd load, Job controller lag; one pod per task vs Indexed Jobs vs JobSet vs batching inside long-lived workers. Bare metal for published numbers. |
| K1b Scheduler plugin (Go) | Score nodes by cached tick-data partitions, or bin-pack large jobs; measured on KWOK against the default scorer. |
| K1c Data path | Tick data as Parquet in MinIO, a node-local cache, backtest throughput cold vs warm, interaction with K1b. |
| K1d Elastic capacity | Cluster autoscaler with its KWOK provider; a preemptible tier with checkpoint and resume; wasted work measured. |

Each gets its own decision questions here when it starts.

## Out of scope

- Real market data beyond the public ITCH sample, and any trading logic beyond a toy backtest.
- MultiKueue and multi-cluster dispatch: that's K2.
- Topology-aware scheduling: noted for K1a if node count makes it relevant.
