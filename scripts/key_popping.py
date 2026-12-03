#!/usr/bin/env python3
"""Does the phone's 16-bit depth key make splats pop while the camera moves? (ADR-0008 open question)

The Android viewer sorts with 16-bit keys (ln depth over the frame's pack-AABB depth range) and culls
at min_contribution 0.1; the desktop host and the golden images use 32-bit keys. Still images of the
two were checked in ADR-0008 (worst pose 43.5 vs 43.9 dB). Popping is a motion artifact: two splats
whose keys tie or swap between frames change their blend order, and a pixel jumps for one frame.

For each scene the camera moves along a slow path near the app's start view (ADR-0014):
  swing  - the eye turns +-amplitude degrees about the home view's up through the focus (sine, one cycle)
  dolly  - the eye moves toward the focus to `--dolly` of its distance and back (cosine, one cycle)
Each arm renders the whole path in ONE desktop process (`--pose-file`, consecutive frames share a GPU
session as in the app): k16 and k32 (16 / 32-bit keys, both at min_contribution 0.1, so the key
width is the only difference), and a repeat of each (k16b, k32b) for the run-to-run floors.

Per frame t the static error is PSNR(k16_t, k32_t). Popping is the part of the 16-bit sequence's
frame-to-frame change that the 32-bit sequence does not have: D_t = k16_t - k32_t,
flicker_t = |D_t - D_{t-1}| per pixel (largest channel, 8-bit levels). Its share above 8 levels, its
99.9th percentile and its maximum are reported per frame, with the same statistics for two controls:
 * 32-bit floor: D = k32b - k32 (the renderer's own nondeterminism; any metric below it is noise)
 * second 16-bit run: D = k16b - k32 (does the flicker repeat, i.e. is it tied to the path, or is it
   tie order that changes from run to run?)
and, for scale, the share of pixels that move by more than 8 levels between frames in the 32-bit
sequence anyway (the motion itself).

Usage:
  python scripts/key_popping.py --exe build/desktop/Release/pocketsplat-desktop.exe \\
      --scene data/derived/bench/stump-full.sh0.pspk --scene data/derived/hornedlizard.clean.spz \\
      --csv docs/benchmarks/key-popping-<hash>-<date>.csv --keep bench-out/key-popping

--keep DIR keeps every frame (PPM) under DIR/<scene>/<path>/<arm>/ for media; without it the frames
live in a temp dir and are deleted per scene. stdlib + numpy only.
"""
import argparse
import csv
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_check import read_ppm  # noqa: E402

HOME_RE = re.compile(r"home view: focus (\S+) eye (\S+) up (\S+)")
ARMS = {"k16": ["--key-bits", "16"], "k32": ["--key-bits", "32"],
        "k16b": ["--key-bits", "16"], "k32b": ["--key-bits", "32"]}


def vec(text):
    return [float(x) for x in text.split(",")]


def fmt(v):
    return ",".join(f"{x:.6f}" for x in v)


def rotate(v, axis, angle):  # Rodrigues
    c, s = math.cos(angle), math.sin(angle)
    d = sum(a * b for a, b in zip(axis, v))
    cross = [axis[1] * v[2] - axis[2] * v[1], axis[2] * v[0] - axis[0] * v[2], axis[0] * v[1] - axis[1] * v[0]]
    return [v[i] * c + cross[i] * s + axis[i] * d * (1 - c) for i in range(3)]


def home_view(exe, scene, size):
    out = subprocess.run([exe, scene, "--offscreen", "--no-hud", "--frames", "1", "--width", str(size[0]),
                          "--height", str(size[1]), "--home-view"], capture_output=True, text=True)
    m = HOME_RE.search(out.stdout)
    if out.returncode != 0 or not m:
        sys.exit(f"home view failed for {scene}: {out.stderr.strip()[-300:]}")
    return vec(m.group(1)), vec(m.group(2)), vec(m.group(3))


def path_poses(kind, focus, eye, up, frames, amplitude_deg, dolly):
    rel = [e - f for e, f in zip(eye, focus)]
    poses = []
    for i in range(frames):
        phase = 2.0 * math.pi * i / frames
        if kind == "swing":
            r = rotate(rel, up, math.radians(amplitude_deg) * math.sin(phase))
        else:
            s = 1.0 - (1.0 - dolly) * 0.5 * (1.0 - math.cos(phase))
            r = [x * s for x in rel]
        poses.append(([f + x for f, x in zip(focus, r)], focus, up))
    return poses


def render_path(exe, scene, poses, size, flags, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    pose_file = out_dir / "poses.txt"
    pose_file.write_text("".join(f"{fmt(e)} {fmt(f)} {fmt(u)}\n" for e, f, u in poses))
    cmd = [exe, scene, "--offscreen", "--no-hud", "--width", str(size[0]), "--height", str(size[1]),
           "--min-contribution", "0.1", "--pose-file", str(pose_file), "--screenshot-dir", str(out_dir)] + flags
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"render failed ({out.returncode}): {out.stderr.strip()[-400:]}")


def load(dir_, t):
    w, h, rgb = read_ppm(dir_ / f"frame_{t:04d}.ppm")
    return np.frombuffer(rgb, dtype=np.uint8).reshape(h, w, 3).astype(np.int16)


def psnr(a, b):
    mse = float(((a.astype(np.float64) - b) ** 2).mean())
    return float("inf") if mse == 0.0 else 10.0 * math.log10(255.0 ** 2 / mse)


def flicker_stats(d_prev, d_now):
    f = np.abs(d_now - d_prev).max(axis=2)
    return float((f > 8).mean()), float(np.percentile(f, 99.9)), int(f.max()), f


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", required=True)
    ap.add_argument("--scene", action="append", required=True)
    ap.add_argument("--width", type=int, default=864)
    ap.add_argument("--height", type=int, default=1872)
    ap.add_argument("--frames", type=int, default=120, help="frames per path (one cycle)")
    ap.add_argument("--amplitude", type=float, default=10.0, help="swing amplitude, degrees")
    ap.add_argument("--dolly", type=float, default=0.65, help="closest eye distance as a share of home")
    ap.add_argument("--paths", nargs="+", default=["swing", "dolly"])
    ap.add_argument("--csv", required=True, help="per-frame CSV")
    ap.add_argument("--keep", default="", help="keep the frames under this directory")
    args = ap.parse_args()
    size = (args.width, args.height)
    args.exe = str(Path(args.exe).resolve())  # CreateProcess does not search a relative path

    rows = []
    for scene in args.scene:
        name = Path(scene).name.split(".")[0]
        focus, eye, up = home_view(args.exe, scene, size)
        work = Path(args.keep) / name if args.keep else Path(tempfile.mkdtemp(prefix="keypop-"))
        for kind in args.paths:
            poses = path_poses(kind, focus, eye, up, args.frames, args.amplitude, args.dolly)
            dirs = {arm: work / kind / arm for arm in ARMS}
            for arm, flags in ARMS.items():
                render_path(args.exe, scene, poses, size, flags, dirs[arm])
            prev = None
            for t in range(args.frames):
                img = {arm: load(dirs[arm], t) for arm in ARMS}
                d = {"k16": img["k16"] - img["k32"], "k16b": img["k16b"] - img["k32"],
                     "k32b": img["k32b"] - img["k32"]}
                row = {"scene": name, "path": kind, "frame": t,
                       "psnr_k16_vs_k32": round(psnr(img["k16"], img["k32"]), 3),
                       "psnr_k16_repeat": round(psnr(img["k16b"], img["k16"]), 3),
                       "psnr_k32_repeat": round(psnr(img["k32b"], img["k32"]), 3)}
                if prev is not None:
                    for key, label in (("k16", "k16"), ("k16b", "k16b"), ("k32b", "floor32")):
                        share, p999, mx, _ = flicker_stats(prev["d"][key], d[key])
                        row[f"flicker_{label}_share8"] = f"{share:.6f}"
                        row[f"flicker_{label}_p999"] = round(p999, 2)
                        row[f"flicker_{label}_max"] = mx
                    motion = np.abs(img["k32"] - prev["k32"]).max(axis=2)
                    row["motion_k32_share8"] = f"{float((motion > 8).mean()):.6f}"
                rows.append(row)
                prev = {"d": d, "k32": img["k32"]}
            k = [r for r in rows if r["scene"] == name and r["path"] == kind and "flicker_k16_share8" in r]
            def mean(col):
                return sum(float(r[col]) for r in k) / len(k)
            print(f"{name:16s} {kind:5s} psnr16 min {min(r['psnr_k16_vs_k32'] for r in k):6.2f} | "
                  f"flicker>8 k16 {100 * mean('flicker_k16_share8'):.4f}% (max frame "
                  f"{100 * max(float(r['flicker_k16_share8']) for r in k):.4f}%) k16b "
                  f"{100 * mean('flicker_k16b_share8'):.4f}% floor32 {100 * mean('flicker_floor32_share8'):.4f}% "
                  f"| p99.9 k16 {mean('flicker_k16_p999'):.1f} max {max(r['flicker_k16_max'] for r in k)} | "
                  f"motion>8 {100 * mean('motion_k32_share8'):.2f}%", flush=True)
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)

    fields = list(rows[1].keys())
    with open(args.csv, "w", newline="") as f:
        f.write(f"# key_popping.py: {args.width}x{args.height}, {args.frames} frames per path, swing "
                f"+-{args.amplitude} deg, dolly to {args.dolly}, min_contribution 0.1 in every arm, desktop RTX\n")
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
