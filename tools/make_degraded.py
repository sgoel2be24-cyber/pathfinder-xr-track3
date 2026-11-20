#!/usr/bin/env python3
"""
make_degraded.py - build degraded test copies of every downloaded EuRoC sequence
with the organiser's degrade_imu.py, in two scenarios:

  A  "reordered": columns are reordered to the script's documented layout
     (t, accel, gyro) before degrading and restored to EuRoC order afterwards.
  B  "as-is":     degrade_imu.py is run straight on EuRoC's imu0/data.csv
     (t, gyro, accel), which is what "simply apply the script" does. The
     script then treats the gyro as the accelerometer, so the gyro gets the
     heavy accel-sized noise, bias drift and spikes.

Output: data/degraded/<A|B>/<SEQ>/imu0/data.csv (+ meta.json)
"""
import glob
import os
import subprocess
import sys
import tempfile

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEGRADE = os.path.join(ROOT, "tools", "degrade_imu.py")
EUROC_HEADER = ["#timestamp [ns]", "w_RS_S_x [rad s^-1]", "w_RS_S_y [rad s^-1]", "w_RS_S_z [rad s^-1]",
                "a_RS_S_x [m s^-2]", "a_RS_S_y [m s^-2]", "a_RS_S_z [m s^-2]"]


def run(args):
    subprocess.run([sys.executable, DEGRADE] + args, check=True, stdout=subprocess.DEVNULL)


def main():
    seqs = sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(ROOT, "data/euroc/*/imu0.csv")))
    for seq in seqs:
        src = os.path.join(ROOT, "data/euroc", seq, "imu0.csv")
        for sc in ("A", "B"):
            out_dir = os.path.join(ROOT, "data/degraded", sc, seq, "imu0")
            out = os.path.join(out_dir, "data.csv")
            if os.path.exists(out):
                continue
            os.makedirs(out_dir, exist_ok=True)
            meta = os.path.join(ROOT, "data/degraded", sc, seq, "meta.json")
            if sc == "B":
                run([src, out, "--meta", meta])
            else:
                df = pd.read_csv(src)
                df.columns = ["t", "gx", "gy", "gz", "ax", "ay", "az"]
                with tempfile.TemporaryDirectory() as td:
                    a_in, a_out = os.path.join(td, "in.csv"), os.path.join(td, "out.csv")
                    df[["t", "ax", "ay", "az", "gx", "gy", "gz"]].to_csv(a_in, index=False)
                    run([a_in, a_out, "--meta", meta])
                    dg = pd.read_csv(a_out)
                dg = dg[["t", "gx", "gy", "gz", "ax", "ay", "az"]]
                dg.columns = EUROC_HEADER
                dg.to_csv(out, index=False)
            print(sc, seq, "done", flush=True)


if __name__ == "__main__":
    main()
