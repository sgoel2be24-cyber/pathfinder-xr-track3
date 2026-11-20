#!/usr/bin/env python3
"""
make_submission.py - build the Track 03 bundle exactly as the slides ask:

team_name.zip
├── estimated_trajectory.txt
├── metadata.json          runtime / peak heap / machine
└── src/
    ├── main.py
    └── README.md

Usage: python tools/make_submission.py --team CollegeName_TeamName --input <imu0/data.csv | folder | zip>
"""
import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(ROOT, "src", "main.py")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--team", required=True, help="CollegeName_TeamName")
    ap.add_argument("--input", required=True, help="evaluation IMU csv / folder / zip")
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "submission"))
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        traj = os.path.join(td, "estimated_trajectory.txt")
        meta_run = os.path.join(td, "run.json")
        # 1) plain run: trajectory + runtime
        subprocess.run([sys.executable, MAIN, a.input, traj, "--meta", meta_run], check=True)
        run = json.load(open(meta_run))
        # 2) traced run (fresh process): peak Python heap incl. script compilation
        code = ("import tracemalloc,sys,runpy;tracemalloc.start();"
                f"sys.argv=['main.py',{a.input!r},{os.path.join(td, 'x.txt')!r}];"
                f"runpy.run_path({MAIN!r},run_name='__main__');"
                "print(tracemalloc.get_traced_memory()[1])")
        peak = int(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                  check=True).stdout.split()[-1])
        meta = {
            "team": a.team,
            "track": "03 - Path Finder: Trajectory Estimation Under Sensor Degradation",
            "entrypoint": "python3 src/main.py <imu0/data.csv> estimated_trajectory.txt",
            "dependencies": "Python >= 3.8 standard library only",
            "input": os.path.basename(a.input.rstrip("/")),
            "rows_in": run["rows"],
            "poses_out": run["rows"],
            "imu_seconds": round(run["imu_seconds"], 3),
            "runtime_s": round(run["runtime_s"], 4),
            "compute_ms_per_imu_second": round(run["ms_per_imu_second"], 3),
            "peak_heap_mb_tracemalloc": round(peak / 2**20, 3),
            "threads": 1,
            "samples": {k: run[k] for k in ("valid", "dup", "stuck", "spike", "invalid")},
            "blind_tail_s": round(run["blind_s"], 3),
            "machine": {
                "platform": platform.platform(),
                "processor": platform.processor() or platform.machine(),
                "python": platform.python_version(),
            },
        }
        meta_path = os.path.join(td, "metadata.json")
        json.dump(meta, open(meta_path, "w"), indent=2)
        zpath = os.path.join(a.out_dir, a.team + ".zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(traj, f"{a.team}/estimated_trajectory.txt")
            z.write(meta_path, f"{a.team}/metadata.json")
            z.write(MAIN, f"{a.team}/src/main.py")
            z.write(os.path.join(ROOT, "src", "README.md"), f"{a.team}/src/README.md")
    print(zpath)
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
