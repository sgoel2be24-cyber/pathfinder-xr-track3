#!/usr/bin/env python3
"""
evaluate.py - score an estimated TUM trajectory against EuRoC ground truth,
mirroring what the organisers describe (evo-style SE(3) Umeyama alignment,
ATE RMSE, RPE), plus the track-specific segments:

  ate        ATE RMSE over all ground-truth-covered poses [m]
  ate_rot    orientation error RMSE after the same alignment [deg]
  rpe1       translational RPE over 1 s windows [m]
  blind      position error RMSE inside the final blind 5 s (global alignment) [m]
  blind_end  position error at the last GT-covered blind pose [m]
  drop       position error RMSE within 1 s after each dropout gap [m]

Usage: python tools/evaluate.py estimated_trajectory.txt gt.csv degraded_imu.csv
"""
import sys

import warnings

import numpy as np

warnings.filterwarnings("ignore", category=RuntimeWarning)


def load_est(path):
    rows = []
    with open(path) as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            s, rest = line.split(" ", 1)
            sec, _, frac = s.partition(".")
            ns = int(sec) * 10**9 + int((frac + "000000000")[:9])
            rows.append([ns] + [float(x) for x in rest.split()])
    a = np.array(rows, dtype=object)
    t = np.array([r[0] for r in rows], dtype=np.int64)
    v = np.array([r[1:] for r in rows], dtype=float)
    return t, v[:, :3], v[:, 3:7]  # xyz, (qx qy qz qw)


def load_gt(path):
    g = np.loadtxt(path, delimiter=",", comments="#")
    t = np.array([int(x) for x in np.loadtxt(path, delimiter=",", comments="#", usecols=0, dtype=np.int64)])
    q = g[:, [5, 6, 7, 4]]  # x y z w
    return t, g[:, 1:4], q


def load_imu_ts(path):
    return np.loadtxt(path, delimiter=",", comments="#", usecols=0, dtype=np.int64)


def umeyama(src, dst):
    mu_s, mu_d = src.mean(0), dst.mean(0)
    C = (dst - mu_d).T @ (src - mu_s) / len(src)
    U, D, Vt = np.linalg.svd(C)
    S = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[2, 2] = -1
    R = U @ S @ Vt
    t = mu_d - R @ mu_s
    return R, t


def qmat(q):  # x y z w
    x, y, z, w = q.T
    return np.stack([np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)], -1),
                     np.stack([2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)], -1),
                     np.stack([2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)], -1)], -2)


def evaluate(est_path, gt_path, imu_path, blind_s=5.0):
    te, pe, qe = load_est(est_path)
    tg, pg, qg = load_gt(gt_path)
    ti = load_imu_ts(imu_path)
    res = {"rows_ok": int(len(te) == len(ti) and np.all(te == ti))}
    # unique est timestamps (duplicates carry identical poses)
    te_u, iu = np.unique(te, return_index=True)
    pe_u, qe_u = pe[iu], qe[iu]
    j = np.searchsorted(tg, te_u).clip(1, len(tg) - 1)
    j = np.where(np.abs(tg[j - 1] - te_u) < np.abs(tg[j] - te_u), j - 1, j)
    ok = np.abs(tg[j] - te_u) <= 3_000_000
    E, Gp, Gq, T = pe_u[ok], pg[j[ok]], qg[j[ok]], te_u[ok]
    Eq = qe_u[ok]
    R, t = umeyama(E, Gp)
    Ea = E @ R.T + t
    err = np.linalg.norm(Ea - Gp, axis=1)
    res["ate"] = float(np.sqrt((err ** 2).mean()))
    Re = R @ qmat(Eq)
    Rg = qmat(Gq)
    dR = np.einsum("nji,njk->nik", Rg, Re)
    ang = np.degrees(np.arccos(np.clip((np.trace(dR, axis1=1, axis2=2) - 1) / 2, -1, 1)))
    res["ate_rot"] = float(np.sqrt((ang ** 2).mean()))
    # RPE over 1 s
    k = np.searchsorted(T, T + 1_000_000_000)
    m = k < len(T)
    a, b = np.nonzero(m)[0], k[m]
    d_est = Ea[b] - Ea[a]
    d_gt = Gp[b] - Gp[a]
    res["rpe1"] = float(np.sqrt((np.linalg.norm(d_est - d_gt, axis=1) ** 2).mean()))
    # blind segment: last blind_s seconds of the input
    tb = ti[-1] - int(blind_s * 1e9)
    mb = T >= tb
    res["blind"] = float(np.sqrt((err[mb] ** 2).mean())) if mb.any() else float("nan")
    res["blind_end"] = float(err[mb][-1]) if mb.any() else float("nan")
    res["blind_cov"] = float((T[mb][-1] - T[mb][0]) * 1e-9) if mb.sum() > 1 else 0.0
    # dropouts: poses within 1 s after each gap > 3 nominal periods (outside blind)
    tu = np.unique(ti)
    dt = np.median(np.diff(tu))
    gaps = np.nonzero(np.diff(tu) > 3 * dt)[0]
    md = np.zeros(len(T), bool)
    for gidx in gaps:
        g_end = tu[gidx + 1]
        if g_end >= tb:
            continue
        md |= (T >= g_end) & (T < g_end + 1_000_000_000)
    res["drop"] = float(np.sqrt((err[md] ** 2).mean())) if md.any() else float("nan")
    res["n_gaps"] = int(len(gaps))
    res["trivial"] = float(np.sqrt(((Gp - Gp.mean(0)) ** 2).sum(1).mean()))
    return res


if __name__ == "__main__":
    r = evaluate(*sys.argv[1:4])
    print(" ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}" for k, v in r.items()))
