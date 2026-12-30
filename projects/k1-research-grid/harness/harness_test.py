"""Tests for the K1 harness on hand-made inputs with known answers (K1-36).

Inputs are chosen so that a plausible wrong formula gives a different number;
the comment on each says which. Run: python3 harness_test.py
"""

import copy
import json
import unittest
from pathlib import Path

import checks
import combined
import compare
import metrics
import observe
import over_quota
import rush
import tracegen

HERE = Path(__file__).parent
H = 3600
ENT = {"a": 320, "b": 320}  # 10 nodes each, a 640 CPU grid


def job(id, team, nodes, submitted, *intervals, tier="research", runtime=None):
    """A record in trace hours; each interval is (start, end[, outcome])."""
    iv = [[i[0] * H, i[1] * H, i[2] if len(i) > 2 else "finished"] for i in intervals]
    runtime = runtime if runtime is not None else (intervals[-1][1] - intervals[-1][0] if intervals else 1)
    return {"id": id, "team": team, "tier": tier, "nodes": nodes, "t": submitted * H,
            "submitted": submitted * H, "runtime_s": runtime * H, "intervals": iv, "late_s": 0}


class WaitTest(unittest.TestCase):
    def test_wait_is_submission_to_first_admission(self):
        # 60 s wait. Finish minus submission would be 2 h more.
        r = job("j", "a", 1, 1, (1 + 60 / H, 3))
        self.assertAlmostEqual(metrics.wait_h(r) * H, 60)

    def test_eviction_counts_as_delay_not_wait(self):
        # Waits 1 h, runs 2 h, is evicted, waits 1 h, runs its full 3 h.
        # Using the last admission for the wait would give 4.
        r = job("j", "a", 1, 0, (1, 3, "evicted"), (4, 7))
        self.assertEqual(metrics.wait_h(r), 1)
        self.assertEqual(metrics.delay_h(r), 4)

    def test_percentile_is_nearest_rank(self):
        values = list(range(200, 0, -1))  # unsorted on purpose
        self.assertEqual(metrics.percentile(values, 50), 100)  # interpolation gives 100.5
        self.assertEqual(metrics.percentile(values, 99), 198)
        self.assertEqual(metrics.percentile([7], 99), 7)
        self.assertEqual(metrics.percentile([1, 9], 50), 1)

    def test_waits_count_jobs_submitted_in_the_window(self):
        params = {"warmup_hours": 1, "hours": 4, "entitlement_cpu": ENT}
        records = [job("warmup", "a", 1, 0, (3, 4)),       # submitted too early: not counted
                   job("late", "a", 1, 3, (10, 11))]       # started after the window: still counted
        got = dict((m, kv) for m, kv in metrics.summarise(records, params) if m == "queue_wait_h")
        self.assertEqual((got["queue_wait_h"]["n"], got["queue_wait_h"]["max"]), (1, 7))

    def test_mean_wait_and_kept_waiting_are_per_tier(self):
        # Rush jobs wait 0, 0.1 (exactly the limit: not kept waiting), 0.5 and
        # 1 h. The research job's 9 h must not leak into their figures.
        params = {"warmup_hours": 0, "hours": 20, "entitlement_cpu": ENT}
        records = [dict(job("r%d" % i, "a", 1, 0, (w, w + 1)), tier="rush") for i, w in enumerate((0, 0.1, 0.5, 1))]
        records.append(dict(job("other", "a", 1, 0, (9, 10)), tier="research"))
        got = {kv["tier"]: kv for m, kv in metrics.summarise(records, params) if m == "queue_wait_h"}
        self.assertAlmostEqual(got["rush"]["mean"], 0.4)
        self.assertEqual(got["rush"]["kept_waiting"], 0.5)
        self.assertEqual((got["research"]["mean"], got["research"]["kept_waiting"]), (9, 1))


class UsageTest(unittest.TestCase):
    def test_utilisation_weights_by_time_and_size_and_clips(self):
        # Window 1-3 h on 640 CPU. 320 CPU for all of it (started earlier, ends
        # later) and 320 for half: 75%. Counting jobs or whole run times differs.
        records = [job("x", "a", 10, 0, (0, 9)), job("y", "b", 10, 2, (2, 5))]
        self.assertAlmostEqual(metrics.utilisation(metrics.timeline(records, 1 * H, 3 * H), 640), 0.75)

    def test_share_above_one_means_borrowing(self):
        records = [job("x", "a", 15, 0, (0, 2))]
        s = metrics.timeline(records, 0, 2 * H)
        self.assertAlmostEqual(metrics.share_of_entitlement(s, "a", 320), 1.5)
        self.assertEqual(metrics.share_of_entitlement(s, "b", 320), 0)

    def test_reclaim_waits(self):
        # b's job is evicted at 2 h; a's job starts 60 s later (in the window)
        # after waiting 1 h. a's other job starts within the window too, but
        # after its own team's eviction only: not a reclaim.
        records = [dict(job("borrower", "b", 5, 0, (0, 2, "evicted"), (3, 4)), evicted_by=["InCohortReclamation"]),
                   job("lender", "a", 5, 1, (2 + 60 / H, 3)),
                   job("own", "b", 1, 1.5, (2 + 30 / H, 3)),
                   job("late", "a", 1, 1, (2 + 200 / H, 3))]
        self.assertEqual(metrics.reclaim_waits(records, 120), {"a": [1 + 60 / H]})

    def test_preemption_in_own_queue_is_not_a_reclaim(self):
        # The same timing, but b's job made way for b's urgent work (Q2): a
        # starting just after it is a coincidence, not a reclaim.
        records = [dict(job("research", "b", 5, 0, (0, 2, "evicted"), (3, 4)), evicted_by=["InClusterQueue"]),
                   job("other", "a", 5, 1, (2 + 60 / H, 3))]
        self.assertEqual(metrics.reclaim_waits(records, 120), {})

    def test_thrown_away_is_evicted_work_only_in_cpu_hours(self):
        # 2 nodes x 32 CPU x 1.5 h = 96. Forgetting nodes gives 48; adding the
        # finished attempt gives 288. The window clips the first 0.5 h.
        records = [job("j", "a", 2, 0, (0.5, 2.5, "evicted"), (3, 6))]
        self.assertAlmostEqual(metrics.thrown_away_cpu_h(records, 1 * H, 8 * H), 96)

    def test_jobs_completed_counts_finishes_in_the_window(self):
        records = [job("early", "a", 1, 0, (0, 0.5)), job("in", "a", 1, 0, (0, 2)), job("late", "a", 1, 3, (3, 5)),
                   job("evicted", "a", 1, 1, (1, 2, "evicted"), (4, 6))]
        params = {"warmup_hours": 1, "hours": 4, "entitlement_cpu": ENT}
        self.assertEqual(dict(metrics.summarise(records, params))["grid"]["jobs_completed"], 1)

    def test_reserved_idle(self):
        # 64 CPU reserved for 4 h. Urgent uses 32 for 1 h and 96 for 1 h:
        # idle = 32 + 0 + 128 = 160. Netting the overuse off would give 128.
        records = [job("u1", "a", 1, 0, (0, 1), tier="urgent"), job("u2", "a", 3, 1, (1, 2), tier="urgent"),
                   job("r", "a", 5, 0, (0, 4))]
        self.assertAlmostEqual(metrics.reserved_idle_cpu_h(records, 0, 4 * H, "urgent", 64), 160)


class EarlyReleaseTest(unittest.TestCase):
    """Kueue gives quota back pod by pod, before the job is Finished."""
    # 10 nodes for 0-4 h: 4 given back at 2 h, 3 more at 3 h, the last 3 at 4 h.
    early = dict(job("x", "a", 10, 0, (0, 4)), released=[[2 * H, 4], [3 * H, 7]])

    def test_quota_goes_back_in_steps(self):
        self.assertEqual(metrics.quota_changes(self.early),
                         [(0, 320), (2 * H, -128), (3 * H, -96), (4 * H, -96)])

    def test_usage_and_demand_both_shrink(self):
        # 2 h x 320 + 1 h x 192 + 1 h x 96 = 928 of 640 x 4. Holding it all to the end gives 0.5.
        s = metrics.timeline([self.early], 0, 4 * H)
        self.assertAlmostEqual(metrics.utilisation(s, 640), 928 / 2560)
        self.assertEqual([d["a"] for _, _, d in s], [320, 192, 96])
        self.assertAlmostEqual(metrics.entitlement_met(s, "a", 320), 1)  # nothing is owed to completed pods

    def test_the_next_job_may_use_returned_quota(self):
        # y takes the 4 returned nodes at 2 h: a holds exactly its quota, not 128 over.
        y = job("y", "a", 4, 0, (2, 5))
        self.assertEqual(checks.peaks([self.early, y], ENT)["over_quota"]["a"], 0)
        # ...and one node more than was returned is still caught.
        self.assertEqual(checks.peaks([self.early, dict(y, nodes=5)], ENT)["over_quota"]["a"], 32)

    def test_a_job_admitted_again_holds_only_what_is_left(self):
        r = dict(job("x", "a", 10, 0, (0, 2, "evicted"), (3, 4)), released=[[1 * H, 4]])
        self.assertEqual(metrics.quota_changes(r), [(0, 320), (1 * H, -128), (2 * H, -192), (3 * H, 192), (4 * H, -192)])


class FairnessTest(unittest.TestCase):
    def test_quiet_team_is_not_treated_unfairly(self):
        # b wants 1 node and gets it at once; a holds 19. Nobody is owed more.
        records = [job("x", "a", 19, 0, (0, 2)), job("y", "b", 1, 0, (0, 2))]
        s = metrics.timeline(records, 0, 2 * H)
        self.assertEqual(metrics.entitlement_met(s, "b", 320), 1)
        self.assertEqual(metrics.jain_by_window(records, 0, 2 * H, ENT, 1), [1, 1])

    def test_borrowing_earlier_does_not_hide_a_shortfall(self):
        # b holds 20 nodes for 1 h (twice its quota), then waits for 1 h wanting
        # 10. On average it held exactly its quota; it was still short for 1 h.
        records = [job("x", "b", 20, 0, (0, 1)), job("y", "b", 10, 1, (2, 3))]
        s = metrics.timeline(records, 0, 2 * H)
        self.assertAlmostEqual(metrics.share_of_entitlement(s, "b", 320), 1)
        self.assertAlmostEqual(metrics.entitlement_met(s, "b", 320), 0.5)

    def test_an_evicted_job_is_still_owed_its_quota(self):
        records = [job("x", "a", 10, 0, (0, 1, "evicted"), (2, 3))]
        self.assertAlmostEqual(metrics.entitlement_met(metrics.timeline(records, 0, 2 * H), "a", 320), 0.5)

    def test_team_with_no_demand_is_left_out(self):
        records = [job("x", "a", 1, 0, (0, 1))]
        self.assertIsNone(metrics.entitlement_met(metrics.timeline(records, 0, H), "b", 320))
        self.assertEqual(metrics.jain_by_window(records, 0, H, ENT, 1), [])

    def test_jain(self):
        self.assertAlmostEqual(metrics.jain([1, 1, 1]), 1)
        self.assertAlmostEqual(metrics.jain([1, 0, 0]), 1 / 3)
        self.assertAlmostEqual(metrics.jain([1, 0.5]), 0.9)

    def test_windows_show_what_the_whole_run_hides(self):
        # Each team is starved for one of the two hours: equal over 2 h, unfair in each.
        records = [job("x", "a", 20, 0, (0, 1)), job("y", "b", 20, 0, (1, 2)), job("z", "a", 10, 1, (2, 3))]
        self.assertEqual([round(v, 2) for v in metrics.jain_by_window(records, 0, 2 * H, ENT, 1)], [0.5, 0.5])
        self.assertAlmostEqual(metrics.jain_by_window(records, 0, 2 * H, ENT, 2)[0], 1)


def workload(**conds):
    """A Workload version; each condition is (status, HH:MM:SS)."""
    return {"status": {"conditions": [
        {"type": k, "status": s, "lastTransitionTime": "2026-01-01T%sZ" % t} for k, (s, t) in conds.items()]}}


class OverQuotaTest(unittest.TestCase):
    def test_splits_the_window_and_subtracts_thrown_away_work(self):
        # Quota 64 CPU, window 4 h. Demand is 128 CPU for 2 h, then 32 for 2 h:
        # owed 2 x 64 + 2 x 32 = 192 CPU-h. b's first hour is thrown away.
        records = [
            job("a", "futures", 1, 0, (0, 4)),
            job("b", "futures", 3, 0, (0, 1, "evicted"), (1, 2)),
        ]
        got = over_quota.over_quota(records, "futures", 64, 0, 4 * H)
        self.assertAlmostEqual(got["over_quota"], 0.5)
        self.assertAlmostEqual(got["met"], 1.0)
        self.assertAlmostEqual(got["met_while_over"], 1.0)
        self.assertAlmostEqual(got["thrown_away_cpu_h"], 96)
        self.assertAlmostEqual(got["met_less_thrown_away"], 1 - 96 / 192)

    def test_a_team_never_over_quota_has_no_figure_for_it(self):
        records = [job("a", "futures", 1, 0, (0, 1))]
        got = over_quota.over_quota(records, "futures", 64, 0, H)
        self.assertEqual(got["over_quota"], 0)
        self.assertIsNone(got["met_while_over"])


class RushTest(unittest.TestCase):
    def test_pools_the_teams_and_leaves_out_thrown_away_work(self):
        # 128 CPU for 4 h. Equities' job loses its first hour (2 nodes, 64 CPU-h).
        records = [
            job("e", "equities", 2, 0, (0, 1, "evicted"), (2, 4)),
            job("f", "futures", 2, 1, (1, 2), tier="rush"),
            job("o", "options", 2, 1, (2, 3), tier="rush"),
        ]
        got = rush.rush(records, 128, 0, 4 * H)
        self.assertEqual(got["jobs"], 2)
        self.assertAlmostEqual(got["mean_wait_h"], 0.5)
        self.assertAlmostEqual(got["kept_waiting"], 0.5)
        self.assertAlmostEqual(got["max_wait_h"], 1)
        self.assertAlmostEqual(got["borrower_delay_h"], 2)
        self.assertAlmostEqual(got["thrown_away_cpu_h"], 64)
        self.assertAlmostEqual(got["useful_utilisation"], (64 * 3 + 64 * 2 - 64) / (128 * 4))


class CombinedTest(unittest.TestCase):
    def test_splits_thrown_away_work_by_who_took_the_room(self):
        # 256 CPU for 4 h. Research (2 nodes) loses 1 h to a lender, then half an hour to urgent work.
        records = [
            dict(job("e", "equities", 2, 0, (0, 1, "evicted"), (1, 1.5, "evicted"), (2, 4)),
                 evicted_by=["InCohortReclamation", "InClusterQueue"]),
            dict(job("u", "equities", 1, 1.5, (1.5, 2), tier="urgent"), evicted_by=[]),
            dict(job("v", "equities", 1, 1.5, (2, 3), tier="urgent"), evicted_by=[]),
            dict(job("f", "futures", 2, 1, (1, 2), tier="rush"), evicted_by=[]),
        ]
        got = combined.combined(records, 256, 0, 4 * H)
        self.assertAlmostEqual(got["by_lenders_cpu_h"], 64)
        self.assertAlmostEqual(got["by_urgent_cpu_h"], 32)
        self.assertAlmostEqual(got["thrown_away_cpu_h"], 96)
        self.assertEqual((got["urgent_jobs"], got["urgent_late"], got["urgent_evicted"]), (2, 1, 0))
        self.assertAlmostEqual(got["urgent_max_wait_h"], 0.5)
        self.assertAlmostEqual(got["research_delay_h"], 2)
        self.assertAlmostEqual(got["useful_utilisation"], (128 + 16 + 32 + 64) / (256 * 4))

    def test_an_eviction_without_a_reason_is_an_error(self):
        r = dict(job("e", "equities", 1, 0, (0, 1, "evicted"), (1, 2)), evicted_by=[])
        with self.assertRaises(ValueError):
            combined.thrown_by([r], "InClusterQueue", 0, H)

    def test_two_evictions_in_one_second_share_a_reason(self):
        r = dict(job("e", "equities", 1, 0, (0, 1, "evicted"), (1, 1, "evicted"), (1, 2, "evicted"), (3, 4)),
                 evicted_by=["InCohortReclamation"] * 2)
        self.assertAlmostEqual(combined.thrown_by([r], "InCohortReclamation", 0, 4 * H), 64)
        # With two kinds, there's no telling which one is missing.
        r["evicted_by"] = ["InCohortReclamation", "InClusterQueue"]
        with self.assertRaises(ValueError):
            combined.thrown_by([r], "InCohortReclamation", 0, 4 * H)

    def test_a_run_counts_if_it_passes_the_checks_it_failed(self):
        header = {"params": {"time_scale": 60, "entitlement_cpu": {"b": 320}}, "config": {"expect": {"reclaim": True}}}
        waits = job("z", "b", 10, 0.5, (1, 2))
        evicted = job("e", "b", 1, 0, (0, 0.2, "evicted"), (0.7, 1))
        failed = "check name=policy-reclaim-on-time result=fail late=1\nsummary result=fail\n"
        self.assertTrue(combined.counts(failed, [waits, evicted], header))
        self.assertFalse(combined.counts(failed, [waits], header))  # owed, and still late
        self.assertFalse(combined.counts("check name=clock-steady result=fail\n" + failed, [waits, evicted], header))
        self.assertFalse(combined.counts("", [waits, evicted], header))  # cut short
        self.assertTrue(combined.counts("summary result=pass\n", [waits], header))

    def test_adds_up_only_seeds_with_all_three(self):
        thrown = {"lend": {1: 10, 2: 20}, "preempt": {1: 5, 2: 6}, "lend-preempt": {1: 12}, "priority": {1: 0}}
        self.assertEqual(combined.added_up(thrown), [(1, 15, 12)])


class CombinedTraceTest(unittest.TestCase):
    def test_same_jobs_as_the_two_sweeps_it_joins(self):
        def jobs(name, keep):
            params = json.loads((HERE / ("traces/%s.json" % name)).read_text())
            return [j for j in tracegen.generate(params, seed) if keep(j)]
        urgent = lambda j: j["tier"] == "urgent"
        for seed in (1, 5):
            self.assertEqual(jobs("all-3h-u4", urgent), jobs("q2-3h-u4", urgent))
            self.assertEqual(jobs("all-3h-u4", lambda j: not urgent(j)), jobs("q1-rush-3h", lambda j: True))

    def test_the_four_configurations_differ_by_two_switches(self):
        c = {n: json.loads((HERE / ("configs/%s.json" % n)).read_text()) for n in ("priority", "preempt", "lend", "lend-preempt")}
        self.assertEqual(len({json.dumps(x["priority_classes"], sort_keys=True) for x in c.values()}), 1)
        on = lambda n: {p["path"].split("/")[-1]: p["value"] for p in c[n]["patch"]}
        quota = {"borrowingLimit": "0"}
        self.assertEqual(on("priority"), quota)
        self.assertEqual(on("preempt"), dict(quota, withinClusterQueue="LowerPriority"))
        self.assertEqual(on("lend"), {"reclaimWithinCohort": "Any"})
        self.assertEqual(on("lend-preempt"), {"reclaimWithinCohort": "Any", "withinClusterQueue": "LowerPriority"})


class ObserveTest(unittest.TestCase):
    T0 = observe.epoch("2026-01-01T10:00:00Z")

    def test_history_keeps_attempts_the_final_state_forgets(self):
        versions = [
            workload(),
            workload(Admitted=("True", "10:00:05")),
            workload(Admitted=("True", "10:00:05")),  # unrelated update, not a new attempt
            workload(Admitted=("False", "10:00:20")),
            workload(Admitted=("True", "10:00:30")),
            workload(Admitted=("True", "10:00:30"), Finished=("True", "10:00:50")),
            workload(Admitted=("True", "10:00:30"), Finished=("True", "10:00:50")),
        ]
        got = [[a - self.T0, b - self.T0, o] for a, b, o in observe.run_intervals(versions)]
        self.assertEqual(got, [[5, 20, "evicted"], [30, 50, "finished"]])
        self.assertEqual(len(observe.run_intervals(versions[-1:])), 1)  # why the watch is needed

    def test_early_releases_use_the_api_servers_write_time(self):
        def version(count, at):
            w = workload(Admitted=("True", "10:00:05"))
            w["status"]["reclaimablePods"] = [{"name": "main", "count": count}] if count else []
            w["metadata"] = {"managedFields": [
                {"manager": "kueue-admission", "time": "2026-01-01T10:00:59Z"},
                {"manager": "kueue-reclaimable-pods", "time": "2026-01-01T%sZ" % at}]}
            return w
        versions = [version(0, "10:00:05"), version(3, "10:00:15"), version(3, "10:00:15"), version(7, "10:00:16")]
        trace = [{"id": "j", "t": 0, "team": "a", "tier": "research", "nodes": 8, "runtime_s": 600}]
        r = observe.job_records(trace, {"j": ("u", "2026-01-01T10:00:00Z")}, {"u": versions}, self.T0, 60)[0]
        self.assertEqual(r["released"], [[900, 3], [960, 7]])

    def test_usage_timeline_follows_arrival_order(self):
        def v(at, uid, team, pods, reclaimable=0, **conds):
            w = workload(**conds)
            w.update(at=at, uid=uid, team=team, pods=pods)
            w["status"]["reclaimablePods"] = [{"name": "main", "count": reclaimable}] if reclaimable else []
            return w
        r, f = ("True", "10:00:01"), ("True", "10:00:09")
        arrivals = [
            v(1.0, "x", "a", 4, QuotaReserved=r),
            v(1.2, "x", "a", 4, QuotaReserved=r, Admitted=r),       # no change in quota
            v(2.0, "y", "a", 2, QuotaReserved=r),
            v(8.5, "x", "a", 4, 3, QuotaReserved=r),                # 3 pods done
            v(9.0, "x", "a", 4, 3, QuotaReserved=r, Finished=f),
            v(9.1, "z", "b", 1, QuotaReserved=("False", "10:00:09")),  # never held quota
        ]
        self.assertEqual(observe.usage_timeline(arrivals, 32), {"a": [(1.0, 128), (2.0, 192), (8.5, 96), (9.0, 64)]})

    def test_eviction_reasons(self):
        versions = [
            workload(Admitted=("True", "10:00:05")),
            dict(workload(Admitted=("False", "10:00:20"), Evicted=("True", "10:00:20"), Preempted=("True", "10:00:20"))),
            workload(Admitted=("False", "10:00:20"), Evicted=("True", "10:00:20"), Preempted=("True", "10:00:20")),
            workload(Admitted=("True", "10:00:30"), Evicted=("False", "10:00:30")),
            workload(Admitted=("False", "10:00:40"), Evicted=("True", "10:00:40")),
        ]
        for v in versions:
            for c in v["status"]["conditions"]:
                c["reason"] = {"Preempted": "InCohortReclamation", "Evicted": "Preempted"}.get(c["type"], "x")
        versions[-1]["status"]["conditions"][1]["reason"] = "PodsReadyTimeout"
        # One reason per eviction, however many versions repeat it.
        self.assertEqual(observe.eviction_reasons(versions), ["InCohortReclamation", "PodsReadyTimeout"])

    def test_cpu_quantities(self):
        self.assertEqual([observe.cpus(q) for q in (2400, "1600", "2k", "1.6k", "500m", "0")], [2400, 1600, 2000, 1600, 0.5, 0])

    def test_records_use_trace_time_and_creation_time(self):
        trace = [{"id": "j", "t": 60.0, "team": "a", "tier": "research", "nodes": 1, "runtime_s": 600}]
        history = {"uid": [workload(Admitted=("True", "10:00:05")), workload(Admitted=("True", "10:00:05"), Finished=("True", "10:00:15"))]}
        r = observe.job_records(trace, {"j": ("uid", "2026-01-01T10:00:02Z")}, history, self.T0, 60)[0]
        self.assertEqual((r["submitted"], r["intervals"]), (120, [[300, 900, "finished"]]))

    def test_unfinished_and_missing_jobs_stay_visible(self):
        trace = [{"id": i, "t": 0, "team": "a", "tier": "research", "nodes": 1, "runtime_s": 60} for i in ("run", "gone")]
        history = {"u": [workload(Admitted=("True", "10:00:05"))]}
        run, gone = observe.job_records(trace, {"run": ("u", "2026-01-01T10:00:00Z")}, history, self.T0, 60)
        self.assertEqual(run["intervals"], [[300, None, "running"]])
        self.assertEqual((gone["submitted"], gone["intervals"]), (None, []))


class QuantityTest(unittest.TestCase):
    def test_cpu_quantities(self):
        for text, value in ((2400, 2400), ("2400", 2400), ("2k", 2000), ("500m", 0.5), ("250u", 0.00025)):
            self.assertAlmostEqual(observe.cpus(text), value)
        # Seen in a LocalQueue's admission fair sharing status (2026-12-18); a
        # parse error there ended the watch and lost the run.
        self.assertAlmostEqual(observe.cpus("4362310002n"), 4.362310002)


class NoKueueTest(unittest.TestCase):
    """Without Kueue, pods start one by one and each holds its node."""

    def test_pods_hold_nodes_before_the_job_starts(self):
        t0 = observe.epoch("2026-12-18T00:00:00Z")
        stamp = lambda s: "2026-12-18T00:%02d:%02dZ" % divmod(s, 60)
        spans = {"j": {"p1": (stamp(10), stamp(70)), "p2": (stamp(30), stamp(90))},
                 "k": {"p3": (stamp(20), None)}}
        created = {"j": ("u1", stamp(5)), "k": ("u2", stamp(5))}
        jobs = [{"id": "j", "team": "a", "tier": "research", "nodes": 2, "t": 0, "runtime_s": 3600},
                {"id": "k", "team": "b", "tier": "research", "nodes": 2, "t": 0, "runtime_s": 3600}]
        j, k = observe.pod_records(jobs, created, spans, t0, 60)
        # Trace seconds = real seconds x 60. The job starts with its last pod.
        self.assertEqual(j["intervals"], [[1800, 5400, "finished"]])
        self.assertEqual(metrics.wait_h(j), (1800 - 300) / H)
        self.assertEqual(k["intervals"], [])  # one pod of two: not started, never finished
        # But both of j's pods, and k's lone pod, held nodes while they ran.
        self.assertEqual(sorted(metrics.quota_changes(j)), [(600, 32), (1800, 32), (4200, -32), (5400, -32)])
        self.assertEqual(metrics.quota_changes(k), [(1200, 32)])
        stretches = metrics.timeline([j], 0, 6000)
        held = sum(h * sum(used.values()) for h, used, _ in stretches)
        self.assertAlmostEqual(held, 32 * (4200 - 600 + 5400 - 1800) / H)
        # Demand falls pod by pod too: none is left once both have completed.
        self.assertEqual(stretches[-1][2], {"a": 0})
        # p1 ran from 600 to 1800 waiting for p2: a third of an hour, 32 CPU.
        self.assertAlmostEqual(metrics.partial_held_cpu_h([j, k], 0, 6000), 32 * 1200 / H)
        self.assertAlmostEqual(metrics.partial_held_cpu_h([j], 900, 6000), 32 * 900 / H)  # clipped to the window
        # A pod that finished before its job started held its node only while it ran.
        early = dict(j, pod_spans=[[600, 1000], [1800, 5400]])
        self.assertAlmostEqual(metrics.partial_held_cpu_h([early], 0, 6000), 32 * 400 / H)

    def test_pod_watch_keeps_a_pods_first_finish(self):
        import run
        watch = run.PodWatch.__new__(run.PodWatch)
        watch.sizes, watch.spans, watch.finished, watch.rewritten = {"j": 1}, {}, set(), []
        pod = lambda state: {"metadata": {"uid": "p", "labels": {run.JOB_LABEL: "j"}},
                             "status": {"containerStatuses": [{"state": state}]}}
        watch.see(pod({"running": {"startedAt": "s"}}))
        self.assertEqual(watch.spans, {"j": {"p": ("s", None)}})
        watch.see(pod({"terminated": {"startedAt": "s", "finishedAt": "e1"}}))
        watch.see(pod({"terminated": {"startedAt": "s", "finishedAt": "e1"}}))  # the same again
        self.assertEqual(watch.rewritten, [])
        watch.see(pod({"terminated": {"startedAt": "s", "finishedAt": "e2"}}))  # KWOK's second write
        self.assertEqual(watch.spans, {"j": {"p": ("s", "e1")}})
        self.assertEqual(watch.rewritten, [("j", "p", "e1", "e2")])
        self.assertEqual(watch.finished, {"j"})

    def test_worst_window_of_entitlement_met(self):
        # a is owed 10 nodes for 2 h but gets 5 in the second hour only: 0 then 0.5.
        records = [job("x", "a", 5, 0, (1, 2)), job("y", "a", 5, 0, (2, 3))]
        self.assertEqual(metrics.met_by_window(records, 0, 2 * H, "a", 320, 1), [0.0, 0.5])
        self.assertEqual(metrics.met_by_window(records, 0, 2 * H, "b", 320, 1), [])  # owed nothing


class CheckTest(unittest.TestCase):
    """Each check must fail when the thing it names is broken."""
    PARAMS = {"time_scale": 60, "entitlement_cpu": ENT}
    STRICT = {"borrowing": "none", "evictions": "none", "quota_binds": True}
    BORROW = {"borrowing": "some", "evictions": "none"}
    # a fills its quota; its second job waits although b's half is empty.
    strict_run = [job("x", "a", 10, 0, (0, 1)), job("y", "a", 5, 0, (1, 2))]
    borrow_run = [job("x", "a", 10, 0, (0, 1)), job("y", "a", 5, 0, (0, 1))]

    def observed(self, records, usage=None, borrowed=None, steps=()):
        """Timelines in real seconds, as a run records them. Kueue's figures
        match the records unless usage or borrowed ({team: [(time, CPU)]})
        replace them."""
        held, workloads = dict.fromkeys(ENT, 0), {}
        for t, team, change in sorted((t / 60, r["team"], d) for r in records for t, d in metrics.quota_changes(r)):
            held[team] += change
            steps_ = workloads.setdefault(team, [])
            if steps_ and steps_[-1][0] == t:
                steps_.pop()  # a watch shows one figure per moment: the last
            steps_.append((t, held[team]))
        over = {team: [(t, max(0, v - ENT[team])) for t, v in steps_] for team, steps_ in workloads.items()}
        return {"usage": workloads, "kueue_usage": workloads if usage is None else usage,
                "kueue_borrowed": over if borrowed is None else borrowed, "clock_steps": list(steps)}

    def failed(self, records, expect, spec=True, watch=True, **kueue):
        result = checks.check_run(records, self.PARAMS, expect, self.observed(records, **kueue), spec, watch)
        return [name for name, ok, _ in result if not ok]

    def test_no_kueue_run_must_have_no_workloads(self):
        expect = {"borrowing": "unmanaged", "evictions": "none"}
        observed = dict(self.observed(self.borrow_run), workloads=0)
        result = {n: ok for n, ok, _ in checks.check_run(self.borrow_run, self.PARAMS, expect, observed, True, True)}
        self.assertTrue(result["policy-no-kueue"])
        self.assertNotIn("policy-borrowing", result)
        observed["workloads"] = 3  # Kueue took the jobs after all
        self.assertFalse(dict((n, ok) for n, ok, _ in checks.check_run(
            self.borrow_run, self.PARAMS, expect, observed, True, True))["policy-no-kueue"])

    def test_shared_queue_borrows_without_kueue_saying_so(self):
        # One ClusterQueue for all: a team past its entitlement borrows nothing in Kueue's eyes.
        pool = {"borrowing": "pool", "evictions": "none"}
        self.assertEqual(self.failed(self.borrow_run, pool, borrowed={}), [])
        self.assertEqual(self.failed(self.strict_run, pool, borrowed={}), ["policy-borrowing"])
        self.assertEqual(self.failed(self.borrow_run, pool), ["policy-borrowing"])  # Kueue reported borrowing

    def test_eviction_reason_may_be_one_of_several(self):
        run_ = [dict(job("x", "a", 10, 0, (0, 1, "evicted"), (1, 2)), evicted_by=["InCohortFairSharing"]),
                job("y", "b", 5, 0, (0, 2))]
        expect = {"borrowing": "some", "evictions": "any", "eviction_reason": ["InCohortFairSharing", "InCohortReclamation"]}
        reasons = lambda r: {n: ok for n, ok, _ in checks.check_run(run_, self.PARAMS, dict(expect, eviction_reason=r),
                                                                    self.observed(run_), True, True)}["policy-evictions"]
        self.assertTrue(reasons(expect["eviction_reason"]))
        self.assertFalse(reasons(["InCohortReclamation"]))
        self.assertFalse(reasons("InClusterQueue"))

    def test_every_reason_must_occur_if_asked(self):
        def ok(*why):
            run_ = [dict(job("x", "a", 10, 0, *[(i, i + 1, "evicted") for i in range(len(why))], (len(why), 9)), evicted_by=list(why)),
                    job("y", "b", 5, 0, (0, 9))]
            expect = {"borrowing": "some", "evictions": "some", "every_reason": True,
                      "eviction_reason": ["InClusterQueue", "InCohortReclamation"]}
            return {n: ok for n, ok, _ in checks.check_run(run_, self.PARAMS, expect, self.observed(run_), True, True)}["policy-evictions"]
        self.assertTrue(ok("InCohortReclamation", "InClusterQueue"))
        self.assertFalse(ok("InCohortReclamation"))
        self.assertFalse(ok("InCohortReclamation", "InClusterQueue", "PodsReadyTimeout"))

    def test_fair_sharing_must_show_in_kueue(self):
        expect = dict(self.BORROW, fair_sharing=True)
        observed = dict(self.observed(self.borrow_run), fair_share={"a": 250, "b": 0})
        check = lambda o: dict((n, ok) for n, ok, _ in checks.check_run(self.borrow_run, self.PARAMS, expect, o, True, True))
        self.assertTrue(check(observed)["policy-fair-sharing"])
        self.assertFalse(check(dict(observed, fair_share={}))["policy-fair-sharing"])  # fair sharing off
        self.assertFalse(check(dict(observed, fair_share={"a": 0}))["policy-fair-sharing"])

    def test_admission_fair_sharing_must_track_every_team(self):
        expect = {"borrowing": "pool", "evictions": "none", "admission_fair_sharing": True}
        observed = dict(self.observed(self.borrow_run, borrowed={}), afs_consumed={"a": 320, "b": 64})
        check = lambda o: dict((n, ok) for n, ok, _ in checks.check_run(self.borrow_run, self.PARAMS, expect, o, True, True))
        self.assertTrue(check(observed)["policy-admission-fair-sharing"])
        self.assertFalse(check(dict(observed, afs_consumed={"a": 320}))["policy-admission-fair-sharing"])
        self.assertFalse(check(dict(observed, afs_consumed={"a": 320, "b": 0}))["policy-admission-fair-sharing"])

    def test_capacity_by_the_watch_order(self):
        # By whole-second timestamps, b's job starts at 1 h while a's 10 nodes
        # still run until 1 h + 1 s: 640 + 160 > 640. The watch saw a's
        # release first, so the grid was never over.
        records = [job("x", "a", 10, 0, (0, 1 + 1 / H)), job("w", "b", 10, 0, (0, 2)), job("y", "b", 5, 0, (1, 2))]
        observed = self.observed(records)
        ok = lambda o: {n: (r, d) for n, r, d in checks.check_run(records, self.PARAMS, self.BORROW, o, True, True)}["within-capacity"]
        observed["usage"] = {"a": [(0, 320), (59.0, 0)], "b": [(0, 320), (59.5, 480), (120, 0)]}
        self.assertTrue(ok(observed)[0], ok(observed)[1])
        observed["usage"]["b"][1] = (58.5, 480)  # the start really came first
        self.assertFalse(ok(observed)[0])
        observed["usage"] = {}  # no Kueue: the timestamps are all there is
        self.assertFalse(ok(observed)[0])

    def test_capacity_allows_a_preemption_in_either_order(self):
        # Kueue admits b's job 0.03 s before the watch sees a's victim go:
        # changes in either order. Over for 0.1 s or more is a real overshoot.
        records = [job("x", "a", 10, 0, (0, 2)), job("w", "b", 10, 0, (0, 2))]
        observed = self.observed(records)
        ok = lambda o: {n: (r, d) for n, r, d in checks.check_run(records, self.PARAMS, self.BORROW, o, True, True)}["within-capacity"]
        observed["usage"] = {"a": [(0, 320), (60.03, 160)], "b": [(0, 320), (60.0, 480)]}
        self.assertTrue(ok(observed)[0], ok(observed)[1])
        self.assertIn("over_capacity_s=0.030", ok(observed)[1])
        observed["usage"]["a"][1] = (60.1, 160)
        self.assertFalse(ok(observed)[0])
        observed["usage"]["a"] = [(0, 320)]  # never released: over to the end
        self.assertFalse(ok(observed)[0])
        self.assertEqual(checks.watch_peak(observed["usage"], 640), (800, float("inf")))

    def test_sound_runs_pass(self):
        self.assertEqual(self.failed(self.strict_run, self.STRICT), [])
        self.assertEqual(self.failed(self.borrow_run, self.BORROW), [])

    def test_borrowing_run_without_borrowing_fails(self):
        self.assertEqual(self.failed(self.strict_run, self.BORROW), ["policy-borrowing"])

    def test_strict_run_with_borrowing_fails(self):
        self.assertEqual(self.failed(self.borrow_run, self.STRICT), ["policy-borrowing", "policy-quota-binds"])

    def test_kueue_must_see_the_borrowing_too(self):
        # borrow_run: a is 160 CPU over quota for the first 60 s (1 trace hour).
        self.assertIn("policy-borrowing", self.failed(self.borrow_run, self.BORROW, borrowed={"a": [(0, 0)]}))
        self.assertIn("policy-borrowing", self.failed(self.strict_run, self.STRICT, borrowed={"a": [(0, 160)]}))

    def test_kueue_figures_must_be_ones_the_workloads_held(self):
        # borrow_run: a holds 480 CPU for 60 s, then nothing.
        self.assertEqual(self.failed(self.borrow_run, self.BORROW, usage={"a": [(0.5, 480), (60.5, 0)]}), [])
        # M2's seed 2: Kueue's figure 32 CPU short of the records. The M2
        # check passed this, because both sources showed some borrowing.
        short = {"a": [(0, 448), (60, 0)]}
        self.assertEqual(self.failed(self.borrow_run, self.BORROW, usage=short), ["policy-borrowing"])
        # A job the records missed: Kueue shows b holding 320 that they don't.
        extra = {"a": [(0, 480), (60, 0)], "b": [(0, 320), (60, 0)]}
        self.assertEqual(self.failed(self.borrow_run, self.BORROW, usage=extra), ["policy-borrowing"])
        # Ending on different figures fails: here Kueue's last figure was
        # true once, but it never showed a to be empty again.
        stale = {"a": [(0, 480)]}
        self.assertEqual(self.failed(self.borrow_run, self.BORROW, usage=stale), ["policy-borrowing"])
        result = checks.check_run(self.borrow_run, self.PARAMS, self.BORROW, self.observed(self.borrow_run, usage=short), True, True)
        self.assertIn("queue=a at_s=0.0 cpu=448", dict((n, d) for n, _, d in result)["policy-borrowing"])

    def test_held_within(self):
        # 512 held for 0.4 s from 10 s; 0 before the first step.
        usage = [(0, 320), (10, 512), (10.4, 320), (20, 0)]
        self.assertEqual(checks.held_within(usage, 10.2, 512), 0)
        self.assertAlmostEqual(checks.held_within(usage, 11, 512), 0.6)    # stale, 0.6 s after
        self.assertAlmostEqual(checks.held_within(usage, 9.5, 512), 0.5)   # ahead, 0.5 s before
        self.assertEqual(checks.held_within(usage, -5, 0), 0)
        self.assertEqual(checks.held_within(usage, 5, 448), float("inf"))
        # A figure that lasted no time was held at that moment only.
        self.assertEqual(checks.held_within([(1, 64), (1, 96)], 1, 64), 0)
        self.assertEqual(checks.held_within([(1, 64), (1, 96)], 3, 64), 2)

    def test_changes_together_count_in_either_order(self):
        # 1920, then -128 and +64 0.05 s apart: Kueue may apply the +64
        # first and show 1984, which the API's order never had.
        usage = [(0, 1920), (10, 1792), (10.05, 1856)]
        self.assertEqual(checks.held_within(usage, 10.04, 1984), 0)
        self.assertAlmostEqual(checks.held_within(usage, 11, 1984), 0.95)
        # No order of those two changes gives 2048.
        self.assertEqual(checks.held_within(usage, 10.02, 2048), float("inf"))
        # Changes further apart than TOGETHER_S are separate moments.
        apart = [(0, 1920), (10, 1792), (10 + 2 * checks.TOGETHER_S, 1856)]
        self.assertEqual(checks.held_within(apart, 10.1, 1984), float("inf"))
        # A chain of close changes is one group: 0.06 s steps, 0.12 s in all.
        chain = [(0, 0), (1, 32), (1.06, 96), (1.12, 224)]
        self.assertEqual(checks.held_within(chain, 1.1, 192), 0)  # +32 skipped

    def test_a_stale_figure_is_allowed_up_to_the_limit(self):
        lag = checks.MAX_STATUS_LAG_S
        usage = {"a": [(0, 160), (10, 288), (10.4, 160), (20, 0)]}
        ok = {"a": [(0, 160), (10.4 + 0.9 * lag, 288), (11 + lag, 160), (20, 0)]}
        late = {"a": [(0, 160), (10.4 + 1.1 * lag, 288), (11 + 2 * lag, 160), (20, 0)]}
        for kueue, worst_ok in ((ok, True), (late, False)):
            observed = {"usage": usage, "kueue_usage": kueue, "kueue_borrowed": {"a": [(0, 0)]}, "clock_steps": []}
            _, passed, _ = checks.borrowing_check([], self.PARAMS, {"borrowing": "none"}, observed)
            self.assertEqual(passed, worst_ok)

    def test_capacity_allows_a_preemption_while_victims_stop(self):
        # b reclaims at 60 s; a's evicted job releases 0.24 s later.
        records = [job("x", "a", 10, 0, (0, 2)), job("w", "b", 10, 0, (0, 2))]
        observed = self.observed(records)
        ok = lambda o: {n: (r, d) for n, r, d in checks.check_run(records, self.PARAMS, self.BORROW, o, True, True)}["within-capacity"]
        observed["usage"] = {"a": [(0, 320), (60.24, 160)], "b": [(0, 320), (60.0, 480)]}
        self.assertFalse(ok(observed)[0])  # no eviction: a real overshoot
        observed["evictions"] = [59.99]
        self.assertTrue(ok(observed)[0], ok(observed)[1])
        observed["evictions"] = [60.1]  # seen while it lasted
        self.assertTrue(ok(observed)[0])
        observed["evictions"] = [60.5]  # after it ended: not its cause
        self.assertFalse(ok(observed)[0])
        observed["evictions"] = [60.0 - checks.MAX_STATUS_LAG_S - 0.1]  # too long before
        self.assertFalse(ok(observed)[0])
        observed["evictions"] = [59.99]
        observed["usage"]["a"][1] = (60.0 + checks.MAX_STATUS_LAG_S + 0.1, 160)  # too long over
        self.assertFalse(ok(observed)[0])
        self.assertIn("unexplained=1", ok(observed)[1])

    def test_eviction_times_from_the_watch(self):
        v = lambda at, uid, evicted: {"at": at, "uid": uid, "status": {"conditions": [
            {"type": "Evicted", "status": "True" if evicted else "False"}]}}
        arrivals = [v(1, "x", False), v(2, "x", True), v(3, "x", True),  # seen twice: once
                    v(4, "y", True), v(5, "x", False), v(6, "x", True)]  # x again, after readmission
        self.assertEqual(observe.eviction_times(arrivals), [2, 4, 6])

    def test_borrowing_by_the_watch_order(self):
        # By whole-second timestamps a's next job starts while the last still
        # runs: 15 nodes, 160 over quota. The watch saw the finish first.
        records = [job("x", "a", 10, 0, (0, 1 + 1 / H)), job("y", "a", 5, 0, (1, 2))]
        observed = self.observed(records)
        observed["usage"] = {"a": [(0, 320), (59.0, 0), (59.5, 160), (120, 0)]}
        observed["kueue_usage"], observed["kueue_borrowed"] = observed["usage"], {"a": [(0, 0)]}
        borrowing = lambda o: checks.borrowing_check(records, self.PARAMS, {"borrowing": "none"}, o)
        self.assertTrue(borrowing(observed)[1], borrowing(observed)[2])
        observed["usage"]["a"][1:3] = [(58.5, 480), (59.0, 160)]  # the start really came first
        observed["kueue_usage"] = observed["usage"]
        self.assertFalse(borrowing(observed)[1])
        self.assertIn("peak_over_quota_cpu=160", borrowing(observed)[2])

    def test_clock_steps(self):
        self.assertEqual(self.failed(self.strict_run, self.STRICT, steps=[-0.7, -0.7]), [])
        self.assertEqual(self.failed(self.strict_run, self.STRICT, steps=[-0.7, 1.2]), ["clock-steady"])
        self.assertEqual(self.failed(self.strict_run, self.STRICT, steps=[-1.2]), ["clock-steady"])  # WSL steps back

    def test_strict_run_where_no_quota_was_reached_fails(self):
        self.assertEqual(self.failed(self.strict_run[:1], self.STRICT), ["policy-quota-binds"])

    def test_waiting_for_a_full_grid_is_not_a_quota_binding(self):
        full = [job("x", "a", 10, 0, (0, 1)), job("z", "b", 10, 0, (0, 1)), job("y", "a", 5, 0, (1, 2))]
        self.assertEqual(self.failed(full, self.STRICT), ["policy-quota-binds"])

    def test_waiting_within_quota_is_not_a_quota_binding(self):
        slow = [job("x", "a", 5, 0, (1, 2))]  # room in its quota and the grid, admitted late
        self.assertEqual(self.failed(slow, self.STRICT), ["policy-quota-binds"])

    def test_an_evicted_job_waits_again(self):
        # y is admitted at once, evicted, then held back by a's full quota.
        records = [job("y", "a", 5, 0, (0, 1, "evicted"), (2, 3)), job("x", "a", 10, 1, (1, 2))]
        self.assertEqual(self.failed(records, dict(self.STRICT, evictions="some")), [])

    RECLAIM = {"borrowing": "some", "evictions": "any", "eviction_reason": "InCohortReclamation", "reclaim": True}

    def reclaim_run(self, start_s=60, evict=True):
        """a borrows the whole grid; at 0.5 h b submits a job that fits its own
        quota. With reclaim, a's second job is evicted and b's starts start_s
        (trace seconds) later; without, b's waits for a's job to finish. b's
        second job would take b over its quota, so it may wait."""
        z = 0.5 + start_s / H
        y = [job("y", "a", 10, 0, (0, 0.5, "evicted"), (1, 1.5))] if evict else [job("y", "a", 10, 0, (0, 1))]
        if not evict:
            z = 1
        for r in y:
            r["evicted_by"] = ["InCohortReclamation"] if evict else []
        return [job("x", "a", 10, 0, (0, 1))] + y + [
            job("z", "b", 10, 0.5, (z, z + 1)), job("z2", "b", 10, 0.6, (z + 1, z + 2))]

    def test_reclaim_run_passes(self):
        self.assertEqual(self.failed(self.reclaim_run(), self.RECLAIM), [])
        # On a trace where no lender wanted its quota back: no evictions, still sound.
        self.assertEqual(self.failed(self.borrow_run, self.RECLAIM), [])

    def test_owed_job_must_start_within_the_limit(self):
        self.assertEqual(self.failed(self.reclaim_run(start_s=4 * 60), self.RECLAIM), [])
        self.assertEqual(self.failed(self.reclaim_run(start_s=5 * 60), self.RECLAIM), ["policy-reclaim-on-time"])

    def test_reclaim_switched_off_fails(self):
        self.assertEqual(self.failed(self.reclaim_run(evict=False), self.RECLAIM), ["policy-reclaim-on-time"])

    def test_owed_waits(self):
        ent = {"a": 320, "b": 320}
        alone = [job("z", "b", 10, 0.5, (0.6, 1))]
        self.assertEqual([r["id"] for _, r in checks.owed_waits(alone, ent)], ["z"])
        # An earlier queued job of b's own takes the room: z may wait behind it.
        behind = alone + [job("w", "b", 1, 0.4, (0.6, 1))]
        self.assertEqual([r["id"] for _, r in checks.owed_waits(behind, ent)], ["w"])
        # b already holds 10 nodes: z would borrow, so it isn't owed.
        busy = alone + [job("v", "b", 1, 0, (0, 1))]
        self.assertEqual([r["id"] for _, r in checks.owed_waits(busy, ent)], ["v"])
        # Two of b's submitted at once that only fit together in b's quota
        # can't both be owed; Kueue may start either first. Neither counts.
        pair = [job("p", "b", 6, 0.5, (0.6, 1)), job("q", "b", 6, 0.5, (1, 2))]
        self.assertEqual(checks.owed_waits(pair, ent), [])
        # An earlier job of b's was evicted and is queued again: z may wait
        # behind it. Once it has started again, it counts as held instead.
        evicted = alone + [job("e", "b", 1, 0, (0, 0.2, "evicted"), (0.7, 1))]
        self.assertEqual([r["id"] for _, r in checks.owed_waits(evicted, ent)], ["e"])
        gone = alone + [job("e", "b", 1, 0, (0, 0.2, "evicted"))]
        self.assertEqual([r["id"] for _, r in checks.owed_waits(gone, ent)], ["e"])
        again = [job("z", "b", 9, 0.5, (0.6, 1)), job("e", "b", 1, 0, (0, 0.2, "evicted"), (0.3, 1))]
        self.assertEqual([r["id"] for _, r in checks.owed_waits(again, ent)], ["z", "e"])
        # One that never started waits forever.
        never = [job("z", "b", 10, 0.5)]
        self.assertEqual(checks.owed_waits(never, ent)[0][0], float("inf"))

    PREEMPT = {"borrowing": "none", "evictions": "any", "eviction_reason": "InClusterQueue",
               "priorities": {"urgent": 1000, "research": 100},
               "urgent_on_time": {"tier": "urgent", "capacity_cpu": {"a": 320}}}

    def urgent_run(self, preempt=True, start_s=60):
        """a's research job fills a's quota; an urgent job arrives at 0.5 h.
        With preemption, the research job is evicted and the urgent one
        starts start_s (trace seconds) later; without, it waits."""
        if preempt:
            x = job("x", "a", 10, 0, (0, 0.5, "evicted"), (0.75, 2.25))
            x["evicted_by"] = ["InClusterQueue"]
            u = job("u", "a", 2, 0.5, (0.5 + start_s / H, 0.75), tier="urgent")
        else:
            x = job("x", "a", 10, 0, (0, 2))
            u = job("u", "a", 2, 0.5, (2, 2.25), tier="urgent")
        x["priority"], u["priority"] = 100, 1000
        return [x, u]

    def test_urgent_run_passes(self):
        self.assertEqual(self.failed(self.urgent_run(), self.PREEMPT), [])
        self.assertEqual(self.failed(self.urgent_run(start_s=4 * 60), self.PREEMPT), [])

    def test_urgent_job_must_start_on_time(self):
        self.assertEqual(self.failed(self.urgent_run(start_s=5 * 60), self.PREEMPT), ["policy-urgent-on-time"])
        # Preemption switched off: the urgent job waits for the research job.
        self.assertEqual(self.failed(self.urgent_run(preempt=False), self.PREEMPT), ["policy-urgent-on-time"])
        # No urgent jobs at all: nothing shows the policy worked.
        research_only = [r for r in self.urgent_run(preempt=False) if r["tier"] == "research"]
        self.assertIn("policy-urgent-on-time", self.failed(research_only, self.PREEMPT))

    def test_owed_waits_for_one_tier(self):
        # Research holds all of a's quota, yet the urgent job is owed: research
        # doesn't count against the urgent tier.
        run = self.urgent_run(preempt=False)
        self.assertEqual([r["id"] for _, r in checks.owed_waits(run, {"a": 320}, "urgent")], ["u"])
        self.assertEqual([r["id"] for _, r in checks.owed_waits(run, {"a": 64}, "urgent")], ["u"])
        self.assertEqual(checks.owed_waits(run, {"a": 32}, "urgent"), [])
        # A team without a promised capacity has no owed jobs.
        self.assertEqual(checks.owed_waits(run, {"b": 320}, "urgent"), [])

    def test_priorities_must_be_the_expected_ones(self):
        wrong = self.urgent_run()
        wrong[1]["priority"] = 0  # the urgent job had no priority class
        self.assertEqual(self.failed(wrong, self.PREEMPT), ["policy-priorities"])
        self.assertEqual(self.failed(self.urgent_run(), dict(self.PREEMPT, priorities={"urgent": 0, "research": 0})),
                         ["policy-priorities"])

    def test_tier_cap(self):
        # Research holds 8 nodes (256 CPU) of a's 10: within a 256 CPU cap.
        run = [job("x", "a", 8, 0, (0, 2)), job("u", "a", 2, 0.5, (0.5, 1), tier="urgent")]
        cap = {"borrowing": "none", "evictions": "none", "tier_cap": {"team": "a", "tier": "research", "cpu": 256}}
        self.assertEqual(self.failed(run, cap), [])
        self.assertEqual(self.failed(run, dict(cap, tier_cap={"team": "a", "tier": "research", "cpu": 224})),
                         ["policy-tier-cap"])
        # Back to back at one moment is not both at once.
        handover = [job("x", "a", 8, 0, (0, 1)), job("y", "a", 8, 0, (1, 2))]
        self.assertEqual(checks.peak_held(handover, "a", "research"), 256)

    def test_evictions_must_have_the_expected_reason(self):
        RECLAIM = dict(self.BORROW, evictions="some", eviction_reason="InCohortReclamation")
        evicted = [dict(job("x", "a", 10, 0, (0, 1, "evicted"), (1, 2)), evicted_by=["InCohortReclamation"]),
                   job("y", "a", 5, 0, (0, 1))]
        self.assertEqual(self.failed(evicted, RECLAIM), [])
        # Evicted for another reason (for example a priority preemption).
        other = copy.deepcopy(evicted)
        other[0]["evicted_by"] = ["InClusterQueue"]
        self.assertEqual(self.failed(other, RECLAIM), ["policy-evictions"])
        mixed = copy.deepcopy(evicted)
        mixed[0]["evicted_by"] = ["InCohortReclamation", "InClusterQueue"]
        self.assertEqual(self.failed(mixed, RECLAIM), ["policy-evictions"])

    def test_evictions(self):
        evicted = [job("x", "a", 10, 0, (0, 1, "evicted"), (1, 2)), job("y", "a", 5, 0, (2, 3))]
        self.assertEqual(self.failed(evicted, self.STRICT), ["policy-evictions"])
        self.assertEqual(self.failed(self.strict_run, dict(self.STRICT, evictions="some")), ["policy-evictions"])

    def test_unsound_runs_fail(self):
        lost = self.strict_run + [dict(job("w", "a", 1, 0), submitted=None)]
        self.assertEqual(self.failed(lost, self.STRICT), ["all-jobs-finished"])
        self.assertIn("all-jobs-finished", self.failed([], self.STRICT))
        late = copy.deepcopy(self.strict_run)
        late[1]["late_s"] = 3  # submitted 3 real seconds after its time
        self.assertEqual(self.failed(late, self.STRICT), ["submitted-on-time"])
        slow = copy.deepcopy(self.strict_run)
        slow[0]["runtime_s"] -= 5 * 60  # held its quota 5 real seconds too long
        self.assertEqual(self.failed(slow, self.STRICT), ["grid-keeps-up"])
        self.assertEqual(self.failed(self.strict_run, self.STRICT, spec=False), ["policy-unchanged-during-run"])
        self.assertEqual(self.failed(self.strict_run, self.STRICT, watch=False), ["observation-complete"])
        over = self.borrow_run + [job("z", "b", 10, 0, (0, 1))]
        self.assertEqual(self.failed(over, self.BORROW), ["within-capacity"])


class TraceTest(unittest.TestCase):
    params = json.loads((HERE / "traces/q1.json").read_text())

    def test_seed_decides_the_trace(self):
        one = tracegen.generate(self.params, 1)
        self.assertEqual(one, tracegen.generate(self.params, 1))
        self.assertNotEqual(tracegen.digest(one), tracegen.digest(tracegen.generate(self.params, 2)))

    def test_streams_are_independent(self):
        louder = copy.deepcopy(self.params)
        louder["streams"][0]["rate_factor"] = 10
        others = lambda p: [j for j in tracegen.generate(p, 1) if j["team"] != "equities"]
        self.assertEqual(others(self.params), others(louder))

    def test_only_the_loud_team_changes_across_q3b(self):
        # Q3's runs are the sweep's first point, so everything else must match them.
        params = [json.loads((HERE / ("traces/%s.json" % n)).read_text()) for n in ("q3", "q3b-2x", "q3b-3x")]
        for rate, p in enumerate(params, 1):
            for seed in (1, 2, 3):
                split = [[j for j in tracegen.generate(q, seed) if (j["team"] == "options") == loud]
                         for q in (params[0], p) for loud in (False, True)]
                self.assertEqual(split[0], split[2])
                self.assertAlmostEqual(len(split[3]) / len(split[1]), rate, delta=0.1 * rate)
            rest = lambda q: [{k: v for k, v in s.items() if k != "load"} for s in q.pop("streams")]
            a, b = copy.deepcopy(params[0]), copy.deepcopy(p)
            self.assertEqual(rest(a), rest(b))
            for q in (a, b):
                del q["name"], q["about"]
            self.assertEqual(a, b)

    def test_offered_load_matches_the_request_at_any_run_time(self):
        # Long enough for the average to settle. Ignoring the clipping, or
        # leaving the rate fixed while run times change, misses by far more.
        for median in (20, 60, 180):
            p = copy.deepcopy(self.params)
            p["hours"] = 4000
            p["streams"][0]["runtime_minutes"]["median"] = median
            load = tracegen.offered_load(p, tracegen.generate(p, 1))
            for stream in p["streams"]:
                self.assertAlmostEqual(load[stream["team"]], stream["load"], delta=0.06 * stream["load"])

    def test_run_times_vary_within_their_limits(self):
        times = [j["runtime_s"] / 60 for j in tracegen.generate(dict(self.params, hours=400), 1) if j["team"] == "equities"]
        self.assertEqual((min(times), max(times)), (5, 240))
        self.assertAlmostEqual(metrics.percentile(times, 50), 60, delta=3)

    def test_loud_team_sends_more_jobs(self):
        p = copy.deepcopy(self.params)
        p["hours"] = 400
        count = lambda: sum(j["team"] == "equities" for j in tracegen.generate(p, 1))
        before = count()
        p["streams"][0]["rate_factor"] = 10
        self.assertAlmostEqual(count() / before, 10, delta=1)

    def test_window_limits_when_a_stream_submits(self):
        p = copy.deepcopy(self.params)
        p["hours"] = 4000
        p["streams"][0]["window_hours"] = [1000, 3000]
        jobs = [j for j in tracegen.generate(p, 1) if j["team"] == "equities"]
        self.assertGreaterEqual(jobs[0]["t"], 1000 * 3600)
        self.assertLess(jobs[-1]["t"], 3000 * 3600)
        # The load is the load inside the window: half the hours, half the total.
        self.assertAlmostEqual(tracegen.offered_load(p, jobs)["equities"], 0.6, delta=0.04)
        # Bursts outside the window submit nothing.
        p["streams"][1]["window_hours"] = [1000, 3000]
        times = [j["t"] / 3600 for j in tracegen.generate(p, 1) if j["team"] == "futures"]
        self.assertTrue(times and min(times) >= 1000 and max(times) < 3000)

    def test_configs_are_consistent(self):
        k1 = HERE.parent
        for path in sorted((HERE / "configs").glob("*.json")):
            c = json.loads(path.read_text())
            for m in c.get("extra_manifests", []):
                self.assertTrue((k1 / m).exists(), (path.name, m))
            # A run with priority classes expects their values; one without expects 0.
            classes = c.get("priority_classes", {})
            values = {"pre-open-urgent": 1000, "research": 100, "backfill": 10}
            for tier, value in c["expect"].get("priorities", {}).items():
                self.assertEqual(value, values[classes[tier]] if tier in classes else 0, (path.name, tier))
            if "reserved" in c:
                self.assertIn(c["reserved"]["tier"], c.get("queues", {}), path.name)

    def test_job_labels_follow_the_config(self):
        import run
        j = {"id": "u", "team": "equities", "tier": "urgent", "nodes": 1, "runtime_s": 60}
        plain = run.job_manifest(j, 60)["metadata"]["labels"]
        self.assertEqual(plain["kueue.x-k8s.io/queue-name"], "equities")
        self.assertNotIn("kueue.x-k8s.io/priority-class", plain)
        slice_ = json.loads((HERE / "configs/slice.json").read_text())
        self.assertEqual(run.job_manifest(j, 60, slice_)["metadata"]["labels"]["kueue.x-k8s.io/queue-name"], "equities-urgent")
        preempt = json.loads((HERE / "configs/preempt.json").read_text())
        labels = run.job_manifest(j, 60, preempt)["metadata"]["labels"]
        self.assertEqual((labels["kueue.x-k8s.io/queue-name"], labels["kueue.x-k8s.io/priority-class"]),
                         ("equities", "pre-open-urgent"))

    def test_no_kueue_jobs_skip_the_queues(self):
        import run
        j = {"id": "j", "team": "futures", "tier": "research", "nodes": 2, "runtime_s": 600}
        m = run.job_manifest(j, 60, json.loads((HERE / "configs/no-kueue.json").read_text()))
        self.assertEqual(m["metadata"]["namespace"], "no-kueue-futures")
        self.assertNotIn("kueue.x-k8s.io/queue-name", m["metadata"]["labels"])
        self.assertEqual(m["spec"]["template"]["metadata"]["labels"], {run.JOB_LABEL: "j"})  # the pod watch's handle
        # The KWOK nodes' taint, which Kueue's flavor would otherwise tolerate for it.
        flavors = (HERE.parent / "manifests/flavors.yaml").read_text()
        self.assertEqual(m["spec"]["template"]["spec"]["tolerations"], [run.SIM_TOLERATION])
        for key, value in run.SIM_TOLERATION.items():
            self.assertIn("%s: %s" % (key, value), flavors)
        self.assertNotIn("tolerations", run.job_manifest(j, 60)["spec"]["template"]["spec"])
        plain = run.job_manifest(j, 60)
        self.assertEqual((plain["metadata"]["namespace"], plain["spec"]["template"]["metadata"]["labels"]), ("futures", {}))

    def test_kueue_settings_in_real_time(self):
        import run
        afs = json.loads((HERE / "configs/afs.json").read_text())
        # 2 trace hours and 5 trace minutes, at 60x and at 30x.
        self.assertEqual(run.kueue_settings(afs, {"time_scale": 60})["admissionFairSharing"],
                         {"usageHalfLifeTime": "120s", "usageSamplingInterval": "5s"})
        self.assertEqual(run.kueue_settings(afs, {"time_scale": 30})["admissionFairSharing"],
                         {"usageHalfLifeTime": "240s", "usageSamplingInterval": "10s"})
        self.assertEqual(run.kueue_settings(json.loads((HERE / "configs/strict.json").read_text()), {"time_scale": 60}), {})

    def test_kueue_manifest_adds_to_the_configuration(self):
        import run
        base_manifest, base = run.kueue_manifest({})
        self.assertEqual(base_manifest, run.KUEUE_CONFIG.read_text())  # nothing added: the file as it is
        self.assertTrue(base.startswith("apiVersion: config.kueue.x-k8s.io/v1beta2\nkind: Configuration\n"))
        manifest, text = run.kueue_manifest({"fairSharing": {"preemptionStrategies": ["LessThanInitialShare"]}})
        self.assertEqual(text, base + 'fairSharing: {"preemptionStrategies": ["LessThanInitialShare"]}\n')
        self.assertIn('\n    fairSharing: {"preemptionStrategies"', manifest)  # inside the ConfigMap's block

    def test_queue_watch_keeps_each_queue_apart(self):
        import run
        w = object.__new__(run.QueueWatch)
        w.teams, w.series = {"equities"}, {"usage": {}, "borrowed": {}}

        def cq(name, total, team=None):
            meta = {"name": name, "labels": {"billy-kube/team": team} if team else {}}
            return {"metadata": meta, "status": {"flavorsReservation": [
                {"name": "sim-cpu", "resources": [{"name": "cpu", "total": str(total), "borrowed": "0"}]}]}}
        w.see(cq("equities", 2144))
        w.see(cq("equities-urgent", 64, "equities"))
        w.see(cq("futures", 100))  # not a team of this run's
        w.see(cq("equities", 2080))
        self.assertEqual({k: [v for _, v in s] for k, s in w.series["usage"].items()},
                         {"equities": [2144, 2080], "equities-urgent": [64]})

    def test_usage_is_per_admitting_queue(self):
        def v(at, uid, pods, queue=None, admitted=True):
            return {"at": at, "uid": uid, "team": "equities", "pods": pods, "queue": queue,
                    "status": {"conditions": [{"type": "QuotaReserved", "status": "True" if admitted else "False",
                                               "lastTransitionTime": "x"}], "reclaimablePods": []}}
        arrivals = [v(1, "r", 2, "equities"), v(2, "u", 1, "equities-urgent"),
                    # Evicted: the admission is gone, but the quota went back to the slice.
                    v(3, "u", 1, None, admitted=False), v(4, "r", 2, "equities", admitted=False)]
        self.assertEqual(observe.usage_timeline(arrivals, 32),
                         {"equities": [(1, 64), (4, 0)], "equities-urgent": [(2, 32), (3, 0)]})

    def test_a_rarely_changing_queue_is_compared_on_its_own(self):
        # The slice's status changes once; the research queue's often. Kueue's
        # figures for each match that queue's Workloads, so the run passes,
        # though a sum per team would pair new research figures with an old
        # slice one.
        usage = {"equities": [(1, 64), (5, 96), (9, 64)], "equities-urgent": [(2, 32)]}
        observed = {"usage": usage, "kueue_usage": {k: [(t + 0.5, v) for t, v in s] for k, s in usage.items()},
                    "kueue_borrowed": {}, "clock_steps": []}
        name, ok, detail = checks.borrowing_check([], {"entitlement_cpu": {"equities": 2400}},
                                                  {"borrowing": "none"}, observed)
        self.assertTrue(ok, detail)
        observed["kueue_usage"]["equities-urgent"] = [(2.5, 64)]  # a figure the slice never held
        self.assertFalse(checks.borrowing_check([], {"entitlement_cpu": {"equities": 2400}},
                                                {"borrowing": "none"}, observed)[1])

    def test_configs_are_complete(self):
        for path in sorted((HERE / "configs").glob("*.json")):
            c = json.loads(path.read_text())
            self.assertTrue(c["about"] and isinstance(c["patch"], list), path.name)
            self.assertIn(c["expect"]["borrowing"], ("some", "none", "pool", "unmanaged"), path.name)
            self.assertEqual(c["expect"]["borrowing"] == "unmanaged", bool(c.get("no_queue")), path.name)
            self.assertEqual(bool(c["expect"].get("admission_fair_sharing")), "admission_fair_sharing" in c, path.name)
            self.assertEqual(bool(c["expect"].get("fair_sharing")), "fairSharing" in c.get("kueue_config", {}), path.name)
            self.assertIn(c["expect"]["evictions"], ("some", "none", "any"), path.name)
            if "eviction_reason" in c["expect"]:
                self.assertNotEqual(c["expect"]["evictions"], "none", path.name)


def run_file(config, seed, util, result="pass", digest=None, dirty=0):
    return "\n".join([
        "env git_commit=abc git_dirty=%d env_type=wsl2" % dirty,
        "run config=%s trace=q1 seed=%d digest=%s" % (config, seed, digest or "d%d" % seed),
        "metric name=grid utilisation=%s" % util,
        "summary result=%s" % result,
    ])


class SliceConfigTest(unittest.TestCase):
    def test_every_figure_agrees_on_the_slice_size(self):
        for cpu in (384, 512, 768):
            c = json.loads((HERE / ("configs/slice-%d.json" % cpu)).read_text())
            slice_cpu, slice_memory = (p["value"] for p in c["queue_patch"]["equities-urgent"])
            self.assertEqual((slice_cpu, slice_memory), (str(cpu), "%dGi" % (4 * cpu)))
            self.assertEqual(c["team_patch"]["equities"][0]["value"], str(2400 - cpu))
            self.assertEqual(c["reserved"]["reserved_cpu"], cpu)
            self.assertEqual(c["expect"]["urgent_on_time"]["capacity_cpu"]["equities"], cpu)
            self.assertEqual(c["expect"]["tier_cap"]["cpu"], 2400 - cpu)

    def test_the_sweeps_urgent_jobs_dont_depend_on_research(self):
        # Slice runs at one job length stand in for the others, so the urgent jobs must match.
        def urgent(name, seed):
            params = json.loads((HERE / ("traces/%s.json" % name)).read_text())
            return [j for j in tracegen.generate(params, seed) if j["tier"] == "urgent"]
        for seed in (1, 2, 3):
            self.assertEqual(urgent("q2-3h-u4", seed), urgent("q2-1h-u4", seed))
            self.assertEqual(urgent("q2-3h-u4", seed), urgent("q2-6h-u4", seed))
            self.assertEqual(urgent("q2-3h-u8", seed), urgent("q2-6h-u8", seed))


class CompareTest(unittest.TestCase):
    def table(self, *files):
        return compare.report([compare.parse(f, "f%d" % i) for i, f in enumerate(files)], ["strict", "borrow"])

    def test_medians_spread_and_paired_difference(self):
        # Seeds differ more than policies do. Per-seed differences are .1 .2 .3,
        # median .2; subtracting the medians (.8 - .5) would claim .3.
        text = self.table(run_file("strict", 1, 0.5), run_file("strict", 2, 0.2), run_file("strict", 3, 0.7),
                          run_file("borrow", 1, 0.8), run_file("borrow", 2, 0.4), run_file("borrow", 3, 0.8))
        self.assertIn("| grid utilisation | 0.500 (0.200 to 0.700) | 0.800 (0.400 to 0.800) | +0.200 (+0.100 to +0.300) |", text)

    def test_failed_runs_are_left_out_and_named(self):
        text = self.table(run_file("strict", 1, 0.5), run_file("borrow", 1, 0.9, result="fail"))
        self.assertIn("f1", text)
        self.assertNotIn("0.900", text)

    def test_few_runs_and_dirty_code_are_flagged(self):
        text = self.table(run_file("strict", 1, 0.5, dirty=1), run_file("borrow", 1, 0.6))
        self.assertIn("fewer than 3", text)
        self.assertIn("uncommitted", text)

    def test_different_traces_are_not_paired(self):
        with self.assertRaises(SystemExit):
            self.table(run_file("strict", 1, 0.5), run_file("borrow", 1, 0.6, digest="other"))


if __name__ == "__main__":
    unittest.main()
