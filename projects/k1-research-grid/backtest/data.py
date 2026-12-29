#!/usr/bin/env python3
"""Makes the real backtest's data from one public Nasdaq ITCH 5.0 day.

  data.py fetch     stream the day from its start until END; keep it compressed in the cache
  data.py extract   write one file per symbol for the SYMBOLS busiest, OPEN to UNTIL
  data.py drop      delete the compressed download

A symbol's file holds its raw messages, each behind a 2-byte length as in the
original. It starts with an Add for every order still open at OPEN, so the
book is right from the first message. manifest.json lists files and checksums.
"""

import collections
import hashlib
import json
import os
import struct
import sys
import urllib.request
import zlib
from pathlib import Path

URL = "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/12302019.NASDAQ_ITCH50.gz"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "billy-kube/itch"
RAW, OUT = CACHE / "day-start.gz", CACHE / "symbols"
MINUTE = 60 * 10**9                     # ITCH times are nanoseconds since midnight
OPEN, END = 570 * MINUTE, 630 * MINUTE  # 09:30 to 10:30, the hour that picks the symbols
UNTIL = 622 * MINUTE                    # 10:22, where the files stop: about 10 s for one setting
SYMBOLS = 18
LIMIT = 1_000_000_000                   # never download more than this
ORDER = frozenset(b"AFECXDU")           # messages that change the book
LENGTH = struct.Struct(">H")


def when(m):
    return int.from_bytes(m[5:11], "big")


def number(m, at, size):
    return int.from_bytes(m[at:at + size], "big")


def messages(chunks):
    """Every whole message in a stream of compressed chunks."""
    unzip, buffer = zlib.decompressobj(31), b""
    for chunk in chunks:
        buffer += unzip.decompress(chunk)
        at, end = 0, len(buffer)
        while at + 2 <= end:
            size = LENGTH.unpack_from(buffer, at)[0]
            if at + 2 + size > end:
                break
            yield buffer[at + 2:at + 2 + size]
            at += 2 + size
        buffer = buffer[at:]


def pieces(f, size=1 << 20):
    return iter(lambda: f.read(size), b"")


def fetch():
    CACHE.mkdir(parents=True, exist_ok=True)
    part, got = RAW.with_suffix(".part"), 0
    # A generic agent on purpose: the server needs no contact details.
    request = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=60) as web, open(part, "wb") as f:
        def saved():
            nonlocal got
            for piece in pieces(web, 1 << 18):
                got += len(piece)
                if got > LIMIT:
                    sys.exit("stopped: over %d bytes and not at END yet" % LIMIT)
                f.write(piece)
                yield piece
        for n, m in enumerate(messages(saved())):
            if n % 5_000_000 == 0:
                print("%d M messages, %d MB, %.2f h" % (n // 10**6, got // 10**6, when(m) / 60 / MINUTE), flush=True)
            if when(m) >= END:
                break
        else:
            sys.exit("the stream ended before END")
    part.rename(RAW)
    print("kept %d MB in %s" % (RAW.stat().st_size // 10**6, RAW))


def busiest(stream):
    """[(stock locate, symbol)] of the SYMBOLS with most order messages from OPEN to END."""
    count, name = collections.Counter(), {}
    for m in stream:
        if m[0] == 82:                  # R, the stock directory
            name[number(m, 1, 2)] = m[11:19].decode().strip()
        elif m[0] in ORDER and OPEN <= when(m) < END:
            count[number(m, 1, 2)] += 1
    ranked = sorted(count, key=lambda k: (-count[k], name[k]))
    return [(k, name[k]) for k in ranked[:SYMBOLS]]


def follow(orders, m):
    """Keep {order reference: its Add, with the shares still open}."""
    kind, ref = m[0], m[11:19]
    if kind in b"AF":
        orders[ref] = m[:36]
    elif kind == 68:                    # D, delete
        orders.pop(ref, None)
    elif kind == 85:                    # U, replace: new reference, shares and price
        old = orders.pop(ref, None)
        if old:
            orders[m[19:27]] = b"A" + m[1:11] + m[19:27] + old[19:20] + m[27:31] + old[24:32] + m[31:35]
    elif ref in orders:                 # E, C or X: some shares gone
        old = orders[ref]
        left = number(old, 20, 4) - number(m, 19, 4)
        if left > 0:
            orders[ref] = old[:20] + left.to_bytes(4, "big") + old[24:]
        else:
            del orders[ref]


def slices(stream, wanted, until):
    """{locate: [messages]}: the orders open at OPEN, then what follows before `until`."""
    book, out = {k: {} for k in wanted}, {}
    for m in stream:
        at = when(m)
        if at >= until:
            break
        if at >= OPEN and not out:
            out = {k: [b"A" + a[1:] for a in orders.values()] for k, orders in book.items()}
        k = number(m, 1, 2)
        if k in book and m[0] in ORDER:
            if out:
                out[k].append(m)
            else:
                follow(book[k], m)
    return out


def write(out, names, folder, until):
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        old.unlink()
    files = []
    for k, msgs in out.items():
        data = b"".join(LENGTH.pack(len(m)) + m for m in msgs)
        (folder / (names[k] + ".itch")).write_bytes(data)
        files.append({"symbol": names[k], "messages": len(msgs), "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {"source": URL, "from_ns": OPEN, "until_ns": until, "files": files}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    return manifest


def extract():
    with open(RAW, "rb") as f:
        top = busiest(messages(pieces(f)))
    with open(RAW, "rb") as f:
        out = slices(messages(pieces(f)), [k for k, _ in top], UNTIL)
    for one in write(out, dict(top), OUT, UNTIL)["files"]:
        print(one["symbol"], one["messages"])


if __name__ == "__main__":
    steps = {"fetch": fetch, "extract": extract, "drop": lambda: RAW.unlink(missing_ok=True)}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    steps[sys.argv[1]]()
