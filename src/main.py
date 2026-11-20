#!/usr/bin/env python3
"""
Path Finder - 6-DoF trajectory estimation from a degraded IMU stream.
Samsung PRISM XR Hackathon 2026, Track 03.

Input : EuRoC-style IMU CSV (timestamp [ns], 3 gyro [rad/s], 3 accel [m/s^2]).
        A file, a dataset folder containing imu0/data.csv, or a .zip of one.
Output: estimated_trajectory.txt in TUM format, one pose per input row:
        timestamp[s] tx ty tz qx qy qz qw

Standard library only (no numpy): the whole estimator lives in compact
`array` buffers so the heap stays far below the 8 MB budget.

Pipeline
  1. load      parse rows, auto-detect column order / units, keep int64 ns
  2. clean     flag duplicate, stuck, spiky and invalid rows; find the
               blind (failed-IMU) tail
  3. blocks    average valid samples into 20 ms blocks; dropouts become
               empty blocks
  4. attitude  gravity-aligned start, gyro bias from the initial rest,
               Mahony-style filter that slowly pulls roll/pitch towards the
               accelerometer's long-term gravity direction
  5. position  Kalman filter + RTS smoother at 10 Hz per world axis with
               state [p, v, accel-bias, area-centre]; weak priors that the
               vehicle stays near a centre and does not drift away, zero-
               velocity updates at rest, inflated process noise across
               dropouts and the blind tail (damped dead reckoning)
  6. output    interpolate poses back to every input timestamp
"""
import math
import os
import sys
from array import array

G0 = 9.80665

PARAMS = {
    "block": 4,              # IMU samples per attitude block (20 ms @ 200 Hz)
    "kf_step": 5,            # attitude blocks per smoother step (100 ms)
    "init_s": 1.0,           # seconds used for gravity / gyro-bias initialisation
    "spike_thr": 7.0,        # robust z-score for spike rejection
    "att_kp": 0.38,          # tilt correction gain [1/s]
    "att_ki": 0.01289,         # gyro-bias integral gain [1/s^2]
    "att_gate": 1.5,         # |‖f‖-g| gate for using accel as gravity [m/s^2]
    "att_tau": 0.4978,          # low-pass time constant of accel used for tilt [s]
    "q_acc": 0.996,            # accel white noise density used by the smoother [m/s^2/sqrt(Hz)]
    "q_acc_gap": 1.328,        # accel uncertainty inside dropouts / blind tail [m/s^2]
    "q_bias": 0.004305,         # accel bias random walk [m/s^2/sqrt(s)]
    "bias0": 0.07829,            # initial accel bias sigma [m/s^2]
    "sig_v": 1.077,            # weak zero-velocity prior density [m/s*sqrt(s)]
    "sig_p_xy": 10.48,        # weak 'stay near centre' prior density, horizontal [m*sqrt(s)]
    "sig_p_z": 1.727,          # same, vertical [m*sqrt(s)]
    "zupt_sig": 0.02,        # zero-velocity update sigma at rest [m/s]
    "drag_k": 0.1594,          # rotor drag coefficient: f_perp = -k v_body [1/s]
    "sig_drag": 0.9362,         # drag velocity noise density [m/s*sqrt(s)]
    "drag_win": 192.2,        # window for the drag offset (moving mean) [s]
    "drag_min_s": 10.0,      # minimum flight time before drag is used [s]
    "vib_thr": 0.5,          # motors-on vibration threshold (accel std in 20 ms) [m/s^2]
    "rest_win": 0.5,         # rest detector window [s]
    "rest_gyro": 0.02,       # rest detector: gyro std (all axes) [rad/s]
    "rest_acc": 0.15,        # rest detector: accel std (all axes) [m/s^2]
}


# --------------------------------------------------------------------------
# 1. loading
# --------------------------------------------------------------------------
def open_input(path):
    if os.path.isdir(path):
        for cand in ("imu0/data.csv", "mav0/imu0/data.csv", "data.csv"):
            p = os.path.join(path, cand)
            if os.path.isfile(p):
                return open(p, "r", encoding="utf-8-sig"), p
        for root, _dirs, files in os.walk(path):
            for f in sorted(files):
                if f.endswith(".csv"):
                    p = os.path.join(root, f)
                    return open(p, "r", encoding="utf-8-sig"), p
        raise SystemExit(f"no IMU csv found under {path}")
    if path.lower().endswith(".zip"):
        import io
        import zipfile
        z = zipfile.ZipFile(path)
        names = [n for n in z.namelist() if n.endswith("imu0/data.csv")]
        names = names or [n for n in z.namelist() if n.lower().endswith(".csv")]
        if not names:
            raise SystemExit(f"no csv inside {path}")
        return io.TextIOWrapper(z.open(names[0]), encoding="utf-8-sig"), path + ":" + names[0]
    return open(path, "r", encoding="utf-8-sig"), path


def load(path):
    """Return (ts int64 ns, vals float32 interleaved [g0..g2, a0..a2] per row, header)."""
    f, _src = open_input(path)
    ts = array("q")
    raw = array("f")
    header = ""
    is_float_ts = False
    nan = float("nan")
    with f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            if s[0] == "#" or s[0].isalpha():
                header += s.lower()
                continue
            parts = s.replace(";", ",").split(",")
            if len(parts) < 7:
                parts = s.split()
                if len(parts) < 7:
                    continue
            t = parts[0].strip()
            try:
                ts.append(int(t))
            except ValueError:
                try:
                    ts.append(int(round(float(t) * 1e9)))
                    is_float_ts = True
                except ValueError:
                    continue
            try:
                raw.extend([float(x) for x in parts[1:7]])
            except ValueError:
                vals = []
                for x in parts[1:7]:
                    try:
                        vals.append(float(x))
                    except ValueError:
                        vals.append(nan)
                raw.extend(vals)
    return ts, raw, header, is_float_ts


def normalise_units(ts, raw, header, is_float_ts):
    """Detect timestamp unit, which triple is the accelerometer, and units."""
    n = len(ts)
    if n < 3:
        raise SystemExit("not enough IMU rows")
    # timestamp unit -> nanoseconds
    if not is_float_ts:
        diffs = sorted(ts[i + 1] - ts[i] for i in range(min(n - 1, 2000)) if ts[i + 1] > ts[i])
        md = diffs[len(diffs) // 2] if diffs else 1
        scale = 1
        if md < 1e3:        # milliseconds
            scale = 1_000_000
        elif md < 1e6:      # microseconds
            scale = 1_000
        if scale != 1:
            for i in range(n):
                ts[i] *= scale
    # which triple is the accelerometer (|f| ~ g) ?
    s1 = s2 = 0.0
    m = 0
    for i in range(min(n, 4000)):
        b = 6 * i
        a = raw[b:b + 6]
        if any(x != x for x in a) or not any(a):
            continue
        s1 += math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])
        s2 += math.sqrt(a[3] * a[3] + a[4] * a[4] + a[5] * a[5])
        m += 1
    m = max(m, 1)
    n1, n2 = s1 / m, s2 / m
    acc_first = abs(math.log(max(n1, 1e-6) / G0)) < abs(math.log(max(n2, 1e-6) / G0))
    acc_norm = n1 if acc_first else n2
    if abs(math.log(max(acc_norm, 1e-6) / G0)) > abs(math.log(max(acc_norm, 1e-6))):
        acc_scale = G0          # accelerometer in g
    else:
        acc_scale = 1.0
    gyro_scale = math.pi / 180.0 if "deg" in header else 1.0
    if acc_first or acc_scale != 1.0 or gyro_scale != 1.0:
        for i in range(n):
            b = 6 * i
            if acc_first:
                a0, a1, a2, g0, g1, g2 = raw[b:b + 6]
            else:
                g0, g1, g2, a0, a1, a2 = raw[b:b + 6]
            raw[b:b + 6] = array("f", (g0 * gyro_scale, g1 * gyro_scale, g2 * gyro_scale,
                                       a0 * acc_scale, a1 * acc_scale, a2 * acc_scale))
    return acc_first


# --------------------------------------------------------------------------
# 2. cleaning
# --------------------------------------------------------------------------
VALID, DUP, STUCK, SPIKE, INVALID = 0, 1, 2, 3, 4


def clean(ts, raw, p):
    n = len(ts)
    flag = bytearray(n)
    last_t = None
    prev = None
    for i in range(n):
        b = 6 * i
        row = raw[b:b + 6]
        if any(x != x or x in (float("inf"), float("-inf")) for x in row) or not any(row):
            flag[i] = INVALID
            continue
        if last_t is not None and ts[i] <= last_t:
            flag[i] = DUP
            continue
        last_t = ts[i]
        if prev is not None and row == prev:
            flag[i] = STUCK
            continue
        prev = row
    idx = array("l", (i for i in range(n) if flag[i] == VALID))
    _flag_spikes(raw, idx, flag, p["spike_thr"])
    idx = array("l", (i for i in idx if flag[i] == VALID))
    return flag, idx


def _flag_spikes(raw, idx, flag, thr):
    m = len(idx)
    if m < 8:
        return
    W = 400
    score = array("f", bytes(4 * m))
    for w0 in range(1, m - 1, W):
        w1 = min(m - 1, w0 + W)
        inv = []
        for c in range(6):
            r = sorted(abs(raw[6 * idx[j] + c] - 0.5 * (raw[6 * idx[j - 1] + c] + raw[6 * idx[j + 1] + c]))
                       for j in range(w0, w1))
            s = r[len(r) // 2] / 0.6745
            inv.append(1.0 / max(s, 1e-6))
        i0, i1, i2, i3, i4, i5 = inv
        for j in range(w0, w1):
            a, b, c = 6 * idx[j - 1], 6 * idx[j], 6 * idx[j + 1]
            score[j] = max(abs(raw[b] - 0.5 * (raw[a] + raw[c])) * i0,
                           abs(raw[b + 1] - 0.5 * (raw[a + 1] + raw[c + 1])) * i1,
                           abs(raw[b + 2] - 0.5 * (raw[a + 2] + raw[c + 2])) * i2,
                           abs(raw[b + 3] - 0.5 * (raw[a + 3] + raw[c + 3])) * i3,
                           abs(raw[b + 4] - 0.5 * (raw[a + 4] + raw[c + 4])) * i4,
                           abs(raw[b + 5] - 0.5 * (raw[a + 5] + raw[c + 5])) * i5)
    for j in range(1, m - 1):
        s = score[j]
        if s > thr and s >= score[j - 1] and s >= score[j + 1]:
            flag[idx[j]] = SPIKE


# --------------------------------------------------------------------------
# 3. block averaging on a uniform grid
# --------------------------------------------------------------------------
def make_blocks(ts, raw, idx, t0, t_end, Tb):
    nb = int((t_end - t0) // Tb) + 1
    acc = array("d", bytes(8 * 6 * nb))
    cnt = array("H", bytes(2 * nb))
    vib = array("f", bytes(4 * nb))
    for i in idx:
        k = (ts[i] - t0) // Tb
        if 0 <= k < nb:
            b = 6 * i
            o = 6 * k
            for c in range(6):
                acc[o + c] += raw[b + c]
            vib[k] += raw[b + 3] ** 2 + raw[b + 4] ** 2 + raw[b + 5] ** 2
            cnt[k] += 1
    for k in range(nb):
        if cnt[k]:
            o = 6 * k
            inv = 1.0 / cnt[k]
            for c in range(6):
                acc[o + c] *= inv
            vib[k] = max(0.0, vib[k] * inv - acc[o + 3] ** 2 - acc[o + 4] ** 2 - acc[o + 5] ** 2)
    return acc, cnt, vib, nb


def fill_gyro_gaps(blk, cnt, nb, last_valid_block):
    """Linear interpolation of the gyro rate across empty blocks (dropouts)."""
    k = 0
    prev = -1
    while k <= last_valid_block:
        if cnt[k]:
            if prev >= 0 and k - prev > 1:
                for j in range(prev + 1, k):
                    w = (j - prev) / (k - prev)
                    for c in range(3):
                        blk[6 * j + c] = (1 - w) * blk[6 * prev + c] + w * blk[6 * k + c]
            elif prev < 0 and k > 0:
                for j in range(k):
                    for c in range(3):
                        blk[6 * j + c] = blk[6 * k + c]
            prev = k
        k += 1


# --------------------------------------------------------------------------
# 4. attitude
# --------------------------------------------------------------------------
def quat_from_two(u, v):
    """Unit quaternion (w,x,y,z) rotating unit vector u onto unit vector v."""
    ux, uy, uz = u
    vx, vy, vz = v
    d = ux * vx + uy * vy + uz * vz
    cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    w = 1.0 + d
    if w < 1e-8:
        return (0.0, 1.0, 0.0, 0.0)
    nrm = math.sqrt(w * w + cx * cx + cy * cy + cz * cz)
    return (w / nrm, cx / nrm, cy / nrm, cz / nrm)


def detect_rest(blk, cnt, nb, last_valid_block, Tb_s, p):
    """Find windows where the IMU is at rest (low gyro and accel variation,
    |f| close to g). Returns (rest flag per block, list of rest runs as
    (first_block, last_block, mean gyro, mean specific force))."""
    W = max(5, int(round(p["rest_win"] / Tb_s)))
    rest = bytearray(nb)
    runs = []
    cur = None
    gw2 = p["rest_gyro"] ** 2
    ga2 = p["rest_acc"] ** 2
    for w0 in range(0, last_valid_block + 1 - W + 1, W):
        sw = [0.0] * 3
        sw2 = [0.0] * 3
        sf = [0.0] * 3
        sf2 = [0.0] * 3
        m = 0
        for k in range(w0, w0 + W):
            if not cnt[k]:
                continue
            o = 6 * k
            for c in range(3):
                x = blk[o + c]
                sw[c] += x
                sw2[c] += x * x
                y = blk[o + 3 + c]
                sf[c] += y
                sf2[c] += y * y
            m += 1
        ok = False
        if m >= 0.8 * W:
            vw = sum(max(0.0, sw2[c] / m - (sw[c] / m) ** 2) for c in range(3))
            vf = sum(max(0.0, sf2[c] / m - (sf[c] / m) ** 2) for c in range(3))
            fn = math.sqrt(sum((sf[c] / m) ** 2 for c in range(3)))
            ok = vw < gw2 and vf < ga2 and abs(fn - G0) < 0.6
        if ok:
            for k in range(w0, w0 + W):
                rest[k] = 1
            if cur is not None and cur[1] == w0 - 1:
                cur[1] = w0 + W - 1
                cur[2] += m
                for c in range(3):
                    cur[3][c] += sw[c]
                    cur[4][c] += sf[c]
            else:
                cur = [w0, w0 + W - 1, m, sw[:], sf[:]]
                runs.append(cur)
    out = []
    for a, b, m, sw, sf in runs:
        out.append((a, b, [x / m for x in sw], [x / m for x in sf]))
    return rest, out


def gyro_bias_at(runs, k):
    """Gyro bias at block k: linear interpolation between rest runs."""
    if not runs:
        return (0.0, 0.0, 0.0)
    cs = [0.5 * (r[0] + r[1]) for r in runs]
    if k <= cs[0]:
        return tuple(runs[0][2])
    if k >= cs[-1]:
        return tuple(runs[-1][2])
    j = 1
    while cs[j] < k:
        j += 1
    w = (k - cs[j - 1]) / (cs[j] - cs[j - 1])
    a, b = runs[j - 1][2], runs[j][2]
    return tuple((1 - w) * a[c] + w * b[c] for c in range(3))


def attitude(blk, cnt, nb, last_valid_block, Tb_s, rest, runs, p):
    """Quaternions (w,x,y,z) at every block boundary (nb+1 of them) and g.

    The filter starts at the first rest run (gravity-aligned, yaw = 0), runs
    forward to the end and backward to the start. Gyro bias comes from the
    rest runs; a Mahony-style correction slowly pulls roll/pitch towards the
    low-passed accelerometer direction and learns the remaining bias."""
    if runs:
        k_start = runs[0][0]
        f0 = runs[0][3]
        g_mag = sum(math.sqrt(sum(x * x for x in r[3])) * (r[1] - r[0] + 1) for r in runs) / \
            sum(r[1] - r[0] + 1 for r in runs)
    else:
        k_start = 0
        n0 = max(1, int(round(p["init_s"] / Tb_s)))
        sf = [0.0, 0.0, 0.0]
        m = 0
        for k in range(min(n0, last_valid_block + 1)):
            if cnt[k]:
                for c in range(3):
                    sf[c] += blk[6 * k + 3 + c]
                m += 1
        f0 = [x / max(m, 1) for x in sf]
        g_mag = G0
    if not abs(g_mag - G0) < 1.0:
        g_mag = G0
    nf0 = math.sqrt(sum(x * x for x in f0)) or 1.0
    q_init = quat_from_two([x / nf0 for x in f0], (0.0, 0.0, 1.0))
    quats = array("d", bytes(8 * 4 * (nb + 1)))
    bias = array("d", bytes(8 * 3 * nb))
    for k in range(nb):
        b = gyro_bias_at(runs, k)
        bias[3 * k], bias[3 * k + 1], bias[3 * k + 2] = b
    quats[4 * k_start:4 * k_start + 4] = array("d", q_init)
    _mahony(blk, cnt, nb, last_valid_block, Tb_s, bias, quats, k_start, +1, f0, p)
    if k_start > 0:
        _mahony(blk, cnt, nb, last_valid_block, Tb_s, bias, quats, k_start, -1, f0, p)
    return quats, bias, g_mag


def _mahony(blk, cnt, nb, last_valid_block, Tb_s, bias, quats, k_start, direction, f0, p):
    kp, ki, gate = p["att_kp"], p["att_ki"] if direction > 0 else 0.0, p["att_gate"]
    alpha = min(1.0, Tb_s / max(p["att_tau"], 1e-6))
    q0, q1, q2, q3 = quats[4 * k_start:4 * k_start + 4]
    lfx, lfy, lfz = f0
    ix = iy = iz = 0.0
    g_ref = G0
    rng = range(k_start, nb) if direction > 0 else range(k_start - 1, -1, -1)
    for k in rng:
        o = 6 * k
        if k <= last_valid_block:
            sgn = 1.0 if direction > 0 else -1.0
            wx = sgn * (blk[o] - bias[3 * k] + ix)
            wy = sgn * (blk[o + 1] - bias[3 * k + 1] + iy)
            wz = sgn * (blk[o + 2] - bias[3 * k + 2] + iz)
            if cnt[k]:
                lfx += alpha * (blk[o + 3] - lfx)
                lfy += alpha * (blk[o + 4] - lfy)
                lfz += alpha * (blk[o + 5] - lfz)
                nf = math.sqrt(lfx * lfx + lfy * lfy + lfz * lfz)
                if abs(nf - g_ref) < gate and nf > 1e-6:
                    vx = 2.0 * (q1 * q3 - q0 * q2)
                    vy = 2.0 * (q0 * q1 + q2 * q3)
                    vz = q0 * q0 - q1 * q1 - q2 * q2 + q3 * q3
                    ax, ay, az = lfx / nf, lfy / nf, lfz / nf
                    ex = ay * vz - az * vy
                    ey = az * vx - ax * vz
                    ez = ax * vy - ay * vx
                    ix += ki * ex * Tb_s
                    iy += ki * ey * Tb_s
                    iz += ki * ez * Tb_s
                    wx += kp * ex
                    wy += kp * ey
                    wz += kp * ez
        else:
            wx = wy = wz = 0.0      # IMU failed: hold the last attitude
        th = math.sqrt(wx * wx + wy * wy + wz * wz) * Tb_s
        if th > 1e-12:
            s = math.sin(0.5 * th) / (th / Tb_s)
            dw, dx, dy, dz = math.cos(0.5 * th), wx * s, wy * s, wz * s
            q0, q1, q2, q3 = (q0 * dw - q1 * dx - q2 * dy - q3 * dz,
                              q0 * dx + q1 * dw + q2 * dz - q3 * dy,
                              q0 * dy - q1 * dz + q2 * dw + q3 * dx,
                              q0 * dz + q1 * dy - q2 * dx + q3 * dw)
            nq = 1.0 / math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
            q0, q1, q2, q3 = q0 * nq, q1 * nq, q2 * nq, q3 * nq
        b4 = 4 * (k + 1) if direction > 0 else 4 * k
        quats[b4] = q0
        quats[b4 + 1] = q1
        quats[b4 + 2] = q2
        quats[b4 + 3] = q3


# --------------------------------------------------------------------------
# 5. translation: Kalman filter + RTS smoother per world axis
# --------------------------------------------------------------------------
def world_accel_steps(blk, cnt, vib, nb, quats, g_mag, rest, last_valid_block, S, p):
    """Per smoother step of S blocks: mean world-frame linear acceleration,
    mean body-frame specific force, mid-step attitude and vibration level.
    info per step: 0 normal, 1 at rest, 2 no data."""
    ns = (nb + S - 1) // S
    aw = array("d", bytes(8 * 3 * ns))
    fb = array("d", bytes(8 * 3 * ns))
    qm = array("d", bytes(8 * 4 * ns))
    vs = array("f", bytes(4 * ns))
    info = bytearray(ns)
    for s in range(ns):
        k0 = s * S
        k1 = min(nb, k0 + S)
        km = 4 * min(nb, k0 + S // 2)
        qm[4 * s:4 * s + 4] = quats[km:km + 4]
        sx = sy = sz = 0.0
        bx = by = bz = 0.0
        sv = 0.0
        nrest = 0
        m = 0
        for k in range(k0, k1):
            if k > last_valid_block or not cnt[k]:
                continue
            o = 6 * k
            fx, fy, fz = blk[o + 3], blk[o + 4], blk[o + 5]
            b4 = 4 * k
            q0 = quats[b4] + quats[b4 + 4]
            q1 = quats[b4 + 1] + quats[b4 + 5]
            q2 = quats[b4 + 2] + quats[b4 + 6]
            q3 = quats[b4 + 3] + quats[b4 + 7]
            nq = 1.0 / math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
            q0 *= nq; q1 *= nq; q2 *= nq; q3 *= nq
            # R(q) * f
            sx += (1 - 2 * (q2 * q2 + q3 * q3)) * fx + 2 * (q1 * q2 - q0 * q3) * fy + 2 * (q1 * q3 + q0 * q2) * fz
            sy += 2 * (q1 * q2 + q0 * q3) * fx + (1 - 2 * (q1 * q1 + q3 * q3)) * fy + 2 * (q2 * q3 - q0 * q1) * fz
            sz += 2 * (q1 * q3 - q0 * q2) * fx + 2 * (q2 * q3 + q0 * q1) * fy + (1 - 2 * (q1 * q1 + q2 * q2)) * fz
            bx += fx
            by += fy
            bz += fz
            sv += vib[k]
            nrest += rest[k]
            m += 1
        if m * 2 < (k1 - k0):
            info[s] = 2
            continue
        aw[3 * s] = sx / m
        aw[3 * s + 1] = sy / m
        aw[3 * s + 2] = sz / m - g_mag
        fb[3 * s] = bx / m
        fb[3 * s + 1] = by / m
        fb[3 * s + 2] = bz / m
        vs[s] = sv / m
        if nrest == m:
            info[s] = 1
    return aw, fb, qm, vs, info, ns


def drag_velocity(fb, qm, vs, info, ns, T, p):
    """Rotor-drag velocity measurements.

    On a multirotor the thrust acts along a fixed body axis, so the specific
    force perpendicular to it is dominated by rotor drag, which is close to
    -k * (body velocity). This gives a drift-free (noisy) horizontal velocity.
    Used only while the motors run (high-frequency vibration), so it switches
    itself off for hand-held or ground-vehicle data."""
    vd = array("d", bytes(8 * 3 * ns))
    ok = bytearray(ns)
    k_drag = p["drag_k"]
    thr = p["vib_thr"] ** 2
    fly = [s for s in range(ns) if info[s] == 0 and vs[s] > thr]
    if k_drag <= 0 or len(fly) * T < p["drag_min_s"]:
        return vd, ok
    tx = sum(fb[3 * s] for s in fly)
    ty = sum(fb[3 * s + 1] for s in fly)
    tz = sum(fb[3 * s + 2] for s in fly)
    n = math.sqrt(tx * tx + ty * ty + tz * tz)
    tx, ty, tz = tx / n, ty / n, tz / n
    ax = min(range(3), key=lambda i: abs((tx, ty, tz)[i]))
    ux, uy, uz = (1.0 if ax == 0 else 0.0, 1.0 if ax == 1 else 0.0, 1.0 if ax == 2 else 0.0)
    e1 = (ty * uz - tz * uy, tz * ux - tx * uz, tx * uy - ty * ux)
    n = math.sqrt(sum(c * c for c in e1))
    e1 = tuple(c / n for c in e1)
    e2 = (ty * e1[2] - tz * e1[1], tz * e1[0] - tx * e1[2], tx * e1[1] - ty * e1[0])
    # prefix sums of the perpendicular force over flying steps (for a moving offset)
    c1 = array("d", bytes(8 * (ns + 1)))
    c2 = array("d", bytes(8 * (ns + 1)))
    cn = array("d", bytes(8 * (ns + 1)))
    flyset = bytearray(ns)
    for s in fly:
        flyset[s] = 1
    for s in range(ns):
        d1 = d2 = 0.0
        if flyset[s]:
            o = 3 * s
            d1 = fb[o] * e1[0] + fb[o + 1] * e1[1] + fb[o + 2] * e1[2]
            d2 = fb[o] * e2[0] + fb[o + 1] * e2[1] + fb[o + 2] * e2[2]
        c1[s + 1] = c1[s] + d1
        c2[s + 1] = c2[s] + d2
        cn[s + 1] = cn[s] + flyset[s]
    W = max(1, int(p["drag_win"] / T) // 2)
    for s in fly:
        lo, hi = max(0, s - W), min(ns, s + W + 1)
        m = cn[hi] - cn[lo]
        o = 3 * s
        d1 = fb[o] * e1[0] + fb[o + 1] * e1[1] + fb[o + 2] * e1[2] - (c1[hi] - c1[lo]) / m
        d2 = fb[o] * e2[0] + fb[o + 1] * e2[1] + fb[o + 2] * e2[2] - (c2[hi] - c2[lo]) / m
        u1, u2 = -d1 / k_drag, -d2 / k_drag
        bx = u1 * e1[0] + u2 * e2[0]
        by = u1 * e1[1] + u2 * e2[1]
        bz = u1 * e1[2] + u2 * e2[2]
        q0, q1, q2, q3 = qm[4 * s:4 * s + 4]
        vd[o] = (1 - 2 * (q2 * q2 + q3 * q3)) * bx + 2 * (q1 * q2 - q0 * q3) * by + 2 * (q1 * q3 + q0 * q2) * bz
        vd[o + 1] = 2 * (q1 * q2 + q0 * q3) * bx + (1 - 2 * (q1 * q1 + q3 * q3)) * by + 2 * (q2 * q3 - q0 * q1) * bz
        vd[o + 2] = 2 * (q1 * q3 - q0 * q2) * bx + 2 * (q2 * q3 + q0 * q1) * by + (1 - 2 * (q1 * q1 + q2 * q2)) * bz
        ok[s] = 1
    return vd, ok


def smooth_axis(aw, axis, info, ns, T, p, sig_p, vd, dok):
    """Kalman filter + RTS smoother for one world axis.

    State x = [p, v, b, c]: position, velocity, accel bias, area centre.
      p' = p + v T + (a - b) T^2/2,  v' = v + (a - b) T,  b random walk, c const.
    Scalar measurements per step: weak v = 0 and p - c = 0 priors, drag
    velocity (horizontal axes) or a zero-velocity update at rest.
    Only the smoothed means are needed, so the backward pass skips the
    smoothed covariance. All 4x4 algebra is unrolled on scalars."""
    qa = p["q_acc"] ** 2
    qgap = p["q_acc_gap"] ** 2
    qb = (p["q_bias"] ** 2) * T
    Rv = p["sig_v"] ** 2 / T
    Rp = sig_p ** 2 / T
    Rz = p["zupt_sig"] ** 2
    Rd = p["sig_drag"] ** 2 / T
    use_drag = axis < 2
    T2 = 0.5 * T * T
    T3 = T * T * T / 3.0
    X = array("d", bytes(8 * 4 * ns))
    PP = array("d", bytes(8 * 10 * ns))
    x0 = x1 = x2 = x3 = 0.0
    p00, p01, p02, p03, p11, p12, p13, p22, p23, p33 = 1e-6, 0.0, 0.0, 0.0, 0.25, 0.0, 0.0, p["bias0"] ** 2, 0.0, 100.0
    for s in range(ns):
        if s > 0:
            st = info[s - 1]
            if st != 2:
                a = aw[3 * (s - 1) + axis]
                q = qa
            else:
                a = 0.0
                q = qgap
            u = a - x2
            x0 = x0 + x1 * T + u * T2
            x1 = x1 + u * T
            p00, p01, p02, p03, p11, p12, p13, p22, p23, p33 = _predict_cov(
                p00, p01, p02, p03, p11, p12, p13, p22, p23, p33, T, T2)
            p00 += q * T3
            p01 += q * T * T * 0.5
            p11 += q * T
            p22 += qb
        # --- scalar measurement updates ---
        # weak zero-velocity prior: H = [0 1 0 0]
        S_ = p11 + Rv
        y = -x1
        h0, h1, h2, h3 = p01, p11, p12, p13
        k = 1.0 / S_
        x0 += h0 * k * y; x1 += h1 * k * y; x2 += h2 * k * y; x3 += h3 * k * y
        p00 -= h0 * h0 * k; p01 -= h0 * h1 * k; p02 -= h0 * h2 * k; p03 -= h0 * h3 * k
        p11 -= h1 * h1 * k; p12 -= h1 * h2 * k; p13 -= h1 * h3 * k
        p22 -= h2 * h2 * k; p23 -= h2 * h3 * k; p33 -= h3 * h3 * k
        # weak 'near the centre' prior: H = [1 0 0 -1]
        h0, h1, h2, h3 = p00 - p03, p01 - p13, p02 - p23, p03 - p33
        S_ = h0 - h3 + Rp
        y = -(x0 - x3)
        k = 1.0 / S_
        x0 += h0 * k * y; x1 += h1 * k * y; x2 += h2 * k * y; x3 += h3 * k * y
        p00 -= h0 * h0 * k; p01 -= h0 * h1 * k; p02 -= h0 * h2 * k; p03 -= h0 * h3 * k
        p11 -= h1 * h1 * k; p12 -= h1 * h2 * k; p13 -= h1 * h3 * k
        p22 -= h2 * h2 * k; p23 -= h2 * h3 * k; p33 -= h3 * h3 * k
        # zero-velocity update at rest, or rotor-drag velocity in flight
        R = None
        if info[s] == 1:
            R, z = Rz, 0.0
        elif use_drag and dok[s]:
            R, z = Rd, vd[3 * s + axis]
        if R is not None:
            S_ = p11 + R
            y = z - x1
            h0, h1, h2, h3 = p01, p11, p12, p13
            k = 1.0 / S_
            x0 += h0 * k * y; x1 += h1 * k * y; x2 += h2 * k * y; x3 += h3 * k * y
            p00 -= h0 * h0 * k; p01 -= h0 * h1 * k; p02 -= h0 * h2 * k; p03 -= h0 * h3 * k
            p11 -= h1 * h1 * k; p12 -= h1 * h2 * k; p13 -= h1 * h3 * k
            p22 -= h2 * h2 * k; p23 -= h2 * h3 * k; p33 -= h3 * h3 * k
        o = 4 * s
        X[o] = x0; X[o + 1] = x1; X[o + 2] = x2; X[o + 3] = x3
        o = 10 * s
        PP[o:o + 10] = array("d", (p00, p01, p02, p03, p11, p12, p13, p22, p23, p33))
    # --- RTS backward pass (means only) ---
    out_p = array("d", bytes(8 * ns))
    out_v = array("d", bytes(8 * ns))
    s0, s1, s2, s3 = x0, x1, x2, x3
    out_p[ns - 1] = s0
    out_v[ns - 1] = s1
    for s in range(ns - 2, -1, -1):
        o = 10 * s
        f00, f01, f02, f03, f11, f12, f13, f22, f23, f33 = PP[o:o + 10]
        o = 4 * s
        a0, a1, a2, a3 = X[o], X[o + 1], X[o + 2], X[o + 3]
        st = info[s]
        if st != 2:
            a = aw[3 * s + axis]
            q = qa
        else:
            a = 0.0
            q = qgap
        u = a - a2
        xp0 = a0 + a1 * T + u * T2
        xp1 = a1 + u * T
        # predicted covariance Pp = F Pf F^T + Q
        c00, c01, c02, c03, c11, c12, c13, c22, c23, c33 = _predict_cov(
            f00, f01, f02, f03, f11, f12, f13, f22, f23, f33, T, T2)
        c00 += q * T3
        c01 += q * T * T * 0.5
        c11 += q * T
        c22 += qb
        # smoother gain C = Pf F^T Pp^-1 ; we need C * d with d = xs - xp
        d0, d1, d2, d3 = s0 - xp0, s1 - xp1, s2 - a2, s3 - a3
        # solve Pp w = d (Cholesky), then C d = Pf F^T w
        w0, w1, w2, w3 = _chol_solve(c00, c01, c02, c03, c11, c12, c13, c22, c23, c33, d0, d1, d2, d3)
        # F^T w
        g0 = w0
        g1 = T * w0 + w1
        g2 = -T2 * w0 - T * w1 + w2
        g3 = w3
        s0 = a0 + f00 * g0 + f01 * g1 + f02 * g2 + f03 * g3
        s1 = a1 + f01 * g0 + f11 * g1 + f12 * g2 + f13 * g3
        s2 = a2 + f02 * g0 + f12 * g1 + f22 * g2 + f23 * g3
        s3 = a3 + f03 * g0 + f13 * g1 + f23 * g2 + f33 * g3
        out_p[s] = s0
        out_v[s] = s1
    return out_p, out_v


def _predict_cov(p00, p01, p02, p03, p11, p12, p13, p22, p23, p33, T, T2):
    """F P F^T for F = [[1,T,-T2,0],[0,1,-T,0],[0,0,1,0],[0,0,0,1]] (symmetric P)."""
    # A = F P
    a00 = p00 + T * p01 - T2 * p02
    a01 = p01 + T * p11 - T2 * p12
    a02 = p02 + T * p12 - T2 * p22
    a03 = p03 + T * p13 - T2 * p23
    a11 = p11 - T * p12
    a12 = p12 - T * p22
    a13 = p13 - T * p23
    # (A F^T)
    n00 = a00 + T * a01 - T2 * a02
    n01 = a01 - T * a02
    n02 = a02
    n03 = a03
    n11 = a11 - T * a12
    n12 = a12
    n13 = a13
    n22 = p22
    n23 = p23
    n33 = p33
    return n00, n01, n02, n03, n11, n12, n13, n22, n23, n33


def _chol_solve(a00, a01, a02, a03, a11, a12, a13, a22, a23, a33, b0, b1, b2, b3):
    """Solve S w = b for a symmetric positive definite 4x4 S."""
    l00 = math.sqrt(max(a00, 1e-300))
    l10 = a01 / l00
    l20 = a02 / l00
    l30 = a03 / l00
    l11 = math.sqrt(max(a11 - l10 * l10, 1e-300))
    l21 = (a12 - l20 * l10) / l11
    l31 = (a13 - l30 * l10) / l11
    l22 = math.sqrt(max(a22 - l20 * l20 - l21 * l21, 1e-300))
    l32 = (a23 - l30 * l20 - l31 * l21) / l22
    l33 = math.sqrt(max(a33 - l30 * l30 - l31 * l31 - l32 * l32, 1e-300))
    y0 = b0 / l00
    y1 = (b1 - l10 * y0) / l11
    y2 = (b2 - l20 * y0 - l21 * y1) / l22
    y3 = (b3 - l30 * y0 - l31 * y1 - l32 * y2) / l33
    w3 = y3 / l33
    w2 = (y2 - l32 * w3) / l22
    w1 = (y1 - l21 * w2 - l31 * w3) / l11
    w0 = (y0 - l10 * w1 - l20 * w2 - l30 * w3) / l00
    return w0, w1, w2, w3


# --------------------------------------------------------------------------
# 6. output
# --------------------------------------------------------------------------
def write_trajectory(path, ts, t0, Tb, quats, nb, S, px, py, pz, vx, vy, vz, ns):
    T = Tb * S
    T_s = T * 1e-9
    with open(path, "w") as f:
        f.write("# timestamp tx ty tz qx qy qz qw\n")
        lines = []
        for i in range(len(ts)):
            t = ts[i]
            # attitude: nlerp between block boundaries
            u = (t - t0) / Tb
            k = int(u)
            if k < 0:
                k, w = 0, 0.0
            elif k >= nb:
                k, w = nb, 0.0
            else:
                w = u - k
            b = 4 * k
            if w > 0.0:
                q0 = quats[b] * (1 - w) + quats[b + 4] * w
                q1 = quats[b + 1] * (1 - w) + quats[b + 5] * w
                q2 = quats[b + 2] * (1 - w) + quats[b + 6] * w
                q3 = quats[b + 3] * (1 - w) + quats[b + 7] * w
                nq = 1.0 / math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
                q0 *= nq; q1 *= nq; q2 *= nq; q3 *= nq
            else:
                q0, q1, q2, q3 = quats[b], quats[b + 1], quats[b + 2], quats[b + 3]
            # position: cubic Hermite between smoother steps (states at step starts)
            us = (t - t0) / T
            s = int(us)
            if s < 0:
                s, h = 0, 0.0
            elif s >= ns - 1:
                s, h = ns - 1, 0.0
            else:
                h = us - s
            if h > 0.0:
                h2, h3 = h * h, h * h * h
                c00 = 2 * h3 - 3 * h2 + 1
                c10 = (h3 - 2 * h2 + h) * T_s
                c01 = -2 * h3 + 3 * h2
                c11 = (h3 - h2) * T_s
                x = c00 * px[s] + c10 * vx[s] + c01 * px[s + 1] + c11 * vx[s + 1]
                y = c00 * py[s] + c10 * vy[s] + c01 * py[s + 1] + c11 * vy[s + 1]
                z = c00 * pz[s] + c10 * vz[s] + c01 * pz[s + 1] + c11 * vz[s + 1]
            else:
                x, y, z = px[s], py[s], pz[s]
            if q0 < 0:
                q0, q1, q2, q3 = -q0, -q1, -q2, -q3
            lines.append(f"{t // 1000000000}.{t % 1000000000:09d} {x:.6f} {y:.6f} {z:.6f} "
                         f"{q1:.7f} {q2:.7f} {q3:.7f} {q0:.7f}\n")
            if len(lines) >= 2048:
                f.writelines(lines)
                lines.clear()
        f.writelines(lines)


# --------------------------------------------------------------------------
def estimate(in_path, out_path, params=None):
    p = dict(PARAMS)
    if params:
        p.update(params)
    ts, raw, header, is_float_ts = load(in_path)
    normalise_units(ts, raw, header, is_float_ts)
    flag, idx = clean(ts, raw, p)
    if len(idx) < 10:
        raise SystemExit("too few valid IMU samples")
    # nominal sample period from valid consecutive rows
    d = sorted(ts[idx[j + 1]] - ts[idx[j]] for j in range(min(len(idx) - 1, 4000)))
    dt = d[len(d) // 2]
    Tb = dt * p["block"]
    Tb_s = Tb * 1e-9
    t0 = ts[idx[0]]
    t_last_valid = ts[idx[-1]]
    t_end = max(ts[len(ts) - 1], t_last_valid)
    blk, cnt, vib, nb = make_blocks(ts, raw, idx, t0, t_end, Tb)
    del raw
    last_valid_block = int((t_last_valid - t0) // Tb)
    fill_gyro_gaps(blk, cnt, nb, last_valid_block)
    rest, runs = detect_rest(blk, cnt, nb, last_valid_block, Tb_s, p)
    quats, bias, g_mag = attitude(blk, cnt, nb, last_valid_block, Tb_s, rest, runs, p)
    del bias
    S = p["kf_step"]
    aw, fb, qm, vs, info, ns = world_accel_steps(blk, cnt, vib, nb, quats, g_mag, rest, last_valid_block, S, p)
    del blk, cnt, vib
    T = Tb_s * S
    vd, dok = drag_velocity(fb, qm, vs, info, ns, T, p)
    del fb, qm, vs
    px, vx = smooth_axis(aw, 0, info, ns, T, p, p["sig_p_xy"], vd, dok)
    py, vy = smooth_axis(aw, 1, info, ns, T, p, p["sig_p_xy"], vd, dok)
    pz, vz = smooth_axis(aw, 2, info, ns, T, p, p["sig_p_z"], vd, dok)
    write_trajectory(out_path, ts, t0, Tb, quats, nb, S, px, py, pz, vx, vy, vz, ns)
    n = len(ts)
    stats = {
        "rows": n,
        "valid": len(idx),
        "dup": flag.count(DUP),
        "stuck": flag.count(STUCK),
        "spike": flag.count(SPIKE),
        "invalid": flag.count(INVALID),
        "duration_s": (t_end - t0) * 1e-9,
        "blind_s": (t_end - t_last_valid) * 1e-9,
        "dt_ms": dt * 1e-6,
        "rest_runs": len(runs),
        "drag_s": sum(dok) * T,
        "rest_s": sum(r[1] - r[0] + 1 for r in runs) * Tb_s,
    }
    return stats


def main(argv):
    import argparse
    import json
    import time
    ap = argparse.ArgumentParser(description="Degraded IMU CSV -> 6-DoF TUM trajectory")
    ap.add_argument("input", help="IMU csv, dataset folder (imu0/data.csv) or zip")
    ap.add_argument("output", nargs="?", default="estimated_trajectory.txt",
                    help="output file or folder (default: ./estimated_trajectory.txt)")
    ap.add_argument("-o", dest="out", default=None, help="output path (overrides positional)")
    ap.add_argument("--meta", default=None, help="also write run statistics as JSON")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VAL",
                    help="override a tuning parameter")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    params = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        params[k] = type(PARAMS[k])(float(v)) if k in PARAMS else float(v)
    out = a.out or a.output
    if os.path.isdir(out):
        out = os.path.join(out, "estimated_trajectory.txt")
    t = time.perf_counter()
    stats = estimate(a.input, out, params)
    stats["runtime_s"] = time.perf_counter() - t
    stats["imu_seconds"] = stats.pop("duration_s", None) or stats["rows"] * stats["dt_ms"] * 1e-3
    stats["ms_per_imu_second"] = 1000.0 * stats["runtime_s"] / max(stats["imu_seconds"], 1e-9)
    if a.meta:
        with open(a.meta, "w") as f:
            json.dump(stats, f, indent=2)
    if a.verbose:
        print(" ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}" for k, v in stats.items()),
              file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
