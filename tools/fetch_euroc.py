#!/usr/bin/env python3
"""
fetch_euroc.py - pull only the IMU and ground-truth CSVs of the EuRoC MAV
sequences from ETH's research collection, without downloading the
multi-GB archives.

ETH serves EuRoC as three huge zips (machine_hall, vicon_room1/2). Each holds
one deflated inner zip per sequence, with the camera PNGs first and the small
CSV files at the very end. We read the outer zip's central directory with HTTP
range requests, fetch only the last few MB of each inner zip's compressed
stream, re-synchronise the deflate decoder on a stored block boundary, and
inflate the CSV entries from the recovered inner-zip bytes.

Usage:  python tools/fetch_euroc.py [out_dir] [SEQ ...]
"""
import os
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib

BASE = "https://www.research-collection.ethz.ch/server/api/core/bitstreams/"
ARCHIVES = {
    "machine_hall": ("7b2419c1-62b5-4714-b7f8-485e5fe3e5fe", 12683729426),
    "vicon_room1": ("02ecda9a-298f-498b-970c-b7c44334d880", 6042263426),
    "vicon_room2": ("ea12bc01-3677-4b4c-853d-87c7870b8c44", 6013384949),
}
SEQUENCES = {
    "MH_01_easy": "machine_hall", "MH_02_easy": "machine_hall", "MH_03_medium": "machine_hall",
    "MH_04_difficult": "machine_hall", "MH_05_difficult": "machine_hall",
    "V1_01_easy": "vicon_room1", "V1_02_medium": "vicon_room1", "V1_03_difficult": "vicon_room1",
    "V2_01_easy": "vicon_room2", "V2_02_medium": "vicon_room2", "V2_03_difficult": "vicon_room2",
}
WANTED = {
    "mav0/imu0/data.csv": "imu0.csv",
    "mav0/state_groundtruth_estimate0/data.csv": "gt.csv",
}


def http_range(url, start, end):
    for attempt in range(10):
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
            code = getattr(e, "code", None)
            if code not in (None, 429, 500, 502, 503, 504):
                raise
            time.sleep(min(60, 8 * (attempt + 1)))
    raise RuntimeError(f"giving up on {url} [{start}-{end}]")


def central_directory(url, size):
    tail = http_range(url, size - 65536, size - 1)
    i = tail.rfind(b"PK\x05\x06")
    cd_size, cd_off = struct.unpack("<II", tail[i + 12:i + 20])
    if 0xFFFFFFFF in (cd_size, cd_off):
        j = tail.rfind(b"PK\x06\x06")
        cd_size, cd_off = struct.unpack("<QQ", tail[j + 40:j + 56])
    cd = http_range(url, cd_off, cd_off + cd_size - 1)
    entries, p = {}, 0
    while cd[p:p + 4] == b"PK\x01\x02":
        method = struct.unpack("<H", cd[p + 10:p + 12])[0]
        csize, usize = struct.unpack("<II", cd[p + 20:p + 28])
        nlen, elen, clen = struct.unpack("<HHH", cd[p + 28:p + 34])
        loff = struct.unpack("<I", cd[p + 42:p + 46])[0]
        name = cd[p + 46:p + 46 + nlen].decode("utf-8", "replace")
        extra = cd[p + 46 + nlen:p + 46 + nlen + elen]
        q = 0
        while q + 4 <= len(extra):
            hid, hl = struct.unpack("<HH", extra[q:q + 4])
            if hid == 1:
                r = q + 4
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack("<Q", extra[r:r + 8])[0]; r += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack("<Q", extra[r:r + 8])[0]; r += 8
                if loff == 0xFFFFFFFF:
                    loff = struct.unpack("<Q", extra[r:r + 8])[0]
            q += 4 + hl
        entries[name] = dict(method=method, csize=csize, usize=usize, loff=loff)
        p += 46 + nlen + elen + clen
    return entries


def resync_inflate(buf):
    """Inflate a raw deflate stream that starts at an unknown position.

    Looks for a stored block (LEN followed by its one's complement NLEN),
    prepends a synthetic stored-block header and inflates from there with a
    zero-primed 32 KB window. Back-references into the unknown window only
    corrupt bytes near the start, far away from the CSV files we want."""
    zdict = b"\0" * 32768
    for j in range(0, min(len(buf) - 4, 4 * 2**20)):
        ln = buf[j] | (buf[j + 1] << 8)
        nl = buf[j + 2] | (buf[j + 3] << 8)
        if ln < 1024 or (ln ^ 0xFFFF) != nl:
            continue
        d = zlib.decompressobj(-15, zdict=zdict)
        try:
            out = d.decompress(b"\x00" + buf[j:])
        except zlib.error:
            continue
        if len(out) > len(buf) // 2:
            return out
    raise RuntimeError("could not resynchronise deflate stream")


def inner_directory(tail, inner_size):
    """Parse the inner zip's central directory from its recovered tail bytes."""
    k = tail.rfind(b"PK\x05\x06")
    cd_size, cd_off = struct.unpack("<II", tail[k + 12:k + 20])
    p = len(tail) - (inner_size - cd_off)
    if p < 0 or tail[p:p + 4] != b"PK\x01\x02":
        raise RuntimeError("inner central directory not inside fetched tail")
    entries = {}
    while tail[p:p + 4] == b"PK\x01\x02":
        csize = struct.unpack("<I", tail[p + 20:p + 24])[0]
        nlen, elen, clen = struct.unpack("<HHH", tail[p + 28:p + 34])
        loff = struct.unpack("<I", tail[p + 42:p + 46])[0]
        name = tail[p + 46:p + 46 + nlen].decode("utf-8", "replace")
        entries[name] = (loff, csize)
        p += 46 + nlen + elen + clen
    return entries


def inflate_entry(inner, name):
    sig = b"PK\x03\x04"
    i = inner.find(name.encode())
    while i >= 30 and inner[i - 30:i - 26] != sig:
        i = inner.find(name.encode(), i + 1)
    if i < 30:
        raise RuntimeError(f"{name}: local header not in fetched window")
    i -= 30
    method = struct.unpack("<H", inner[i + 8:i + 10])[0]
    nlen, elen = struct.unpack("<HH", inner[i + 26:i + 30])
    start = i + 30 + nlen + elen
    if method == 0:
        return inner[start:start + struct.unpack("<I", inner[i + 18:i + 22])[0]]
    d = zlib.decompressobj(-15)
    data = d.decompress(inner[start:])
    if not d.eof:
        raise RuntimeError(f"{name}: truncated")
    return data


def fetch(seq, out_dir, cd_cache):
    arch = SEQUENCES[seq]
    bid, size = ARCHIVES[arch]
    url = BASE + bid + "/content"
    if arch not in cd_cache:
        cd_cache[arch] = central_directory(url, size)
    e = cd_cache[arch][f"{arch}/{seq}/{seq}.zip"]
    hdr = http_range(url, e["loff"], e["loff"] + 29)
    nlen, elen = struct.unpack("<HH", hdr[26:30])
    ds = e["loff"] + 30 + nlen + elen
    t0 = time.time()
    nread = 0
    tail_n = min(3 * 2**20, e["csize"])
    tail = resync_inflate(http_range(url, ds + e["csize"] - tail_n, ds + e["csize"] - 1))
    nread += tail_n
    inner_cd = inner_directory(tail, e["usize"])
    ratio = e["csize"] / e["usize"]
    margin = 2**20
    files = {}
    for name, fname in WANTED.items():
        loff, csz = inner_cd[name]
        a = max(0, int(loff * ratio) - margin)
        b = min(e["csize"] - 1, int((loff + csz) * ratio) + margin)
        inner = resync_inflate(http_range(url, ds + a, ds + b))
        nread += b - a + 1
        files[fname] = inflate_entry(inner, name)
    os.makedirs(os.path.join(out_dir, seq), exist_ok=True)
    for fname, data in files.items():
        with open(os.path.join(out_dir, seq, fname), "wb") as f:
            f.write(data)
    print(f"{seq}: {nread / 2**20:.1f} MB read in {time.time() - t0:.0f}s ->",
          ", ".join(f"{k} {len(v) / 2**20:.1f} MB" for k, v in files.items()), flush=True)


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else "data/euroc"
    seqs = sys.argv[2:] or list(SEQUENCES)
    cache = {}
    for s in seqs:
        if all(os.path.exists(os.path.join(out_dir, s, f)) for f in WANTED.values()):
            print(f"{s}: already present", flush=True)
            continue
        try:
            fetch(s, out_dir, cache)
        except Exception as ex:  # keep going with the other sequences
            print(f"{s}: FAILED {ex}", flush=True)


if __name__ == "__main__":
    main()
