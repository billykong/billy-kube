#!/usr/bin/env python3
"""Tests for the real backtest, on hand-made ITCH messages and pods."""

import json
import tempfile
import unittest
import zlib
from pathlib import Path

import backtest
import data
import sweep

MIN = data.MINUTE


def head(kind, stock, at):
    return kind.encode() + stock.to_bytes(2, "big") + b"\0\0" + at.to_bytes(6, "big")


def directory(stock, symbol, at=0):
    return head("R", stock, at) + symbol.ljust(8).encode() + b"\0" * 20


def add(stock, at, ref, side, shares, price, kind="A"):
    return (head(kind, stock, at) + ref.to_bytes(8, "big") + side.encode() + shares.to_bytes(4, "big")
            + b"STOCK   " + price.to_bytes(4, "big") + (b"MPID" if kind == "F" else b""))


def delete(stock, at, ref):
    return head("D", stock, at) + ref.to_bytes(8, "big")


def cancel(stock, at, ref, shares, kind="X"):
    return head(kind, stock, at) + ref.to_bytes(8, "big") + shares.to_bytes(4, "big")


def replace(stock, at, ref, new, shares, price):
    return head("U", stock, at) + b"".join((ref.to_bytes(8, "big"), new.to_bytes(8, "big"),
                                            shares.to_bytes(4, "big"), price.to_bytes(4, "big")))


def packed(msgs):
    return b"".join(data.LENGTH.pack(len(m)) + m for m in msgs)


def zipped(msgs, size=7):
    z = zlib.compressobj(wbits=31)
    raw = z.compress(packed(msgs)) + z.flush()
    return [raw[i:i + size] for i in range(0, len(raw), size)]


class Data(unittest.TestCase):
    def test_messages_survive_being_cut_into_pieces(self):
        msgs = [directory(1, "AA"), add(1, 5, 9, "B", 100, 5000), delete(1, 6, 9)]
        self.assertEqual(list(data.messages(zipped(msgs))), msgs)

    def test_busiest_counts_only_order_messages_in_the_hour(self):
        early = [add(1, data.OPEN - 1, i, "B", 1, 1) for i in range(9)]
        late = [add(2, data.OPEN, 100 + i, "B", 1, 1) for i in range(3)] + [add(1, data.OPEN, 200, "B", 1, 1)]
        got = data.busiest([directory(1, "AA"), directory(2, "BB")] + early + late + [add(1, data.END, 300, "B", 1, 1)] * 9)
        self.assertEqual(got, [(2, "BB"), (1, "AA")])

    def test_files_start_from_the_orders_open_at_the_open(self):
        o = data.OPEN
        msgs = [add(1, 1, 1, "B", 100, 50), add(1, 2, 2, "S", 100, 60, "F"), add(1, 3, 3, "S", 10, 70), add(2, 3, 9, "S", 1, 1),
                cancel(1, 4, 1, 30), cancel(1, 5, 3, 10, "E"), replace(1, 6, 2, 4, 80, 61), delete(2, 7, 9),
                delete(1, o, 1), delete(1, o + 9, 4)]
        out = data.slices(msgs, [1, 2], o + 9)
        self.assertEqual(out[2], [])
        self.assertEqual([(m[:1], m[11:36]) for m in out[1][:2]],
                         [(b"A", add(1, 0, 1, "B", 70, 50)[11:36]), (b"A", add(1, 0, 4, "S", 80, 61)[11:36])])
        self.assertEqual(out[1][2:], [delete(1, o, 1)])


def shuffle_market(n):
    """A small market whose price moves up and down, as messages."""
    msgs = [add(1, 0, 1, "B", 10, 9990), add(1, 0, 2, "S", 10, 10010)]
    ref = 3
    for i in range(n):
        move = (i // 7 % 5 - 2) * 20
        msgs += [replace(1, i, ref - 2, ref, 10, 9990 + move), replace(1, i, ref - 1, ref + 1, 10, 10010 + move)]
        ref += 2
    return msgs


class Backtest(unittest.TestCase):
    def test_a_trade_by_hand(self):
        # Mid 100, then 102 (2% up): with an average that has moved only part of the way, sell at the bid.
        msgs = [add(1, 0, 1, "B", 10, 99), add(1, 0, 2, "S", 10, 101),
                add(1, 0, 3, "S", 10, 105), delete(1, 0, 2)]
        self.assertEqual(backtest.backtest(msgs, 99, 32), (1, 99))
        self.assertEqual(backtest.backtest(msgs, 99, 500), (0, 0))

    def test_the_book_follows_every_kind_of_message(self):
        # All orders at the best price go one way or another; the next price then counts.
        for gone in ([delete(1, 0, 2)], [cancel(1, 0, 2, 10)], [cancel(1, 0, 2, 4, "E"), cancel(1, 0, 2, 6, "C")],
                     [replace(1, 0, 2, 7, 10, 109)]):
            msgs = [add(1, 0, 1, "B", 10, 99), add(1, 0, 2, "S", 10, 101), add(1, 0, 3, "S", 10, 105)] + gone
            self.assertEqual(backtest.backtest(msgs, 99, 32), (1, 99), gone)
        part = [add(1, 0, 1, "B", 10, 99), add(1, 0, 2, "S", 10, 101), add(1, 0, 3, "S", 10, 105), cancel(1, 0, 2, 9)]
        self.assertEqual(backtest.backtest(part, 99, 32), (0, 0))

    def test_the_sum_does_not_depend_on_the_division(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            data.write({1: shuffle_market(60), 2: shuffle_market(25)}, {1: "AA", 2: "BB"}, folder, data.END)
            sums = set()
            for by, tasks in (("setting", 72), ("setting", 18), ("setting", 6), ("symbol", 2)):
                got = [backtest.run(folder, by, tasks, i) for i in range(tasks)]
                sums.add((sum(g["sum"] for g in got), sum(g["passes"] for g in got), sum(g["messages"] for g in got)))
            self.assertEqual(len(sums), 1)
            self.assertEqual(sums.pop()[1], 144)
            self.assertTrue(any(backtest.backtest(backtest.load(folder / "AA.itch"), *s)[0] for s in backtest.SETTINGS))

    def test_uneven_divisions_are_refused(self):
        self.assertRaises(ValueError, backtest.share, "setting", 7, 0, ["AA"])
        self.assertRaises(ValueError, backtest.share, "symbol", 3, 0, ["AA"])


def pod(job, task, created, running, ended, ok=True, deleted=None, report=(10, 5)):
    return {"job": job, "task": task, "created": created, "running": running, "ended": ended, "deleted": deleted,
            "exit": None if ended is None else 0 if ok else 143, "node": sweep.WORKER,
            "report": {"began": running, "ended": ended, "cpu_s": 1.0, "load_s": 0.5, "sum": report[0], "passes": report[1]} if ok and ended else None}


RUN = {"by": "setting", "tasks": 3, "at_once": 2, "evict": True, "repeat": 1}
WANT = {"sum": 30, "passes": 15}


def evicted_run():
    """Two at once; task 0 is done and 1 and 2 are running when the eviction comes at 20."""
    pods = [pod("sweep", 0, 0, 2, 12), pod("sweep", 1, 0, 2, 21, ok=False, deleted=20.5),
            pod("sweep", 2, 12, 14, 22, ok=False, deleted=20.5), pod("reclaim", 0, 20, 23, 30),
            pod("sweep", 1, 31, 33, 50), pod("sweep", 2, 31, 33, 45)]
    jobs = {"sweep": {"admitted": [0, 31], "flavors": ["real", "real"], "evictions": [[20, "InCohortReclamation"]], "finished": 50},
            "reclaim": {"admitted": [20], "flavors": ["real"], "evictions": [], "finished": 30}}
    return pods, jobs


class Runs(unittest.TestCase):
    def failing(self, r, pods, jobs, want=WANT):
        return [n for n, ok, _ in sweep.check(r, pods, jobs, want, True, True) if not ok]

    def test_the_plan_is_the_33_runs_decided(self):
        runs = sweep.plan()
        self.assertEqual(len(runs), 33)
        self.assertEqual(len(set(map(sweep.name, runs))), 33)
        self.assertEqual(sum(r["evict"] for r in runs), 9)
        self.assertEqual(sum(r["tasks"] == 18 and not r["evict"] for r in runs), 18)
        self.assertEqual([r["evict"] for r in runs[:2]].count(True), 1)

    def test_what_an_eviction_costs(self):
        pods, jobs = evicted_run()
        f = sweep.figures(RUN, pods, jobs, {"sweep": 0})
        self.assertEqual((f["spent_pod_s"], f["lost_pod_s"], f["pods_lost"]), (12 + 20 + 8, 28, 2))
        self.assertEqual((f["finished_again"], f["last_stop_s"], f["resumed_after_s"], f["sweep_s"]), (0, 2, 11, 50))

    def test_a_task_run_twice_is_counted(self):
        pods, jobs = evicted_run()
        f = sweep.figures(RUN, pods + [pod("sweep", 0, 31, 33, 40)], jobs, {"sweep": 0})
        self.assertEqual((f["finished_again"], f["pods_lost"], f["lost_pod_s"]), (1, 2, 12 + 28))

    def test_a_good_run_passes(self):
        self.assertEqual(self.failing(RUN, *evicted_run()), [])

    def test_bad_runs_fail(self):
        pods, jobs = evicted_run()
        self.assertEqual(self.failing(dict(RUN, evict=False), pods, jobs), ["policy-evictions"])
        self.assertEqual(self.failing(dict(RUN, at_once=3), pods, jobs), ["tasks-at-once"])
        self.assertEqual(self.failing(RUN, pods, jobs, {"sum": 31, "passes": 15}), ["same-results"])
        self.assertIn("all-tasks-finished", self.failing(RUN, pods[:-1], jobs))
        self.assertEqual(self.failing(RUN, pods + [pod("sweep", 1, 21, 22, 23, ok=False)], jobs), ["no-task-failed"])
        pods[3]["node"] = "grid-cpu-1"
        self.assertEqual(self.failing(RUN, pods, jobs), ["on-the-real-node"])

    def test_the_watch_reads_a_pod(self):
        w = sweep.PodWatch.__new__(sweep.PodWatch)
        w.pods = {}
        base = {"metadata": {"uid": "u", "labels": {sweep.LABEL: "sweep"},
                             "annotations": {"batch.kubernetes.io/job-completion-index": "4"}}, "spec": {"nodeName": "n"}}
        for state in ({}, {"running": {"startedAt": "x"}}, {"terminated": {"exitCode": 0, "message": json.dumps({"sum": 3})}}):
            w.see(dict(base, status={"containerStatuses": [{"state": state}]} if state else {}))
        p = w.pods["u"]
        self.assertEqual((p["task"], p["node"], p["exit"], p["report"]), (4, "n", 0, {"sum": 3}))
        self.assertLessEqual(p["created"], p["running"])
        self.assertLessEqual(p["running"], p["ended"])

    def test_the_queue_patch_finds_the_real_flavor(self):
        flavors = [{"name": "sim-cpu"}, {"name": "real"}]
        paths = [x["path"] for x in sweep.queue_patch({"resourceGroups": [{"flavors": flavors}]})]
        self.assertIn("/spec/resourceGroups/0/flavors/1/resources/0/nominalQuota", paths)


if __name__ == "__main__":
    unittest.main()
