"""Compare fresh processes on identical private tmux fixtures. No cache flushing."""

import argparse
import math
import os
from pathlib import Path
import select
import statistics
import sys
import time

from terminals import BIN, fixture, server, terminal


def ms(start):
    return (time.perf_counter_ns() - start) / 1e6


def sample(env, command):
    start = time.perf_counter_ns()
    with terminal(env, *command) as t:
        screen = t.until(b"claude")
        first = ms(start)
        if b"hello.blood" not in screen:
            t.until(b"hello.blood")
        preview = ms(start)
        t.send(b"q")
        assert t.process.wait(timeout=4) == 0
    return first, preview


def report(label, values):
    data = sorted(values)
    p95 = data[math.ceil(.95 * len(data)) - 1]
    return f"{label} median {statistics.median(data):.2f} ms  p95 {p95:.2f} ms"


def navigation(env, command, rounds):
    # A slow Git process must not block a selection change. Alternate rows.
    with terminal(env, *command) as t:
        t.until(b"AGENTS")
        samples = []
        for i in range(rounds):
            while select.select([t.master], [], [], .006)[0]:
                os.read(t.master, 65536)
            start = time.perf_counter_ns()
            t.send(b"k" if i % 2 else b"j")
            t.until(b"alpha" if i % 2 else b"linked")
            samples.append(ms(start))
        t.send(b"q")
        assert t.process.wait(timeout=5) == 0
    return samples


def bench(count, rounds, baseline):
    with fixture() as data, server(*data, count=count):
        env, home, _, _ = data
        programs = {"Blood": [BIN, "workspace", "$0", "client"]}
        if baseline:
            programs["Python"] = [sys.executable, "-I", "-S", baseline, "workspace", "$0", "client"]
        times = {name: [] for name in programs}
        for i in range(rounds):
            names = list(programs)
            for name in reversed(names) if i % 2 else names:
                times[name].append(sample(env, programs[name]))
        for name, results in times.items():
            first, preview = zip(*results)
            print(count, name, report("frame", first), report("preview", preview), flush=True)
        if count > 1:
            helper = home / "bin/git"
            helper.write_text(f"#!{env['SHELL']}\nsleep 2\nexit 1\n")
            helper.chmod(0o700)
            print(count, "Blood", report("redraw while Git is slow", navigation(env, programs["Blood"], rounds)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Trusted Python picker with a compatible workspace command")
    parser.add_argument("--panes", type=int, nargs="+", default=[1, 10, 50])
    parser.add_argument("--rounds", type=int, default=20)
    options = parser.parse_args()
    for panes in options.panes:
        bench(panes, options.rounds, options.baseline)
