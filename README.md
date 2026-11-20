# Path Finder: 6-DoF trajectory from a degraded IMU

**Samsung PRISM XR Hackathon 2026 · Track 03 · Trajectory Estimation Under Sensor Degradation**

`src/main.py` turns one degraded IMU file (EuRoC `imu0/data.csv` format) into a 6-DoF
trajectory in TUM format, with exactly one pose per input row, including the 5-second
blind tail after the IMU fails.

- **No dependencies.** Pure Python standard library (3.8+). No numpy, so the
  interpreter-level heap stays small: **≤ 3.9 MB peak** measured with `tracemalloc`,
  including compiling the script (budget 8 MB).
- **Fast.** About **1.8 ms of compute per second of IMU data** on one CPU thread
  (budget 20 ms). It stays at ~16 ms even while being traced by `tracemalloc`.
- **Robust input handling.** Detects column order, units and timestamp scale.
  Survives duplicated, stuck, spiky, NaN and missing rows and 2-second dropouts.
- **Better than doing nothing.** Across all 11 EuRoC MAV sequences degraded with the
  organisers' script, the ATE is **~29% lower than a constant-position guess**
  Plain double integration, even with our cleaned attitude, ends at 58 m mean ATE.
  See [Results](#results).

## Quick start

```bash
git clone https://github.com/sgoel2be24-cyber/pathfinder-xr-track3
cd pathfinder-xr-track3
python3 src/main.py path/to/imu0/data.csv estimated_trajectory.txt
```

The input can be the CSV itself, a dataset folder that contains `imu0/data.csv` (or
`mav0/imu0/data.csv`), or a `.zip` of such a folder. The output argument can be a file
or a folder; it defaults to `./estimated_trajectory.txt`.

Optional flags:

| flag | meaning |
|---|---|
| `--meta metadata.json` | write run statistics (rows, rejected samples, blind length, runtime) |
| `-v` | print the same statistics to stderr |
| `--set key=value` | override a tuning parameter (see `PARAMS` in `src/main.py`) |

With Docker:

```bash
docker build -t pathfinder .
docker run --rm -v "$PWD/data:/data" pathfinder /data/imu0/data.csv /data/estimated_trajectory.txt
```

## Input and output

**Input:** `#timestamp [ns], w_RS_S_x/y/z [rad/s], a_RS_S_x/y/z [m/s²]`, comma
separated, header optional. The loader also accepts:

- accelerometer-first column order (`degrade_imu.py`'s documented layout)
- acceleration in g
- timestamps in s, ms or µs
- semicolon or whitespace delimiters
- empty or NaN fields

**Output:** `estimated_trajectory.txt`, space-separated
`timestamp tx ty tz qx qy qz qw`. It has one row per input row, in input order, so
duplicated input rows give duplicated poses. Timestamps are the input nanoseconds
written exactly as seconds with 9 decimals. Quaternions are unit, world frame (z up),
scalar-last.

## How it works

```mermaid
flowchart LR
  A["degraded imu0/data.csv"] --> B["Load + detect<br/>columns, units"]
  B --> C["Clean: duplicates, stuck,<br/>spikes, NaN, blind tail"]
  C --> D["20 ms blocks<br/>(dropouts = empty)"]
  D --> E["Rest detection<br/>gyro bias + gravity"]
  E --> F["Attitude<br/>fwd/back Mahony filter"]
  F --> G["10 Hz steps: world accel,<br/>body force, vibration"]
  G --> H["Rotor-drag velocity<br/>(motors on only)"]
  G --> I["Kalman + RTS smoother<br/>[p, v, bias, centre] per axis"]
  H --> I
  I --> J["Interpolate to every<br/>input timestamp"]
  J --> K["estimated_trajectory.txt"]
```

1. **Load:** parse rows into compact `array` buffers (int64 ns timestamps, float32
   samples). Pick the accelerometer as the triple whose magnitude is closest to g,
   whatever the header says.
2. **Clean:** flag rows that are duplicated timestamps, stuck (an exact repeat of the
   previous sample), invalid (NaN or all-zero) or spikes (robust z-score of the
   second difference across all six channels, with a moving MAD scale). The trailing
   run of invalid rows is the blind segment.
3. **Blocks:** average valid samples into 20 ms blocks on a uniform grid. Missing rows
   leave empty blocks. Gyro rates are linearly interpolated across gaps.
4. **Attitude:**
   - Detect every rest period (low gyro and accel variation, |f| ≈ g). The gyro bias is
     interpolated between rest periods. On EuRoC Machine Hall the drone is carried by
     hand for the first 20 s, so the first rest is not at the start.
   - Initialise roll and pitch from gravity at the first rest, then run a Mahony-style
     filter forward to the end and backward to the start.
   - The filter pulls roll and pitch towards the low-passed accelerometer and learns
     the residual bias.
5. **Velocity from rotor drag:**
   - On a multirotor, the specific force perpendicular to the thrust axis is
     ≈ −k · body velocity. Across all 11 EuRoC flights, k = 0.19 ± 0.02 s⁻¹, with
     correlation up to 0.98.
   - The thrust axis comes from the data, a 3-minute moving mean removes the offset,
     and the result is rotated into the world frame.
   - It is only used while the motors run (> 0.5 m/s² vibration in 20 ms), so it
     switches itself off for handheld data.
6. **Position smoother:** a Kalman filter with a Rauch–Tung–Striebel smoother at
   10 Hz, one per world axis. Its state is position, velocity, accelerometer bias and
   the centre of the flight area.
   - **Measurements:** drag velocity, zero-velocity updates at rest, and weak
     continuous-time priors: velocity stays bounded, and the vehicle stays in a
     bounded area around an unknown centre.
   - **Dropouts and blind tail:** inside these, the accelerometer input is replaced
     by inflated process noise. The blind 5 s then become a damped dead-reckoning
     prediction, consistent with everything before it (the smoother runs offline,
     so the future informs the past).
7. **Output:** quaternions are nlerped between blocks and positions use cubic Hermite
   interpolation between smoother steps. One pose is written for every input row.

The smoother's 4×4 algebra is hand-unrolled on scalars, and its backward pass only
needs the smoothed means. This keeps the whole estimator fast in pure Python.

## Results

Each EuRoC MAV sequence was degraded with the organisers' `degrade_imu.py` (seed 42,
default settings), then scored against EuRoC ground truth with SE(3) Umeyama
alignment, as `evo` does. Two scenarios are tested, because the script's documented
column order (accel first) differs from EuRoC's (gyro first):

- **A:** columns reordered so the script degrades each sensor as intended.
- **B:** the script is run directly on EuRoC files. The gyro then receives the
  accelerometer's large noise, bias drift and spikes.

<!-- RESULTS:BEGIN -->
| sequence | constant [m] | ATE A [m] | ATE B [m] | blind A [m] | blind B [m] | drop A [m] | RPE 1 s A [m] |
|---|---:|---:|---:|---:|---:|---:|---:|
| MH_01_easy | 4.32 | **3.53** | 3.73 | 2.80 | 4.07 | 2.69 | 0.35 |
| MH_02_easy | 4.67 | **4.06** | 4.05 | 3.12 | 2.54 | 3.10 | 0.39 |
| MH_03_medium | 3.59 | **2.64** | 2.68 | 3.44 | 0.80 | 1.86 | 0.63 |
| MH_04_difficult | 6.81 | **3.59** | 3.78 | 1.35 | 1.67 | 3.66 | 0.55 |
| MH_05_difficult | 6.87 | **3.73** | 3.96 | 0.71 | 0.51 | 3.55 | 0.51 |
| V1_01_easy | 1.85 | **1.43** | 1.32 | 1.53 | 1.01 | 1.34 | 0.27 |
| V1_02_medium | 1.78 | **1.61** | 1.62 | 1.51 | 1.40 | 1.60 | 0.44 |
| V1_03_difficult | 1.58 | **1.25** | 1.33 | 1.38 | 1.57 | 1.18 | 0.37 |
| V2_01_easy | 2.29 | **1.92** | 1.91 | 2.99 | 3.39 | 2.20 | 0.42 |
| V2_02_medium | 2.11 | **1.38** | 1.46 | 1.27 | 1.44 | 1.34 | 0.42 |
| V2_03_difficult | 2.06 | **1.98** | 1.92 | 3.52 | 3.14 | 2.31 | 0.58 |
| **mean** | 3.45 | **2.47** | 2.52 | 2.15 | 1.96 | 2.26 | 0.45 |

ATE reduction vs constant position: **29% (A)**, **27% (B)**.

Efficiency over all runs: peak heap 3.92 MB (max), compute 15.8 ms per IMU second under tracemalloc.
<!-- RESULTS:END -->

*constant* = ATE of the best constant-position guess (the trajectory's spread around
its mean). *blind* = position RMSE over the final 5 s with no IMU data. *drop* =
position RMSE within 1 s after each dropout gap. Runtime is single-thread on an Apple
M5; peak heap is `tracemalloc` peak including script compilation.

Reproduce:

```bash
pip install -r requirements-dev.txt          # numpy + pandas, only for the tools
python3 tools/fetch_euroc.py data/euroc       # ~90 MB of reads; only the IMU + GT csvs
python3 tools/make_degraded.py                # scenario A and B copies
python3 tools/bench.py --mem                  # table above (+ peak heap)
python3 tools/test_inputs.py                  # input-format robustness checks
```

### What each part contributes

Mean ATE over the 11 scenario-A flights:

| variant | mean ATE [m] |
|---|---:|
| plain double integration (cleaned attitude, rest ZUPTs, no priors, no drag) | 58.24 |
| constant position (best possible guess) | 3.45 |
| + bounded-motion priors in the smoother | 3.39 |
| **+ rotor-drag velocity (full method)** | **2.47** |

Generalisation: parameters were tuned (random search, `tools/search.py`) on 6 sequences
(MH_01–05, V1_02). On the 5 sequences not used for tuning (V1_01, V1_03, V2_01–03),
the method keeps a 23% ATE reduction (1.59 m vs 1.98 m constant). Re-tuning on all 11
improves the objective by only 0.5%.

## Limitations

- **Heading is unobservable without a magnetometer or camera.** In scenario B the
  degradation script puts an accelerometer-sized bias drift on the gyro, and heading
  error grows to tens of degrees by the end of a flight. Roll and pitch stay within a
  few degrees.
- **The drag model needs a rigid multirotor.** For other platforms it switches off,
  and the estimator falls back to accelerometer integration with bounded-motion
  priors.
- **The priors assume a bounded flight area.** Tuning used rooms and halls of 5–20 m.
  A long, straight flight would need a weaker area prior (`--set sig_p_xy=...`).

## Repository layout

```
src/main.py            the submission: degraded IMU csv -> estimated_trajectory.txt
src/README.md          how to run it
tools/degrade_imu.py   organisers' degradation script (unchanged)
tools/fetch_euroc.py   pulls only imu0 + ground truth csvs out of ETH's EuRoC zips
tools/make_degraded.py builds scenario A/B degraded copies
tools/evaluate.py      ATE / RPE / blind / dropout metrics (Umeyama, evo-style)
tools/bench.py         runs main.py on every sequence, prints the results table
tools/search.py        random search used to tune PARAMS
tools/test_inputs.py   robustness tests for input variants
results/               benchmark outputs and a sample estimated_trajectory.txt
```
