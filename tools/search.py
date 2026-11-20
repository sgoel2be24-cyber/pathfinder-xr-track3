#!/usr/bin/env python3
"""
search.py - random search over src/main.py tuning parameters.

Objective (lower is better), averaged over all (scenario, sequence) pairs and
normalised by each sequence's constant-position ATE so long and short flights
weigh the same; weights follow the track's scoring (waypoints 30, blind 20,
dropout 10):
    J = mean( 0.5*ate + 0.33*blind + 0.17*drop ) / trivial

Usage: python tools/search.py N_TRIALS [--scen A,B] [--seed S] [--around results.json]
"""
import argparse
import glob
import json
import math
import os
import random
import sys
from multiprocessing import Pool

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from bench import job  # noqa: E402

SPACE = {  # name: (low, high, log-scale)
    "att_kp": (0.01, 1.0, True),
    "att_ki": (0.0005, 0.05, True),
    "att_tau": (0.2, 5.0, True),
    "q_acc": (0.1, 2.0, True),
    "q_acc_gap": (0.3, 5.0, True),
    "q_bias": (0.0003, 0.03, True),
    "bias0": (0.03, 0.5, True),
    "sig_v": (0.3, 10.0, True),
    "sig_p_xy": (2.0, 60.0, True),
    "sig_p_z": (0.3, 10.0, True),
    "sig_drag": (0.3, 3.0, True),
    "drag_win": (20.0, 200.0, True),
    "drag_k": (0.15, 0.25, False),
}


def sample(rng, center=None, scale=1.0):
    out = {}
    for k, (lo, hi, lg) in SPACE.items():
        if center is None:
            u = rng.random()
            out[k] = math.exp(math.log(lo) + u * (math.log(hi) - math.log(lo))) if lg else lo + u * (hi - lo)
        else:
            c = center[k]
            if lg:
                v = math.exp(math.log(c) + rng.gauss(0, 0.35 * scale))
            else:
                v = c + rng.gauss(0, 0.1 * (hi - lo) * scale)
            out[k] = min(hi, max(lo, v))
    return out


def objective(results):
    js = []
    for r in results:
        tr = r["trivial"]
        drop = r["drop"] if r["drop"] == r["drop"] else r["ate"]
        js.append((0.5 * r["ate"] + 0.33 * r["blind"] + 0.17 * drop) / tr)
    return sum(js) / len(js)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("n", type=int)
    ap.add_argument("--scen", default="A,B")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--around", default="")
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "search.json"))
    a = ap.parse_args()
    rng = random.Random(a.seed)
    pairs = []
    for sc in a.scen.split(","):
        for pth in sorted(glob.glob(os.path.join(ROOT, "data/degraded", sc, "*/imu0/data.csv"))):
            pairs.append((sc, pth.split(os.sep)[-3]))
    hist = []
    if os.path.exists(a.out):
        hist = json.load(open(a.out))
    center = None
    if a.around:
        best = min(json.load(open(a.around)), key=lambda h: h["J"])
        center = best["params"]
    configs = [sample(rng, center, scale=1.0 - 0.7 * i / max(1, a.n)) if center else sample(rng)
               for i in range(a.n)]
    if center:
        configs[0] = dict(center)
    jobs = [(sc, seq, cfg, False) for cfg in configs for sc, seq in pairs]
    with Pool(os.cpu_count()) as pool:
        res = pool.map(job, jobs, chunksize=1)
    for i, cfg in enumerate(configs):
        rs = [r for (_s, _q, r) in res[i * len(pairs):(i + 1) * len(pairs)]]
        J = objective(rs)
        ate = sum(r["ate"] / r["trivial"] for r in rs) / len(rs)
        hist.append({"J": J, "ate_rel": ate, "params": cfg, "pairs": len(pairs)})
    hist.sort(key=lambda h: h["J"])
    json.dump(hist, open(a.out, "w"), indent=1)
    for h in hist[:5]:
        print(f"J={h['J']:.4f} ate_rel={h['ate_rel']:.3f} " +
              " ".join(f"{k}={v:.4g}" for k, v in h["params"].items()))


if __name__ == "__main__":
    main()
