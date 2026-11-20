#!/usr/bin/env python3
"""
bench.py - run src/main.py on every degraded sequence and score it.

Usage: python tools/bench.py [--scen A,B] [--set key=val ...] [--seqs MH_01_easy,...] [--mem]
Prints one row per (scenario, sequence) plus averages; --mem also measures
tracemalloc peak and wall time per run in a fresh process.
"""
import argparse
import glob
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from multiprocessing import Pool

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from evaluate import evaluate  # noqa: E402

COLS = ["ate", "ate_rot", "rpe1", "blind", "blind_end", "drop", "trivial"]


def load_main():
    spec = importlib.util.spec_from_file_location("pf_main", os.path.join(ROOT, "src", "main.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def job(args):
    sc, seq, params, mem = args
    imu = os.path.join(ROOT, "data/degraded", sc, seq, "imu0", "data.csv")
    gt = os.path.join(ROOT, "data/euroc", seq, "gt.csv")
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "est.txt")
        extra = {}
        if mem:
            code = ("import tracemalloc,time,sys,runpy;tracemalloc.start();t=time.perf_counter();"
                    f"sys.argv=['main.py',{imu!r},{out!r}]+{sum((['--set', f'{k}={v}'] for k, v in params.items()), [])!r};"
                    f"runpy.run_path({os.path.join(ROOT, 'src', 'main.py')!r},run_name='__main__');"
                    "print(tracemalloc.get_traced_memory()[1], time.perf_counter()-t)")
            o = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
            extra = {"peak_mb": int(o[0]) / 2**20, "wall_s": float(o[1])}
        else:
            m = load_main()
            t = time.perf_counter()
            st = m.estimate(imu, out, params)
            extra = {"wall_s": time.perf_counter() - t, "spikes": st["spike"], "stuck": st["stuck"]}
        r = evaluate(out, gt, imu)
    with open(imu) as f:
        n = sum(1 for _ in f) - 1
    extra["ms_per_s"] = extra["wall_s"] * 1000 / (n / 200.0)
    r.update(extra)
    return sc, seq, r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scen", default="A,B")
    ap.add_argument("--seqs", default="")
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--mem", action="store_true")
    ap.add_argument("--json", default="")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args()
    params = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        params[k] = float(v)
    jobs = []
    for sc in a.scen.split(","):
        seqs = a.seqs.split(",") if a.seqs else sorted(
            os.path.basename(os.path.dirname(os.path.dirname(p)))
            for p in glob.glob(os.path.join(ROOT, "data/degraded", sc, "*/imu0/data.csv")))
        jobs += [(sc, s, params, a.mem) for s in seqs]
    with Pool(min(len(jobs), 8)) as pool:
        results = pool.map(job, jobs)
    keys = COLS + ["ms_per_s"] + (["peak_mb"] if a.mem else ["spikes"])
    if not a.quiet:
        print(f"{'sc':2} {'sequence':16} " + " ".join(f"{k:>9}" for k in keys))
    by = {}
    for sc, seq, r in results:
        by.setdefault(sc, []).append(r)
        if not a.quiet:
            print(f"{sc:2} {seq:16} " + " ".join(f"{r.get(k, float('nan')):9.3f}" for k in keys))
    for sc, rs in by.items():
        mean = {k: sum(r.get(k, 0) for r in rs) / len(rs) for k in keys}
        print(f"{sc:2} {'MEAN':16} " + " ".join(f"{mean[k]:9.3f}" for k in keys))
    if a.json:
        with open(a.json, "w") as f:
            json.dump([{"sc": s, "seq": q, **r} for s, q, r in results], f, indent=1)


if __name__ == "__main__":
    main()
