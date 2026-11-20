#!/usr/bin/env python3
"""
test_inputs.py - robustness checks for src/main.py on input variants.

Every case must: run without error, emit exactly one pose per input row with
the input's timestamps (ns -> s), unit quaternions and finite numbers.
Cases that keep the sensor content intact must also give (nearly) the same
trajectory as the plain EuRoC file.
"""
import os
import subprocess
import sys
import tempfile
import zipfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(ROOT, "src", "main.py")
SRC = os.path.join(ROOT, "data/degraded/A/V1_02_medium/imu0/data.csv")
G = 9.80665


def run(inp, out):
    r = subprocess.run([sys.executable, MAIN, inp, out], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[-800:])


def read_out(path):
    ts, vals = [], []
    for line in open(path):
        if line.startswith("#"):
            continue
        a = line.split()
        sec, _, frac = a[0].partition(".")
        ts.append(int(sec) * 10**9 + int((frac + "000000000")[:9]))
        vals.append([float(x) for x in a[1:]])
    return np.array(ts, dtype=np.int64), np.array(vals)


def check(name, inp, ts_ns, ref=None, tol=None, td=None):
    out = os.path.join(td, name + ".txt")
    try:
        run(inp, out)
        t, v = read_out(out)
        assert len(t) == len(ts_ns), f"rows {len(t)} != {len(ts_ns)}"
        assert np.all(np.abs(t - ts_ns) <= 1), "timestamps differ"
        assert np.all(np.isfinite(v)), "non-finite values"
        qn = np.linalg.norm(v[:, 3:7], axis=1)
        assert np.all(np.abs(qn - 1) < 1e-5), "non-unit quaternion"
        msg = ""
        if ref is not None:
            d = np.abs(v[:, :3] - ref[:, :3]).max()
            msg = f"max pos diff vs reference {d:.3g} m"
            assert d <= tol, msg
        print(f"PASS {name:28s} {msg}")
        return v
    except Exception as e:  # noqa: BLE001
        print(f"FAIL {name:28s} {e}")
        return None


def main():
    raw = np.loadtxt(SRC, delimiter=",", comments="#", dtype=str)
    ts = raw[:, 0].astype(np.int64)
    vals = raw[:, 1:].astype(float)
    hdr = open(SRC).readline().strip()
    with tempfile.TemporaryDirectory() as td:
        def write(name, header, rows):
            p = os.path.join(td, name)
            with open(p, "w") as f:
                if header:
                    f.write(header + "\n")
                for r in rows:
                    f.write(",".join(r) + "\n")
            return p

        base = check("euroc_plain", SRC, ts, td=td)
        rows = [[a] + list(b) for a, b in zip(raw[:, 0], raw[:, 1:])]
        check("no_header", write("nh.csv", "", rows), ts, base, 1e-6, td)
        acc_first = [[r[0]] + r[4:7] + r[1:4] for r in rows]
        check("accel_first_order", write("af.csv", "timestamp,ax,ay,az,gx,gy,gz", acc_first), ts, base, 1e-6, td)
        in_g = [[r[0]] + r[1:4] + [f"{float(x) / G:.9f}" for x in r[4:7]] for r in rows]
        check("accel_in_g", write("g.csv", hdr, in_g), ts, base, 1e-3, td)
        sec = [[f"{int(r[0]) / 1e9:.9f}"] + r[1:] for r in rows]
        check("timestamps_seconds", write("s.csv", "timestamp,gx,gy,gz,ax,ay,az", sec), ts, base, 1e-3, td)
        semi = [r for r in rows]
        p = os.path.join(td, "ds")
        os.makedirs(os.path.join(p, "mav0", "imu0"))
        with open(os.path.join(p, "mav0", "imu0", "data.csv"), "w") as f:
            f.write(open(SRC).read())
        check("dataset_folder", p, ts, base, 1e-6, td)
        z = os.path.join(td, "ds.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.write(SRC, "team/imu0/data.csv")
        check("zip_input", z, ts, base, 1e-6, td)
        nanrows = [list(r) for r in rows]
        for i in range(3000, len(nanrows) - 3000, 1500):
            nanrows[i][1:] = ["nan"] * 6
        nanrows[5000][3] = ""
        check("nan_and_empty_fields", write("nan.csv", hdr, nanrows), ts, td=td)
        n_blind = int(np.sum(np.all(vals == 0, axis=1)))
        nanblind = [list(r) for r in rows]
        for r in nanblind[-n_blind:]:
            r[1:] = ["nan"] * 6
        check("blind_tail_as_nan", write("nb.csv", hdr, nanblind), ts, base, 0.05, td)
        cut = rows[2000:]  # starts mid-flight: no rest period at all
        check("starts_in_flight", write("mid.csv", hdr, cut), ts[2000:], td=td)
        check("tiny_50_rows", write("tiny.csv", hdr, rows[:50]), ts[:50], td=td)
        check("only_blind_tail", write("dead.csv", hdr, rows[:20] + nanblind[-200:]),
              np.concatenate([ts[:20], ts[-200:]]), td=td)


if __name__ == "__main__":
    main()
