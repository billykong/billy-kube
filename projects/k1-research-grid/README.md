# K1 - Research compute grid

Share one batch grid between research teams so that idle capacity gets used, urgent work gets through and no team starves the others, and measure that it does. Kueue does the queueing; KWOK simulates a grid of hundreds of nodes on a laptop; a real kind worker runs actual containers.

Requirements and status: [docs/prd/projects/k1-research-compute-grid.md](../../docs/prd/projects/k1-research-compute-grid.md).

**Status:** milestones 1 (grid and queues), 2 (measurement harness) and 3 (configurations under test) are built. Q1 (reclaim), Q2 (priority, preemption and a reserved slice) and Q3 (fair sharing, admission fair sharing and no Kueue) are compared, each on one trace shape. The M4 sweeps, which say where each answer flips, are done: Q3's quiet-team job length (Q3a) and loud-team rate (Q3b), Q1's borrower job length ahead of a pre-open rush, and Q2's research job length and urgent rate. The M5 backtest, which checks the simulated jobs against a real sweep, is done.

## Questions

The PRD has the full questions, with predictions written before any run. In short:

1. **Q1:** should teams lend idle quota to each other? Strict quotas, borrowing and borrowing with reclaim compared below on one trace shape, then ahead of a pre-open rush at three borrower job lengths. **Answer: yes, with reclaim.**
2. **Q2:** what does urgent work cost, and who should pay for it? Baseline, priority, preemption and a reserved slice compared below on one trace shape, then preemption against slices of two sizes over research job length and urgent rate. **Answer: let urgent work evict research, and let the same team's research pay.**
3. **Q3:** does fair sharing stop the loudest team from winning? No Kueue, strict quotas, reclaim, fair sharing and admission fair sharing compared below on one trace shape, then with the quiet team over its quota at three job lengths (Q3a) and with the loud team submitting up to three times as fast (Q3b). **Answer: quotas with borrowing and reclaim stop it; fair sharing on top adds little, and admission fair sharing is worse for large jobs.**

## Q3: does fair sharing stop the loudest team?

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

The runs are in `results/m3-q3/`: seven from commit `1da2f03`, four from `03dc4b2` and four from `98696c7`. The two later commits changed only the checks and the pod watch (see "Findings so far"). The 18 runs left out are kept there: three failed because the laptop slept mid-run, ten because the wall clock stepped by more than a second, and five on checks fixed since. no-kueue seed 2's saved `partial_held_cpu_h` (26,371) predates a fix to that metric; recomputed it is 13,561, the figure used above.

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

The runs are in `results/m4-q3a-{1h,3h,6h}/`, all from commit `dd57ac0`: 27 that passed and 11 that failed and were rerun, which are kept there. Nine failed `clock-steady` (cause and fix under "Findings so far"). One reclaim run showed 6,528 CPU admitted against 6,400 for 2.2 s, and one fair-sharing run had a Kueue figure 4.0 s out of date against a limit of 2 s. The cause of those two wasn't found; both reruns passed. In all 11, futures' share is within 1.5 points of the rerun's. The over-quota figures come from `python3 harness/over_quota.py futures results/m4-q3a-*`.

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

## Q2: what urgent work costs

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

The runs are in `results/m3-q2/`: five from commit `3da6dd2` and seven from `842358c`, which changed only the checks (see "Findings so far"). Three runs from `3da6dd2` failed that check before it was fixed, and are kept there, left out of the table. The comparison's `reclaim_wait_h` rows for preempt are an artefact of the metric, since fixed: it counted another team's job starting just after any eviction as a reclaim.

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

## Q1 sweep: lending ahead of a pre-open rush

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

**What this doesn't show.** As in the first look, the grid was seldom full and the borrower's jobs were short (median 1 h), so a lender kept waiting without reclaim lost at most 12 minutes. The M4 sweep, above, tests that with a busier grid.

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

## How a run is measured

`harness/` replays a seeded trace against the grid and works out the metrics from the API objects' own timestamps.

- **Traces** (`tracegen.py`, `traces/`): each team's jobs come from their own random stream. Load is set as a fraction of the team's quota, so changing the run time doesn't change the load.
- **Time runs 60 times faster**: a trace hour is a real minute. API timestamps are whole seconds, so a trace minute is the finest step any wait can show.
- **Jobs are submitted on schedule**, however far behind the grid is. Waiting for it would hide the queueing.
- **History comes from a watch.** Kueue overwrites a Workload's conditions when a job is evicted and admitted again, so the final state can't say how often it ran.
- **A run has to prove itself** (`checks.py`). It fails if a job is lost, the grid falls behind, or the policy named on the run didn't take effect: nobody borrowed in a borrowing run, or a strict run where no quota ever held a job back. In a reclaim run, every job owed its team's own quota must start within 4 s, and every eviction must be a reclaim. Failed runs are left out of comparisons.
- **The records are checked against Kueue's own books.** A watch on the ClusterQueues records each queue's CPU as Kueue reports it. Every figure Kueue shows must be one the Workloads in that queue really held within 2 s, and the two must end on the same figure. Kueue's status can be a moment stale, and it may apply changes that land within 0.1 s of each other in either order, so exact agreement can't be required (see "Findings so far"). On simulated records bugs in 23 saved runs, the rule caught a job missing from the records in 228 of 230 trials, and releases recorded 0.5 s late in every run.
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
- **WSL2 steps its clock back** by about 0.7 s every 32 s after a few hours' uptime. API timestamps then make jobs look submitted up to 2 s early. Time anything that matters with a monotonic clock. *Cause and fix (2026-12-22):* Ubuntu's `systemd-timesyncd` was stepping the clock back while something else, almost certainly WSL's own sync with Windows, pulled it forward. The steps grew to 1.8 s and failed nine Q3a runs. With `sudo systemctl disable --now systemd-timesyncd` the steps stopped, and the 12 runs after it all passed.
- **Whether reclaim evicts anything depends on the trace.** M3's first check required every reclaim run to evict something, and seed 2 failed it although Kueue did the right thing. Check the policy's promise instead: owed jobs start on time. That check fails borrowing without reclaim on seeds 1 and 3, and passes all reclaim runs.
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

## Caveats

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
