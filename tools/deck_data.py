#!/usr/bin/env python3
"""
deck_data.py - numbers and series for the slides / README / demo video:

  ablation   mean ATE over all scenario-A sequences for
             naive integration, constant position, bounded-motion priors only,
             + rotor drag (full)
  overlay    top-down GT vs aligned estimate for one sequence
  degrade    what the degradation did to that sequence (from meta.json)

Writes results/deck_data.json
"""
import json
import os
import subprocess
import sys
import tempfile
import warnings

import numpy as np

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from evaluate import evaluate, load_est, load_gt, umeyama  # noqa: E402

SEQS = ["MH_01_easy", "MH_02_easy", "MH_03_medium", "MH_04_difficult", "MH_05_difficult", "V1_01_easy",
        "V1_02_medium", "V1_03_difficult", "V2_01_easy", "V2_02_medium", "V2_03_difficult"]
VARIANTS = {
    "naive": ["--set", "sig_v=1e6", "--set", "sig_p_xy=1e6", "--set", "sig_p_z=1e6", "--set", "drag_k=0"],
    "priors": ["--set", "drag_k=0"],
    "full": [],
}


def run(sc, seq, extra, out):
    imu = os.path.join(ROOT, "data/degraded", sc, seq, "imu0/data.csv")
    subprocess.run([sys.executable, os.path.join(ROOT, "src/main.py"), imu, out] + extra, check=True)
    return evaluate(out, os.path.join(ROOT, "data/euroc", seq, "gt.csv"), imu)


def main():
    overlay_seq = sys.argv[1] if len(sys.argv) > 1 else "MH_04_difficult"
    data = {"ablation": {}, "per_seq": {}}
    with tempfile.TemporaryDirectory() as td:
        for name, extra in VARIANTS.items():
            ates = []
            for seq in SEQS:
                r = run("A", seq, extra, os.path.join(td, f"{name}_{seq}.txt"))
                ates.append(r["ate"])
                data["per_seq"].setdefault(seq, {})[name] = r["ate"]
                data["per_seq"][seq]["constant"] = r["trivial"]
            data["ablation"][name] = float(np.mean(ates))
        data["ablation"]["constant"] = float(np.mean([data["per_seq"][s]["constant"] for s in SEQS]))
        # overlay
        est = os.path.join(td, f"full_{overlay_seq}.txt")
        te, pe, _ = load_est(est)
        tg, pg, _ = load_gt(os.path.join(ROOT, "data/euroc", overlay_seq, "gt.csv"))
        te_u, iu = np.unique(te, return_index=True)
        j = np.searchsorted(tg, te_u).clip(0, len(tg) - 1)
        ok = np.abs(tg[j] - te_u) < 3_000_000
        E, Gp = pe[iu][ok], pg[j[ok]]
        R, t = umeyama(E, Gp)
        Ea = E @ R.T + t
        step = max(1, len(Ea) // 350)
        data["overlay"] = {"seq": overlay_seq, "gt": Gp[::step, :2].round(3).tolist(),
                           "est": Ea[::step, :2].round(3).tolist()}
        naive = os.path.join(td, f"naive_{overlay_seq}.txt")
        _, pn, _ = load_est(naive)
        En = pn[iu][ok]
        Rn, tn = umeyama(En, Gp)
        data["overlay"]["naive_final_err_m"] = float(np.linalg.norm((En @ Rn.T + tn)[-1] - Gp[-1]))
    data["degrade"] = json.load(open(os.path.join(ROOT, "data/degraded/A", overlay_seq, "meta.json")))
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    json.dump(data, open(os.path.join(ROOT, "results/deck_data.json"), "w"), indent=1)
    print(json.dumps(data["ablation"], indent=1))
    print({s: {k: round(v, 2) for k, v in d.items()} for s, d in data["per_seq"].items()})


if __name__ == "__main__":
    main()
