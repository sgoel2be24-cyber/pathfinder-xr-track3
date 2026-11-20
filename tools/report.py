#!/usr/bin/env python3
"""report.py - turn a bench.py --json file into the README results table."""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def table(rows):
    seqs = sorted({r["seq"] for r in rows})
    by = {(r["sc"], r["seq"]): r for r in rows}
    out = ["| sequence | constant [m] | ATE A [m] | ATE B [m] | blind A [m] | blind B [m] | drop A [m] | RPE 1 s A [m] |",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for s in seqs:
        a, b = by.get(("A", s)), by.get(("B", s))
        out.append(f"| {s} | {a['trivial']:.2f} | **{a['ate']:.2f}** | {b['ate']:.2f} | {a['blind']:.2f} | "
                   f"{b['blind']:.2f} | {a['drop']:.2f} | {a['rpe1']:.2f} |")

    def mean(sc, k):
        v = [by[(sc, s)][k] for s in seqs if (sc, s) in by]
        return sum(v) / len(v)
    out.append(f"| **mean** | {mean('A', 'trivial'):.2f} | **{mean('A', 'ate'):.2f}** | {mean('B', 'ate'):.2f} | "
               f"{mean('A', 'blind'):.2f} | {mean('B', 'blind'):.2f} | {mean('A', 'drop'):.2f} | {mean('A', 'rpe1'):.2f} |")
    rel_a = 1 - mean("A", "ate") / mean("A", "trivial")
    rel_b = 1 - mean("B", "ate") / mean("B", "trivial")
    eff = ""
    if "peak_mb" in rows[0]:
        eff = (f"\n\nEfficiency over all runs: peak heap {max(r['peak_mb'] for r in rows):.2f} MB (max), "
               f"compute {sum(r['ms_per_s'] for r in rows) / len(rows):.1f} ms per IMU second under tracemalloc.")
    return "\n".join(out) + f"\n\nATE reduction vs constant position: **{rel_a:.0%} (A)**, **{rel_b:.0%} (B)**." + eff


def main():
    rows = json.load(open(sys.argv[1]))
    t = table(rows)
    readme = os.path.join(ROOT, "README.md")
    s = open(readme).read()
    block = f"<!-- RESULTS:BEGIN -->\n{t}\n<!-- RESULTS:END -->"
    if "RESULTS_TABLE" in s:
        s = s.replace("RESULTS_TABLE", block)
    else:
        s = re.sub(r"<!-- RESULTS:BEGIN -->.*?<!-- RESULTS:END -->", lambda m: block, s, flags=re.S)
    open(readme, "w").write(s)
    print(t)


if __name__ == "__main__":
    main()
