#!/usr/bin/env python3
"""One task of the parameter sweep: a toy backtest on real order messages.

The sweep is 72 settings on every symbol. It is divided one of two ways:
  setting   task i of n takes every n-th setting, on every symbol (equal tasks)
  symbol    task i takes every setting on one symbol (as uneven as the symbols)

Usage: backtest.py <data dir> <setting|symbol> <tasks> [task]
The task defaults to $JOB_COMPLETION_INDEX. Writes one JSON line to stdout and to
/dev/termination-log, so that it ends up in the pod's status. Times are the
machine's monotonic clock, which pods share with the runner on a kind node.
"""

import gc
import hashlib
import json
import os
import signal
import struct
import sys
import time
from heapq import heappop, heappush
from pathlib import Path

WINDOWS = (50, 100, 200, 400, 800, 1600, 3200, 6400, 12800, 25600, 51200, 102400)  # messages
EDGES = (1, 2, 4, 8, 16, 32)            # hundredths of a percent from the average
SETTINGS = [(w, e) for w in WINDOWS for e in EDGES]
LENGTH = struct.Struct(">H")


def load(path):
    data, at, out = path.read_bytes(), 0, []
    while at < len(data):
        size = LENGTH.unpack_from(data, at)[0]
        out.append(data[at + 2:at + 2 + size])
        at += 2 + size
    return out


def backtest(messages, window, edge):
    """Rebuild the book message by message. Hold at most one share either way: sell
    when the mid is `edge` above its moving average, buy when below. (trades, cash)
    in 1/10000 dollars. A toy: no fees, no queue, fills at the best price."""
    number = int.from_bytes
    orders, sides, best = {}, ({}, {}), [0, 0]      # best bid, best ask; 0 for none
    queues, sign = ([], []), (-1, 1)                # each side's prices, best first; may hold old ones
    average, step, position, cash, trades = 0.0, 2 / (window + 1), 0, 0, 0

    def change(side, price, shares):
        levels = sides[side]
        before = levels.get(price, 0)
        if before + shares > 0:
            levels[price] = before + shares
            if before:
                return
            heappush(queues[side], sign[side] * price)
        else:
            levels.pop(price, None)
            if price != best[side]:
                return
        queue = queues[side]
        while queue and abs(queue[0]) not in levels:
            heappop(queue)
        best[side] = abs(queue[0]) if queue else 0

    for m in messages:
        kind = m[0]
        if kind == 65 or kind == 70:                # A, F: add
            side, price, shares = 0 if m[19] == 66 else 1, number(m[32:36], "big"), number(m[20:24], "big")
            orders[m[11:19]] = (side, price, shares)
            change(side, price, shares)
        elif kind == 68 or kind == 85:              # D: delete, U: replace
            old = orders.pop(m[11:19], None)
            if old:
                side, price, shares = old
                change(side, price, -shares)
                if kind == 85:
                    price, shares = number(m[31:35], "big"), number(m[27:31], "big")
                    orders[m[19:27]] = (side, price, shares)
                    change(side, price, shares)
        else:                                       # E, C, X: some shares gone
            old = orders.get(m[11:19])
            if old:
                side, price, shares = old
                gone = min(shares, number(m[19:23], "big"))
                if gone == shares:
                    del orders[m[11:19]]
                else:
                    orders[m[11:19]] = (side, price, shares - gone)
                change(side, price, -gone)
        bid, ask = best
        if bid and ask and bid < ask:
            mid = (bid + ask) / 2
            average = average + step * (mid - average) if average else mid
            away = (mid - average) / mid * 1e4
            if away > edge and position > -1:
                position, cash, trades = position - 1, cash + bid, trades + 1
            elif away < -edge and position < 1:
                position, cash, trades = position + 1, cash - ask, trades + 1
    return trades, cash


def share(by, tasks, task, symbols):
    """The (symbol, [settings]) a task works through."""
    if by == "symbol":
        if tasks != len(symbols):
            raise ValueError("dividing by symbol needs %d tasks" % len(symbols))
        return [(symbols[task], SETTINGS)]
    if len(SETTINGS) % tasks:
        raise ValueError("%d settings don't divide into %d tasks" % (len(SETTINGS), tasks))
    return [(s, SETTINGS[task::tasks]) for s in symbols]


def fingerprint(symbol, setting, result):
    """A number to add up: the whole sweep's sum is the same however it was divided."""
    text = json.dumps([symbol, setting, result]).encode()
    return int.from_bytes(hashlib.sha256(text).digest()[:6], "big")


def run(folder, by, tasks, task):
    began = time.monotonic()
    symbols = [f["symbol"] for f in json.loads((folder / "manifest.json").read_text())["files"]]
    total = passes = count = 0
    loading = 0.0
    gc.disable()                        # nothing here makes cycles, and there are millions of objects
    for symbol, settings in share(by, tasks, task, symbols):
        at = time.monotonic()
        messages = load(folder / (symbol + ".itch"))
        loading += time.monotonic() - at
        for setting in settings:
            total += fingerprint(symbol, setting, backtest(messages, *setting))
            passes, count = passes + 1, count + len(messages)
    return {"task": task, "began": round(began, 3), "ended": round(time.monotonic(), 3),
            "cpu_s": round(time.process_time(), 3), "load_s": round(loading, 3), "passes": passes, "messages": count, "sum": total}


if __name__ == "__main__":
    # As a container's first process it would otherwise ignore the request to stop.
    signal.signal(signal.SIGTERM, lambda *_: os._exit(143))
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    index = sys.argv[4] if len(sys.argv) == 5 else os.environ["JOB_COMPLETION_INDEX"]
    line = json.dumps(run(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(index)))
    print(line)
    if os.environ.get("KUBERNETES_SERVICE_HOST"):
        Path("/dev/termination-log").write_text(line)
