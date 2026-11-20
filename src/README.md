# Running the estimator

Requirements: Python 3.8 or newer. Standard library only, nothing to install.

```bash
python3 main.py <imu0/data.csv | dataset folder | dataset.zip> [estimated_trajectory.txt]
```

Example:

```bash
python3 main.py ../evaluation/imu0/data.csv ../estimated_trajectory.txt --meta ../metadata.json
```

- **Input:** EuRoC IMU CSV `timestamp[ns], gyro xyz [rad/s], accel xyz [m/s^2]`, header
  optional. A folder containing `imu0/data.csv` or a zip of it also works.
- **Output:** TUM format, `timestamp tx ty tz qx qy qz qw`, one pose per input row,
  timestamps in seconds.
- `--meta FILE` writes run statistics as JSON. `-v` prints them to stderr.
- Single thread, offline. It uses about 2 ms of CPU per second of IMU data and under
  4 MB of Python heap at peak.

See the top-level `README.md` for the method and results.
