# K1 experiments in detail

Every comparison in the order it was run, question by question, with its predictions, its runs and what it doesn't show. The short version is in the [README](README.md); how the runs are made and checked is in [HARNESS.md](HARNESS.md).

Times are trace time unless a real time is named: a trace hour is a real minute (a trace minute is a real second). The backtest is the exception and runs in real time.

- **Q1, lending:** [strict quotas against borrowing](#first-look-strict-quotas-against-borrowing), [with reclaim](#with-reclaim-lenders-taking-their-quota-back), [ahead of a pre-open rush](#sweep-lending-ahead-of-a-pre-open-rush)
- **Q2, urgent work:** [four ways to treat it](#one-trace-shape-four-ways-to-treat-urgent-work), [longer jobs, more urgent work](#q2-sweep-longer-research-jobs-more-urgent-work)
- **Q3, the loud team:** [five configurations](#one-trace-shape-five-configurations), [the quiet team over its quota](#sweep-q3a-the-quiet-team-asks-for-more-than-its-quota), [the loud team submits faster](#sweep-q3b-the-loud-team-submits-faster)
- **All together:** [lending, reclaim and urgent eviction at once](#all-together-lending-reclaim-and-urgent-eviction-at-once)
- **The simulation:** [a real backtest](#the-real-backtest-do-the-simulated-jobs-behave-like-real-ones)

## Q1: should teams lend idle quota?

### First look: strict quotas against borrowing

**On this trace, borrowing helped the busy team a lot and cost the lenders almost nothing. Both of the predictions tested here were wrong.** This was the first comparison, before reclaim was built and before the borrower's job length was swept; both follow.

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

**What this doesn't show.** The grid was never under sustained pressure. With busier lenders, or a borrower running a few large, long jobs, the predicted harm could still appear; that's what the sweep ahead of a pre-open rush, below, is for. Bursts make the lenders' actual load vary by seed (futures 0.24 to 0.69 of its quota). With 41 to 143 jobs per team and run, p99 is close to the single worst wait.

The full table comes from `make k1-compare`. The runs are in `results/m2/`, all from commit `8cb0a99`.

### With reclaim: lenders taking their quota back

**Reclaim works, and on this trace it changes almost nothing.** When a team wanted back quota it had lent, its job started within 2 s (2 trace minutes) instead of up to 12. That cost the borrower 0-17 evictions a run, and under 0.4% of the CPU-hours it ran was thrown away. Everything else, including the lenders' p99 wait, came out the same as borrowing without reclaim, because the lenders' long waits came from their own bursts, which reclaim can't help.

Reclaim is `reclaimWithinCohort: Any` (`harness/configs/reclaim.json`), on the same three traces as above. Cells are the median of three seeds (min to max).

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
| With reclaim, the lender's p99 wait stays close to the strict baseline | **Moot here.** Borrowing alone already left it below the strict baseline (see the first look above), and reclaim kept it there. The options difference between the last two columns is run-to-run noise: it shows on seed 2, where nothing was evicted |
| With reclaim, the cost moves to thrown-away borrowed work | **Right, and small.** Kueue evicted borrowed jobs that had run only 0-7 trace minutes, so little work was lost. The 22 evictions hit 18 jobs (some twice); all 18 requeued and finished |
| Would surprise us: the lender's p99 wait rising noticeably even with reclaim | **Didn't happen** |

**Why reclaim barely shows.** Most of the lenders' long waits came when they were themselves over quota, for example options at 3,488 CPU against its 2,000 on seed 2. Reclaim only gives a team back its *own* share, so those jobs waited under every policy that lends. On seed 2 no lender ever wanted its own share back while it was lent, and Kueue rightly evicted nothing.

**What this doesn't show.** As in the first look, the grid was seldom full and the borrower's jobs were short (median 1 h), so a lender kept waiting without reclaim lost at most 12 minutes. The M4 sweep, below, tests that with a busier grid.

The runs are in `results/m3/`: strict and borrowing on all three seeds and reclaim on seed 3 from commit `b3181e7`, and reclaim on seeds 1 and 2 from `05d7b67`. Between the two commits only the checks changed (see [How a run is measured](HARNESS.md#how-a-run-is-measured)), so the runs themselves are the same. Two earlier reclaim runs on seeds 1 and 2 failed the grid-keeps-up check and are kept there, left out of the table (see [Findings](HARNESS.md#findings)).

### Sweep: lending ahead of a pre-open rush

**Lend idle quota, and turn on reclaim.** Lending raised grid use from about 68% to 82%. On its own it made the lenders' rush wait longer than strict quotas did in 7 of 9 comparisons. With reclaim the rush waited less than under strict quotas in all 9, and grid use stayed as high. The price is repeated work, mostly the borrower's (86-99% of it in 8 of 9 runs), and it tends to grow with the borrower's job length: equal to 3% of what equities ran with 1-hour jobs and 8% with 6-hour jobs (medians).

Equities, the borrower, asks for 1.6 times its quota all day. Futures and options are quiet, then both rush at 1.5 times quota from hour 10 to 12 (`harness/traces/q1-rush-*.json`). Equities' job length is swept. Cells are the median of three seeds (min to max), over the 7 trace hours after warm-up; rush figures are for both lenders' rush jobs together, 120 to 130 a run.

| Equities' jobs | | Strict | Borrowing | Borrowing + reclaim |
| --- | --- | --- | --- | --- |
| 1 h | Rush, mean wait | 0.13 h (0.10 to 0.50) | 0.22 h (0.17 to 0.47) | 0.11 h (0.09 to 0.42) |
| | Rush jobs kept waiting over 6 min | 37% (14 to 55) | 42% (36 to 51) | 22% (10 to 39) |
| | Grid utilisation | 67% | 82% | 82% |
| | Equities, mean wait | 2.2 h | 0.5 h | 0.6 h |
| | Thrown away, CPU-hours | none | none | 620 (321 to 647) |
| 3 h | Rush, mean wait | 0.16 h (0.09 to 0.43) | 0.26 h (0.15 to 0.73) | 0.13 h (0.08 to 0.40) |
| | Rush jobs kept waiting over 6 min | 42% (12 to 52) | 42% (33 to 86) | 27% (16 to 45) |
| | Grid utilisation | 68% | 82% | 82% |
| | Equities, mean wait | 2.0 h | 0.2 h | 0.2 h |
| | Thrown away, CPU-hours | none | none | 795 (391 to 1,706) |
| 6 h | Rush, mean wait | 0.15 h (0.10 to 0.46) | 0.24 h (0.10 to 0.83) | 0.12 h (0.07 to 0.38) |
| | Rush jobs kept waiting over 6 min | 40% (18 to 54) | 44% (23 to 81) | 28% (13 to 32) |
| | Grid utilisation | 68% | 82% | 82% |
| | Equities, mean wait | 1.7 h | 0.2 h | 0.2 h |
| | Thrown away, CPU-hours | none | none | 1,758 (254 to 2,368) |

Seeds differ more than policies do, so compare each seed with itself. Change in the rush's mean wait against strict quotas, in hours, for seeds 1, 2 and 3:

| Equities' jobs | Borrowing | Borrowing + reclaim |
| --- | --- | --- |
| 1 h | +0.08, -0.03, +0.07 | -0.02, -0.08, -0.01 |
| 3 h | +0.10, +0.30, +0.06 | -0.04, -0.03, -0.01 |
| 6 h | +0.09, +0.36, 0.00 | -0.03, -0.08, -0.03 |

| Prediction | Result |
| --- | --- |
| Borrowing alone makes the rush wait longer than strict quotas do | **Right in 7 of 9 pairs.** Seed 2 went the other way with 1-hour jobs. Seed 3 tied with 6-hour jobs, as the model expected |
| More so as the borrower's jobs lengthen | **Partly.** Averaged over seeds the extra wait was 0.04 h with 1-hour jobs, then 0.15 h with both 3 and 6-hour jobs |
| Reclaim brings the rush back to strict quotas or slightly better, and keeps the utilisation | **Right.** Better in all 9 pairs, by 0.01 to 0.08 h, with utilisation within half a point of borrowing alone |
| Reclaim's cost grows with job length: 350, 860 and 1,550 CPU-hours | **Right on average:** 529, 964 and 1,460. Seeds vary a lot, and on seed 3 the 6-hour jobs cost the least |
| Would surprise us: the rush waiting longer with reclaim than under strict quotas | **Didn't happen** |
| Would surprise us: borrowing alone not hurting the rush at 3 and 6 hours | **Didn't happen.** It hurt in 5 of 6 pairs |
| *From Q1's first prediction:* utilisation up 15-30% | **Right on this trace:** up 16-24% relative to strict quotas |
| *From Q1's first prediction:* without reclaim, the lender's longest waits grow to about the borrower's job length | **Wrong again.** The longest rush wait was 1.2 to 3.7 h with borrowing and 1.2 to 3.2 h with strict quotas, whatever the job length |

**The borrower gains too.** Even counting requeueing and redone work, equities' jobs finished sooner with reclaim than under strict quotas in every seed: a mean delay of 0.6, 0.4 and 0.9 h against 2.3, 2.0 and 1.7 h. Leaving out the thrown-away work, a check added after seeing the results, the grid still did 6 to 16 points more useful work than under strict quotas.

**Why borrowing alone hurts less than a job length.** A lender waits for the next few of equities' jobs to finish, not for a whole one.

**What reclaim can't fix.** The longest waits, up to 3 hours, are of jobs over their own team's quota during the rush. Every job owed its own team's quota started within 3 trace minutes. Reclaim only returns a team's own share; the rest need more capacity, a smaller rush or priorities.

**The queue model held up.** Replaying the same three traces through it, unchanged since the prediction, its rush mean wait averaged over seeds is within 0.02 h of the grid's under strict quotas and reclaim. It is 0.05 to 0.10 h too high for borrowing alone, and it put the thrown-away work 10-28% too low.

**What this doesn't show.** One rush shape and size, invented traces, three seeds, and jobs without checkpoints. Checkpointing would make reclaim cheaper.

All 27 runs passed at the first attempt except one stopped partway and redone. They are in `results/m4-q1-rush-{1h,3h,6h}/`, all from commit `63fac9a`. The rush figures come from `python3 harness/rush.py results/m4-q1-rush-*`.

## Q2: what urgent work costs

### One trace shape: four ways to treat urgent work

**Preemption won: urgent jobs started within 3 trace minutes, and it cost a ninth of what the reserved slice did. The slice also missed the target.** A 256 CPU slice is about 2.5 times the average urgent load, but urgent work comes in bursts. When it was full, urgent jobs queued inside it for up to 84 minutes. Both ways, equities' own research work pays; the other teams don't notice.

Urgent work is a stream of 1-8 node, 5-30 minute jobs for equities only, about 4% of its quota on average (`harness/traces/q2.json`). Quotas are strict underneath, so the four configurations differ only in how urgent work is treated (`harness/configs/`). Cells are the median of three seeds (min to max), over the 7 trace hours after warm-up.

| | Baseline | Priority | Preempt | Slice |
| --- | --- | --- | --- | --- |
| What changes | nothing: first come, first served | urgent jumps the queue (`pre-open-urgent`) | and evicts research (`withinClusterQueue: LowerPriority`) | 256 CPU of equities' 2400 held for urgent work, no priority |
| Urgent p99 wait | 81 min (69 to 99) | 18 min (17 to 28) | 2 min (1 to 3) | 21 min (8 to 84) |
| Equities research p99 wait | 2.5 h (1.8 to 4.2) | 3.9 h (2.3 to 5.3) | 3.9 h (2.4 to 4.9) | 4.6 h (3.3 to 5.7) |
| Cost, CPU-hours | none | none | 130 (67 to 301) thrown away | 1,169 (644 to 1,232) left idle |
| Research jobs evicted | none | none | 14, 17, 9 jobs per seed (17, 22, 9 evictions) | none |
| Grid utilisation | 71% (61 to 76) | 70% (61 to 76) | 71% (61 to 76) | 68% (60 to 75) |

Futures and options waited the same under all four configurations, to within a trace minute. The waits are in trace time: a trace minute is a real second, the finest step the API's timestamps can show.

| Prediction | Result |
| --- | --- |
| Preemption is cheaper when ordinary jobs are short, and the slice is cheaper once they run for hours | **Right for short jobs.** With research jobs of about an hour, preemption threw away 130 CPU-hours where the slice left 1,169 idle: 2 to 18 times less, depending on the seed. Thrown-away work is 0.3-1.2% of the CPU-hours equities ran. The sweep below found no flip with jobs of up to 6 hours |
| Both meet a "seconds to admission" target | **Half right.** Preemption did: every urgent job started within 3 trace minutes, as near to "at once" as the harness can resolve. The slice didn't: it worked as configured, but 256 CPU was too small for the bursts (below) |
| Would surprise us: preemption costing more than the slice even with short jobs, for example because one urgent job evicts many small ones | **Didn't happen.** There were fewer evictions than urgent jobs, and all evicted jobs requeued and finished |
| Would surprise us: admission taking more than seconds under preemption | **Didn't happen** |

**Queue-jumping alone isn't enough.** With priority but no preemption, an urgent job is next in line, but it still waits for research jobs to finish and free enough CPU. That cut the urgent p99 from 81 to 18 minutes, not to seconds.

**Why the slice fell short.** Seed 2 brought 41 urgent jobs, some at the same time, and a single 8-node job fills the slice. Jobs that found room in the slice started within 4 s, but the rest queued behind each other, for up to 84 minutes. A slice big enough for the bursts would sit idle even more: it was already idle 36-69% of the time. The slice is also why research waited longest under it: research lost 256 CPU of quota all day, not only while urgent work was running.

**Who pays.** Equities' research does, under every option that helps urgent work: its p99 wait rose from 2.5 h to 3.9 h. Priority alone cost research as much as preemption did, so the cost comes from urgent work going first, not from evictions. Evictions add their thrown-away work on top, but no longer wait.

**What each run proves** (`checks.py`). Priority and preempt runs must give every urgent Workload priority 1000 and every research one 100. In a preempt run, every eviction must be `InClusterQueue`, and every urgent job that fits in equities' quota once research is evicted must start within 4 s. In a slice run, research must never hold more than 2,144 CPU (it peaked at exactly that), and every urgent job that fits in the free part of the slice must start within 4 s.

**What this doesn't show.** One trace shape, with research jobs of about an hour, and urgent work at one rate. The sweep below varies both. KWOK jobs have no checkpoints, so an evicted job restarts from zero; with checkpoints, preemption would cost less.

The runs are in `results/m3-q2/`: five from commit `3da6dd2` and seven from `842358c`, which changed only the checks (see [Findings](HARNESS.md#findings)). Three runs from `3da6dd2` failed that check before it was fixed, and are kept there, left out of the table. The comparison's `reclaim_wait_h` rows for preempt are an artefact of the metric, since fixed: it counted another team's job starting just after any eviction as a reclaim.

### Q2 sweep: longer research jobs, more urgent work

**Preemption stayed the cheapest way to start urgent work on time, with research jobs of up to 6 hours and urgent work at up to 8% of quota.** A slice big enough to do the same job cost 2.5 to 7.7 times as much. This goes against the first prediction, that a slice wins once research jobs run for hours.

**Cost only means something at equal service.** The busier urgent work is, the less a slice sits idle, so a slice that is too small looks cheap exactly when it is failing. So the target was set first: at most about 1% of urgent jobs wait more than 6 trace minutes. Each urgent rate then got a second slice, sized by a queue model to meet it. The traces are Q2's with research at 1.6 times equities' quota, so that its queue stays full (`harness/traces/q2-<length>-u<rate>.json`), over 7 trace hours after warm-up.

Cells are the average cost of three seeds in CPU-hours (min to max), then the urgent jobs that waited over 6 trace minutes, all seeds together. A slice has its own queue, so its figures don't depend on the research jobs; it was run at 3 hours only.

| Research jobs, urgent work | Preempt: thrown away | 256 CPU slice: idle | Sized slice: idle |
| --- | --- | --- | --- |
| 1 h, 4% | 355 (194 to 487), 0 of 98 late | as at 3 h | as at 3 h |
| 3 h, 4% | 604 (527 to 729), 0 of 98 | 944 (863 to 1,006), 31 of 98 | 512 CPU: 2,724 (2,630 to 2,787), 2 of 98 |
| 6 h, 4% | 1,086 (485 to 1,476), 0 of 98 | as at 3 h | as at 3 h |
| 3 h, 2% | 417 (289 to 572), 0 of 46 | 1,334 (1,104 to 1,495), 3 of 46 | 384 CPU: 2,230 (2,001 to 2,391), 1 of 46 |
| 3 h, 8% | 1,115 (874 to 1,544), 0 of 169 | 334 (308 to 357), 92 of 169 | 768 CPU: 4,027 (3,693 to 4,256), 0 of 169 |
| 6 h, 8% | 1,334 (965 to 2,038), 0 of 169 | as at 3 h | as at 3 h |

| Prediction | Result |
| --- | --- |
| Preemption is the cheapest option that meets the target on all six traces, by 3 times or more | **Right, but by less in one case.** The sized slice cost 2.5 times as much at 6 h and 4%, and 3.0 to 7.7 times elsewhere. It was dearer in every seed too |
| Preemption's cost grows with both, by about 3.6 times from 1 to 6 h and from 2 to 8% urgent | **Right direction, less steep:** 3.1 times with job length and 2.7 times with urgent rate |
| The 256 CPU slice becomes cheaper than preemption at 8% urgent, by failing | **Right.** 334 CPU-hours against 1,115, with 92 of 169 urgent jobs late and one waiting 5.5 hours |
| Would surprise us: a sized slice costing less than preemption on the average of three seeds | **Didn't happen** |
| Would surprise us: preemption keeping any urgent job waiting over 6 minutes | **Didn't happen.** The longest wait was 3 trace minutes, as near to "at once" as the harness can resolve |

**What it costs the research.** In the worst case, 6 h and 8%, preemption threw away 1,334 CPU-hours, 8% of equities' quota over the window (12% in the worst seed). At 1 h and 4% it was 2%.

**The model's costs were too low.** Preemption cost more than predicted in all six cases, by 3 to 78%. Part of that is which seeds were run: the predictions were averages of 60. Part is the model: replaying the same 18 runs 100 times each, with timings shifted by up to 2 real seconds, it averaged 13,161 CPU-hours thrown away against 14,734 measured, and no replay reached the measured total. Kueue did evict roughly the newest job first, as the model assumes; the cause of the gap isn't known. Those shifts alone moved a single run's cost by 20 to 40% either way in many cases, so single runs shouldn't be compared.

**What this doesn't show.** Research jobs longer than 6 hours. Preemption's cost was still growing with job length, so the slice could win with jobs that run for days. The sized slices for 2% and 4% came out at about 2% late, not 1%, on one and two jobs, so whether they meet the target is not settled; a bigger slice would only cost more. Real jobs with checkpoints would lose less when evicted.

The 36 runs, all passing, are in `results/m4-q2-*/`, all from commit `7cd5d47`.

## Q3: does fair sharing stop the loudest team?

### One trace shape: five configurations

**Any Kueue configuration stops the loud team from crowding out the quiet one; without Kueue it does. Plain fair sharing was the fairest, and admission fair sharing was worse than it, not better.** Admission fair sharing kept small jobs moving but left equities' 16-node jobs waiting up to 6 hours, because its shared queue never preempts and 16 nodes rarely came free at once.

Options is the loud team: 1-2 node jobs of about 20 minutes, at 1.5 times its quota, about 200 an hour. Futures is the quiet team: a few 4-8 node jobs of about 3 hours, at 0.9 of its quota. Equities is as in Q1, at 1.2 times its quota. Demand is about 7,700 CPU against 6,400, so the grid is full all day (`harness/traces/q3.json`). Cells are the median of three seeds (min to max), over the 7 trace hours after warm-up. "Of what it asked" is the share of each team's demand, up to its quota, that it got; the worst hour is the lowest such hourly figure.

| | No Kueue | Strict | Reclaim | Fair sharing | Admission fair sharing |
| --- | --- | --- | --- | --- | --- |
| What changes | default scheduler, pods placed as they come | each team held to its quota | borrowing, lenders take quota back by preemption | reclaim plus Kueue's `fairSharing` | one shared ClusterQueue, admission ordered by decayed usage; no preemption |
| Options (loud), share of its quota | 143% (132 to 147) | 97% | 122% (116 to 144) | 120% (116 to 137) | 127% (115 to 153) |
| Futures (quiet), of what it asked | 85% (74 to 98) | 99% | 99% | 99.5% | 99% |
| Futures, worst hour | 67% (64 to 88) | 98% | 98% | 99% | 98% |
| Equities, of what it asked | 96% | 97% | 98% | 99% | 93% (90 to 95) |
| Equities, worst hour | 90% (83 to 92) | 94% | 94% | 98% | 79% (77 to 90) |
| Jain's index, worst hour | 0.970 | 0.999 | 0.999 | 1.000 | 0.989 |
| p99 wait: options / futures / equities | 4.1 / 4.9 / 4.5 h | 4.8 / 0.3 / 3.7 h | 2.1 / 0.2 / 2.1 h | 2.2 / 0.03 / 2.3 h | 1.9 / 0.2 / 4.1 h |
| Grid utilisation | 99% | 89% (80 to 89) | 98% | 98% | 98% |
| Cost | 10,098 CPU-hours (5,219 to 13,561) of pods run before the rest of their job | none | 160 CPU-hours thrown away (77 to 185), 99 evictions | 393 thrown away (373 to 409), 212 evictions | none |

| Prediction | Result |
| --- | --- |
| With no Kueue, the loud team's share follows its submission rate | **Right.** Options submitted 1.5 times its quota and got 1.43 times it. Futures got 85% of what it asked for, and only 67% in its worst hour; its p99 wait was 4.9 h against 0.3 h with strict quotas |
| Fair sharing holds shares close to entitlement at any moment but under-serves the team with long jobs | **Half wrong.** Fair sharing did hold everyone close: the best worst hour of any Kueue configuration for all three teams. But it didn't under-serve futures, whose 3-hour jobs got 99.5% of what they asked for. Futures asks for less than its quota, so it was seldom over its share, and its jobs were seldom the ones evicted: 24 of 681 evictions over the three seeds, against 506 for options |
| Admission fair sharing corrects that over a window of hours | **Nothing to correct, and it did worse.** Futures fared the same under it. Equities did worse than under any other Kueue configuration (93% of what it asked, 79% in its worst hour) |
| Would surprise us: plain fair sharing being as good as admission fair sharing | **It happened, and more:** plain fair sharing was better. On this trace the more complex mechanism isn't worth running. The sweep (M4) over futures' job length and options' rate is where that could change |

**Admission fair sharing changes two things at once**, and the result can't separate them. Kueue applies it only between LocalQueues of one ClusterQueue, so the three teams share one queue for the whole grid, with no per-team quota and no preemption. The order of admission is all it has. Small jobs did very well under it: equities' 1-4 node jobs waited at most 9 minutes. But its 16-node jobs waited a median 2.6 hours, up to 6.1, against 0.6 hours under fair sharing. Kueue's default queueing (`BestEffortFIFO`) lets a job that fits go ahead of one that doesn't, and in a full grid of 1-2 node jobs, 16 nodes rarely come free at once. Fair sharing gets those jobs in by preempting.

**What it costs.** Reclaim and fair sharing both buy their fairness with preemption: fair sharing evicted twice as often as reclaim (212 against 99) and threw away 393 CPU-hours, 0.9% of what the grid ran. Without Kueue nothing is thrown away, but pods of multi-node jobs run while the rest of their job waits: 10,098 CPU-hours, about a fifth of the grid's. KWOK runs each such pod for the job's full run time, as if it could work alone. A real multi-node job would idle those nodes instead, so the no-Kueue figures for jobs completed and utilisation flatter it.

**What each run proves** (`checks.py`). A no-Kueue run must create no Workload at all. A fair-sharing run must see Kueue report a weighted share for the ClusterQueues, and its evictions must be fair-sharing or reclaim evictions. In an admission fair-sharing run, each team's LocalQueue must report consumed usage, and the live Kueue configuration must be the one asked for, with the controller not restarted during the run. Kueue's configuration is global, so the harness rewrites it and restarts Kueue between configurations.

**What this doesn't show.** One trace shape, with futures asking for less than its quota. A quiet team that asks for more than its quota, with longer jobs, is the case the prediction was about; that is sweep Q3a, below. Weights are 1 per team for fair sharing and 1.2, 1, 1 for admission fair sharing, by quota.

The runs are in `results/m3-q3/`: seven from commit `1da2f03`, four from `03dc4b2` and four from `98696c7`. The two later commits changed only the checks and the pod watch (see [Findings](HARNESS.md#findings)). The 18 runs left out are kept there: three failed because the laptop slept mid-run, ten because the wall clock stepped by more than a second, and five on checks fixed since. no-kueue seed 2's saved `partial_held_cpu_h` (26,371) predates a fix to that metric; recomputed it is 13,561, the figure used above.

### Sweep Q3a: the quiet team asks for more than its quota

**Fair sharing did not under-serve the team with long jobs, at any job length. It served futures as well as plain reclaim did, and threw away 1.4 to 2 times as much work.** The prediction was wrong at 1 and 3 hours. At 6 hours the result points the same way, but the test was weak: futures was over its quota for less than half the window, and in one seed never.

The trace is Q3's with futures aimed at 1.2 times its quota and its job length swept (`harness/traces/q3a-*.json`), over 10 trace hours after warm-up. Cells are the median of three seeds (min to max where it matters).

| Futures' jobs | | Reclaim | Fair sharing | Admission fair sharing |
| --- | --- | --- | --- | --- |
| 1 h | Futures, of what it asked | 96% | 96% | 96% (93 to 97) |
| | Options / equities, of what they asked | 99 / 97% | 99 / 97% | 87 / 96% |
| | Worst hour: futures / options / equities | 93 / 98 / 93% | 93 / 99 / 94% | 90 / 65 / 81% |
| | Futures' p99 wait | 2.7 h | 2.7 h | 1.6 h |
| | Thrown away, CPU-hours | 324 (279 to 396) | 632 (593 to 757) | none |
| 3 h | Futures, of what it asked | 97% | 97% | 99% |
| | Options / equities, of what they asked | 99 / 97% | 99.5 / 98% | 87 / 94% |
| | Worst hour: futures / options / equities | 93 / 98 / 92% | 93 / 99 / 95% | 95 / 66 / 79% |
| | Futures' p99 wait | 3.0 h | 3.3 h | 1.6 h |
| | Thrown away, CPU-hours | 363 (266 to 378) | 515 (507 to 611) | none |
| 6 h | Futures, of what it asked | 98% | 98% | 99% |
| | Options / equities, of what they asked | 99.5 / 98% | 99.7 / 98% | 92 / 91% |
| | Worst hour: futures / options / equities | 96 / 99 / 95% | 96 / 99 / 95% | 96 / 74 / 65% |
| | Futures' p99 wait | 2.4 h | 2.6 h | 0.3 h (0.1 to 2.5) |
| | Thrown away, CPU-hours | 213 (165 to 249) | 419 (379 to 667) | none |

Futures has 13 to 124 jobs in the window, so its p99 is in effect its one or two longest waits.

| Prediction | Result |
| --- | --- |
| Under fair sharing futures gets less of what it asked for as its jobs lengthen, falling below 90% at 6 hours | **Wrong at 1 and 3 hours, weakly tested at 6.** The figure was 96, 97 and 98%. Counting only the time futures was over its quota, it was 95, 96 and 96%, the last from two seeds |
| Reclaim and admission fair sharing stay above 90% | **Right.** 96-98% and 96-99% |
| Equities and options are unaffected by the sweep | **Right with reclaim and fair sharing**, within a point. Under admission fair sharing equities fell from 96 to 91% and options moved from 87 to 92% |
| Would surprise us: fair sharing serving futures as well as admission fair sharing at 6 hours | **Nearly happened.** 98.4 against 99.1%. While futures was over its quota, 96 against 99.5% (two seeds), so admission fair sharing did serve it a little better |

**Why the prediction failed.** Futures was evicted, as expected: under fair sharing 45 to 81 times a run at 1 hour, and up to 29 at 6 hours. But a team over its quota loses what it borrowed, not its quota, so what it is owed hardly moves. The price is work run twice. "Of what it asked" counts evicted work as received; subtracting futures' own thrown-away work, a check added after seeing the results, gives 94, 96 and 97% under fair sharing and 95, 96 and 98% under reclaim. Still above 90%.

**Admission fair sharing moves the shortage onto the other teams.** It throws nothing away and serves futures best at 3 and 6 hours, but options, the loud team, got 87-92% of what it was owed and as little as 45% in its worst hour. Its one shared queue has no quota to protect a team and never evicts.

**What this means.** With all three teams asking for about their quota or more, reclaim alone was enough: fair sharing gave the same shares for more thrown-away work. Fair sharing's advantage in Q3, where futures was under its quota, was small too.

**What this doesn't show.**

- *6-hour jobs, properly.* A seed has only about 25 futures jobs, so the load it gets varies: 1.08, 1.30 and 0.85 times quota for the three seeds, not 1.2. Futures wanted more than its quota for 45, 37 and 0% of the window, against 66-98% at 1 hour and 46-83% at 3 hours (fair-sharing runs). A longer trace, or one whose load is fixed per seed, would settle it.
- *Job length alone.* Because the load and the time over quota change along with it, differences between the lengths aren't the effect of length only. Comparisons between configurations at one length are sound: they use the same jobs.

The runs are in `results/m4-q3a-{1h,3h,6h}/`, all from commit `dd57ac0`: 27 that passed and 11 that failed and were rerun, which are kept there. Nine failed `clock-steady` (cause and fix under [Findings](HARNESS.md#findings)). One reclaim run showed 6,528 CPU admitted against 6,400 for 2.2 s, and one fair-sharing run had a Kueue figure 4.0 s out of date against a limit of 2 s. The cause of those two wasn't found; both reruns passed. In all 11, futures' share is within 1.5 points of the rerun's. The over-quota figures come from `python3 harness/over_quota.py futures results/m4-q3a-*`.

### Sweep Q3b: the loud team submits faster

**With quotas, submitting faster gets a team nothing. Without Kueue, it takes the grid.** At three times the rate the default scheduler gave the loud team 2.5 times its quota and left the other two with 28% and 41% of what they asked for. Under reclaim or fair sharing its share hardly moved, and the other two got at least 97% of what they asked for in every run. The extra jobs only made the loud team's own queue longer.

The trace is Q3's, with options submitting once, twice and three times as fast, so it asks for 1.5, 3 and 4.5 times its quota. The other teams' jobs are the same at every rate (`harness/traces/q3.json`, `q3b-2x.json`, `q3b-3x.json`). The 1x runs are Q3's own. Cells are averages of three seeds, to match the predictions, so the 1x column differs a little from the medians in the Q3 table above.

| Options' rate: 1x / 2x / 3x | No Kueue | Reclaim | Fair sharing | Admission fair sharing |
| --- | --- | --- | --- | --- |
| Options (loud), share of its quota | 140 / 209 / 247% | 127 / 129 / 130% | 124 / 127 / 127% | 132 / 123 / 140% |
| Futures, of what it asked | 86 / 47 / 28% | 99 / 99 / 99% | 99 / 99 / 99% | 99 / 98 / 99% |
| Futures, worst hour | 73 / 38 / 18% | 97 / 97 / 97% | 97 / 96 / 97% | 97 / 96 / 96% |
| Equities, of what it asked | 96 / 62 / 41% | 98 / 98 / 97% | 99 / 99 / 99% | 93 / 95 / 87% |
| Equities, worst hour | 88 / 51 / 35% | 94 / 93 / 93% | 97 / 97 / 98% | 82 / 82 / 72% |
| Options' median wait | 0.01 / 0.02 / 2.4 h | 0.9 / 5.7 / 9.7 h | 1.0 / 5.9 / 9.9 h | 0.5 / 5.2 / 7.5 h |
| Thrown away, CPU-hours | none | 141 / 165 / 155 | 392 / 372 / 300 | none |

| Prediction | Result |
| --- | --- |
| Without Kueue the loud team's share keeps climbing with its rate, and at 3x the other two get about half of what they ask for | **Right, and worse than predicted.** Options reached 247% of its quota against 222% predicted; futures and equities got 28 and 41% against 43 and 52% |
| With any Kueue configuration the rate hardly matters; futures and equities stay above 95% under reclaim and fair sharing | **Right for reclaim and fair sharing.** Options' share moved by 3 points and the lowest run of any kept both teams at 97%. Admission fair sharing is less clear: equities fell to 87% at 3x |
| Admission fair sharing stays the worst of the three for equities, at 90 to 96% | **Right that it's worst; the range was too narrow.** 93, 95 and 87% |
| Work thrown away doesn't grow with the rate | **Right.** Flat for reclaim, and if anything falling for fair sharing |
| Would surprise us: futures or equities below 90% under reclaim or fair sharing; admission fair sharing serving equities as well as fair sharing at 3x; the quiet teams keeping more than 75% without Kueue at 3x | **None of these happened** |

**Why no Kueue was worse than predicted.** The model assumed the default scheduler picks among waiting pods at random. It mostly starts the newest: at 3x, three quarters of the pods it started were among the newest 3% waiting. That favours whichever team submits most. Letting the model take the newest pod first 70% of the time (a round number, not a fit) moves it from 222 to 237% for options, and from 43 to 32% for futures, most of the way to what was measured. This check was added after seeing the results.

**Part of that may come from the 60x time scale.** The likely cause, not tested, is the scheduler's back-off: a pod that didn't fit waits up to 10 seconds before it is tried again, while a new pod is tried at once. Ten seconds is 10 minutes of this trace, half of one of options' jobs, but next to nothing on a real grid. There the loud team might win by less. It would still win: with random picking, which has no such bias, the model gives the quiet teams about half of what they ask for.

**Admission fair sharing's weak spot is still large jobs.** At 3x equities' 16-node jobs waited a median 5.2 hours, against 0.9 under fair sharing, while the median 1-4 node job started within 2 trace minutes under both. Whether the rate makes this worse isn't settled: at 2x equities did slightly better than at 1x, and seeds ranged from 83 to 94% at 3x.

**What this means for Q3.** Quotas are what stop the loud team, not the fairness mechanism on top. Reclaim alone was enough here, as in Q3a. Fair sharing kept equities' worst hour 3 to 5 points higher, for two to three times the thrown-away work.

**What this doesn't show.** One grid, with a loud team that submits small, short jobs. A loud team with large or long jobs would hold borrowed nodes for longer, and wasn't tried.

The runs are in `results/m4-q3b-{2x,3x}/`, all from commit `108c1c2`: 24 that passed, and one no-Kueue run at 3x that failed `submitted-on-time` and was rerun, which is kept there. The harness stalled for about 9 seconds in that run and submitted 45 of 4,879 jobs up to 2.9 s late, against a limit of 2 s; the cause wasn't found. What each team got is within 5 points of the rerun's.

## All together: lending, reclaim and urgent eviction at once

**Turn all of them on. Together they threw away 0.69 of what the two do apart, added up, and neither spoiled the other.** No urgent job was late, the rush waited no longer than with lending alone, and the grid did 10.5 points more useful work than with neither. The saving isn't the same every day: by seed the ratio ran from 0.51 to 1.04.

| Average of five seeds, measured | `priority` | `preempt` | `lend` | `lend-preempt` |
| --- | --- | --- | --- | --- |
| Rush, mean wait | 0.24 h | 0.24 h | 0.21 h | 0.21 h |
| Urgent jobs waiting over 6 min, of 154 | 75 (49%) | 0 | 15 (10%) | 0 |
| Equities' research, mean delay | 1.8 h | 2.0 h | 0.5 h | 0.5 h |
| Grid doing useful work | 67.6% | 66.1% | 78.5% | 78.1% |
| Thrown away, CPU-hours | 0 | 641 | 890 | 1,059 |
| ... by returning lenders | 0 | 0 | 890 | 751 |
| ... by urgent jobs | 0 | 641 | 0 | 308 |

| Thrown away, CPU-hours | Seed 1 | 2 | 3 | 4 | 5 | All |
| --- | --- | --- | --- | --- | --- | --- |
| The two apart, added up | 1,383 | 2,097 | 1,386 | 1,348 | 1,445 | 7,659 |
| Together | 1,443 | 1,070 | 921 | 764 | 1,097 | 5,294 |
| Together / apart | 1.04 | 0.51 | 0.66 | 0.57 | 0.76 | 0.69 |

| Prediction | Result |
| --- | --- |
| Together 0.6 to 0.8 times the sum, and less in at least 4 of 5 seeds | **Right, just.** 0.69, and less in 4 of 5; seed 1 threw away 4% more |
| No urgent job over 6 min; the rush within 0.05 h of lending alone | **Right.** None of 154, and the same mean wait to 0.01 h |
| Lending alone cuts late urgent jobs from about half to about 1 in 10 | **Right.** 49% to 10% |
| About 10 points more useful work than with neither | **Right.** 10.5 points |
| Would surprise us: an urgent job evicted; more than the sum; the rush waiting longer than under strict quotas | **None on average.** Seed 1 did go over the sum |

**Most of the saving is on the urgent side.** Lending halved what urgent work throws away (641 to 308), because equities often has room without evicting anyone. What returning lenders evict fell less (890 to 751).

**Seed 1 ran twice, and one run says little.** Its first `lend-preempt` run failed (below) and threw away 1,308 CPU-hours; the rerun, with the same jobs, 1,443. With the first run instead, the overall ratio is 0.67 and seed 1's is 0.95. Read the five-seed total, not a single seed.

**The model was close:** within 0.02 h on the rush's wait and 0.5 points on useful work in all four. It put thrown-away work 9% too high with everything on, and within 2% with either alone; on Q1's and Q2's runs it had been too low.

The runs are in `results/m7-together/`, all from commit `908ed22`: 19 that passed and two `lend-preempt` runs that failed. Both failed `policy-reclaim-on-time` over one job, and in both the check was wrong: it didn't count evicted jobs of the same team queued ahead (see [Findings](HARNESS.md#findings)). Seed 5's passes with the check fixed, so it counts without a rerun; its `run.txt` keeps the old verdict. Seed 1's also had one urgent job start after 5 s against a limit of 4, which still fails, so it was rerun. The cause of that one wasn't found.

### Setup and predictions

*Written before any run.* Q1 recommends lending with reclaim, and Q2 recommends letting urgent work evict research. Q2's runs had strict quotas underneath, so the two were never on together. Both evict the same jobs, equities' research, so the question is whether the thrown-away work adds up, or whether one makes the other worse.

The trace (`harness/traces/all-3h-u4.json`) joins two earlier ones, with the same jobs seed for seed: the pre-open rush with equities' 3-hour jobs, and Q2's urgent work at 4% of equities' quota. Equities borrows all day; futures and options are quiet, then both rush from hour 10 to 12. Two switches give four configurations:

| | Urgent jobs only go first | Urgent jobs also evict research |
| --- | --- | --- |
| **Strict quotas** | `priority` | `preempt` |
| **Lending with reclaim** | `lend` | `lend-preempt` |

Five seeds each, 20 runs. A `lend-preempt` run counts only if both kinds of eviction happened in it (`every_reason`).

**Who gets evicted,** from Kueue v0.20.7's source: a returning lender evicts equities' research before its urgent jobs, and the newest first. An urgent job may evict its own team's research even while the team is over its quota.

**Predictions.** The figures are from a queue model that follows those rules, on the same five seeds. On Q1's and Q2's saved runs at 3 hours it matched waits and grid use well, and put thrown-away work 6 to 16% too low, so expect the real figures to be higher.

| Average of five seeds, predicted | `priority` | `preempt` | `lend` | `lend-preempt` |
| --- | --- | --- | --- | --- |
| Rush, mean wait | 0.25 h | 0.25 h | 0.20 h | 0.21 h |
| Urgent jobs waiting over 6 min | 53% | 0% | 9% | 0% |
| Equities' research, mean delay | 1.7 h | 1.9 h | 0.5 h | 0.5 h |
| Grid doing useful work | 68.0% | 66.6% | 78.9% | 78.3% |
| Thrown away, CPU-hours | 0 | 632 | 903 | 1,154 |

1. **The costs don't add up.** Together they throw away 0.6 to 0.8 times the two apart, added up, and less than that sum in at least 4 of 5 seeds. With lending on, equities has spare room most of the day, so most urgent jobs evict nobody.
2. **Neither spoils the other.** No urgent job waits over 6 minutes, and the rush's mean wait is within 0.05 h of lending alone.
3. **Lending alone nearly fixes urgent work, but not quite.** Late urgent jobs fall from about half to about 1 in 10; the rest need eviction.
4. **Turning everything on is worth it.** Even after leaving out the thrown-away work, the grid does about 10 points more useful work than with neither.

**Would surprise us:** an urgent job being evicted; the two together throwing away more than the sum; the rush waiting longer with everything on than under strict quotas, on the average of five seeds.

`python3 harness/combined.py <results dir>` gives these figures for the saved runs.

## The real backtest: do the simulated jobs behave like real ones?

**Short tasks turn an eviction from a restart into a small loss, but each task costs about 8 seconds of overhead.** A real parameter sweep evicted once lost 14% of its work so far as 72 tasks, 36% as 18 and all of it as 6. The simulated jobs always lose everything, so the CPU-hours thrown away in Q1 to Q3 are an upper limit for sweeps like this one.

The sweep is a toy backtest of 72 settings on 18 symbols of real Nasdaq order messages, run as an Indexed Job on the kind worker: real CPU, real time. 33 runs, three of each kind, all passed. Speeds are from a 4-core laptop under WSL2, not bare metal.

| 6 tasks at a time | 72 tasks | 18 tasks | 6 tasks |
| --- | --- | --- | --- |
| One task's run time | 15.5 s | 52 s | 149 s |
| Whole sweep, uninterrupted | 236 s | 169 s | 154 s |
| Whole sweep, evicted once | 293 s | 246 s | 287 s |
| Lost, of the pod-seconds run so far | 14% (8 to 21) | 36% (23 to 47) | 100% |

| 18 tasks | 1 at a time | 3 | 6 |
| --- | --- | --- | --- |
| Divided by parameter, whole sweep | 690 s | 273 s | 169 s |
| Divided by symbol, whole sweep | 649 s | 258 s | 163 s |
| A task's run time against 1 at a time, by parameter | 1 | 1.20 | 1.48 |
| The same, by symbol | 1 | 1.20 | 1.41 |

| Prediction | Result |
| --- | --- |
| Tasks slow each other: 1.07 times with 3 at once, 1.4 (1.2 to 1.6) with 6 | **Right with 6, too low with 3.** 1.20 with 3, and 1.41 to 1.48 with 6 |
| Dividing by symbol leaves stragglers: about 210 s (190 to 235) against 175 s by parameter; no difference one at a time | **Wrong.** 163 against 169 s, and by symbol was 6% faster one at a time |
| An eviction loses only the running tasks: 11, 34 and 100% for 72, 18 and 6 tasks | **Right.** 14, 36 and 100%, with one task run twice (below) |
| 72 tasks take about 13% longer than 6 | **Wrong.** 53% longer |
| Would surprise us: finished tasks running again; 6 at a time no faster than 3; 72 tasks losing more than 25% | **The first happened, once in 9 evictions, to one task.** The other two didn't |

**Why there were no stragglers.** The files are listed busiest first, so the longest tasks started first and the short ones filled the gaps at the end. The model had assumed a random order. With the measured task sizes it gives 174 s busiest first and 191 s in random order. Dividing by symbol also loads each file once instead of 18 times, which is why it won one at a time.

**Why short tasks cost more.** The prediction allowed 2 seconds a task. With 6 at a time, 4.2 seconds pass between one task ending and the next one starting in its place, and loading the data takes another 3.8. With those two figures the model gives 239, 167 and 151 s, within 3% of what was measured. The best task length for a job evicted every 6 hours becomes about 10 minutes, not 5.

**One finished task ran again.** It ended 0.17 seconds before the eviction, and Kueue's eviction deleted its pod before the finish was recorded, so the Job ran it a second time. Tasks must therefore be safe to run twice. The harness counted that pod's first run as useful; it is now counted as lost, which raises that run's loss from 17 to 21%. Its `run.txt` keeps the old figure; `sweep.py --recompute <run>` gives the new one.

**An eviction takes the whole Job.** Futures wanted 2 CPUs back and the sweep lost all 6, because Kueue admits or evicts a Job as one. The sweep then waited 45 seconds, until futures had finished, with 4 CPUs idle. That wait is most of what the eviction cost the 72-task sweep.

**What this means.**
- *For a researcher:* make tasks minutes long, keep each one's data loading small, start the longest first, and make them safe to run twice. Here 18 tasks finished soonest when evicted once.
- *For Q1 to Q3:* the thrown-away work is right for one long job without checkpoints and too high for a sweep. That favours reclaim and preemption further. The simulated jobs also run at full speed however busy a node is, which real ones sharing a node don't.

**What this doesn't show.** One eviction a run, within the first two minutes, on one node with the image and data already there. A real grid would pull both, which makes each task's overhead larger. The first by-symbol run with 6 at a time was 10% faster than its two repeats; the cause wasn't found.

The runs are in `results/m5/`, all from commit `f6d8387`.
