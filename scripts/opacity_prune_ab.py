#!/usr/bin/env python3
"""Is the import's opacity prune (alpha < 0.02) visually free? (ADR-0007 follow-up, docs/cleaning.md op 2)

Every import (app, Windows viewer, `splatconv clean`) drops splats whose opacity is below 0.02 before
anything else; on trained scenes that is 20-35 % of the splats. ADR-0007 left open whether that
costs visible quality. This script cleans each raw scene with the import's pipeline (no SOR, as the
app's default import; needle clamp and scale cap at their defaults; SH 1) at several thresholds,
with every other step identical, and renders every arm at the same poses as the alpha = 0 arm:

  a0       --alpha 0       (reference: nothing pruned by opacity)
  a0.005, a0.01, a0.02 (shipped)
  b1m-a0, b1m-a0.02         the app's default 1 M budget on top (importance = alpha x area ranks the
                            splats, so with alpha 0 the budget itself decides which faint ones go)

Poses: the app's start view (ADR-0014, taken from the a0 arm so every arm shares the camera),
swung about its up axis by each --swing and pulled to each --pull, as palette_home_ab.py. Each arm
renders all poses in one desktop process (`--pose-file`), twice:
  exact    32-bit keys, no contribution cull (isolates the prune)
  shipped  16-bit keys + min_contribution 0.1 (what a phone user sees; the cull may already drop
           most faint splats at run time)
plus a repeat of a0 per flag set (the renderer's run-to-run floor). Reported per arm and flag set:
splat count, PSNR min / mean against a0, the pixel tail (share of pixels off by > 4 / > 8 levels,
p99.9, max), and the mean visible keys per pose (what the sort and draw pay).

Usage:
  python scripts/opacity_prune_ab.py --exe build/desktop/Release/pocketsplat-desktop.exe \\
      --splatconv build/tools/splatconv/Release/splatconv.exe --work bench-out/opacity-prune \\
      --scene data/raw/public/stump.ply --scene data/raw/hornedlizard.ply \\
      --csv docs/benchmarks/opacity-prune-<hash>-<date>.csv

The cleaned PLYs and the frames stay in --work (frames are needed for figures; delete afterwards).
stdlib + numpy only.
"""
import argparse
import csv
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_check import read_ppm  # noqa: E402

HOME_RE = re.compile(r"home view: focus (\S+) eye (\S+) up (\S+)")
ARMS = [("a0", 0.0, 0), ("a0.005", 0.005, 0), ("a0.01", 0.01, 0), ("a0.02", 0.02, 0),
        ("b1m-a0", 0.0, 1000000), ("b1m-a0.02", 0.02, 1000000)]
VISIBLE_LAG = 2  # frames between a pose and the visible count the host reports for it
FLAGS = {"exact": ["--key-bits", "32", "--min-contribution", "0"],
         "shipped": ["--key-bits", "16", "--min-contribution", "0.1"]}


def vec(text):
    return [float(x) for x in text.split(",")]


def fmt(v):
    return ",".join(f"{x:.6f}" for x in v)


def rotate(v, axis, angle):  # Rodrigues
    c, s = math.cos(angle), math.sin(angle)
    d = sum(a * b for a, b in zip(axis, v))
    cross = [axis[1] * v[2] - axis[2] * v[1], axis[2] * v[0] - axis[0] * v[2], axis[0] * v[1] - axis[1] * v[0]]
    return [v[i] * c + cross[i] * s + axis[i] * d * (1 - c) for i in range(3)]


def run(cmd):
    out = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"{cmd[0]} failed ({out.returncode}): {out.stderr.strip()[-400:]}")
    return out.stdout


def clean(splatconv, src, dst, alpha, budget):
    if not dst.exists():
        run([splatconv, "clean", src, dst, "--sh", "1", "--no-sor", "--alpha", str(alpha),
             "--budget", str(budget if budget else 1000000000), "--report", dst.with_suffix(".json")])
    report = json.loads(dst.with_suffix(".json").read_text())
    ops = {op["op"]: op for op in report.get("ops", [])}
    return report, ops


def render(exe, scene, size, poses_file, flags, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "frames.csv"
    run([exe, scene, "--offscreen", "--no-hud", "--width", size[0], "--height", size[1], "--pose-file",
         poses_file, "--screenshot-dir", out_dir, "--csv", csv_path] + flags)
    rows = [r for r in csv.DictReader(line for line in csv_path.open() if not line.startswith("#"))]
    # The host reads the visible count from a slot's previous submission: row t holds pose t - 2.
    # The pose file carries two extra poses (see main) so every real pose gets its row.
    return [int(r["visible"]) for r in rows[VISIBLE_LAG:]]


def frame(dir_, t):
    w, h, rgb = read_ppm(dir_ / f"frame_{t:04d}.ppm")
    return np.frombuffer(rgb, dtype=np.uint8).reshape(h, w, 3)


def compare(dir_, ref_dir, n):
    scores, off4, off8, p999, worst = [], [], [], [], 0
    for t in range(n):
        a, b = frame(dir_, t).astype(np.int16), frame(ref_dir, t).astype(np.int16)
        mse = float(((a - b).astype(np.float64) ** 2).mean())
        scores.append(math.inf if mse == 0 else 10 * math.log10(255.0 ** 2 / mse))
        diff = np.abs(a - b).max(axis=2)
        off4.append(float((diff > 4).mean()))
        off8.append(float((diff > 8).mean()))
        p999.append(float(np.quantile(diff, 0.999)))
        worst = max(worst, int(diff.max()))
    return scores, off4, off8, p999, worst


def build_hash():
    repo = Path(__file__).resolve().parent.parent
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True, check=True).stdout.strip()
    return head + ("-dirty" if dirty else "")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", required=True, type=Path)
    ap.add_argument("--splatconv", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--scene", action="append", required=True, help="raw PLY/SPZ")
    ap.add_argument("--swing", type=float, nargs="+", default=[-25, -12.5, 0, 12.5, 25], help="degrees about up")
    ap.add_argument("--pull", type=float, nargs="+", default=[1.0, 0.6], help="eye distance x this")
    ap.add_argument("--width", type=int, default=864)
    ap.add_argument("--height", type=int, default=1872)
    ap.add_argument("--csv", required=True)
    args = ap.parse_args()
    exe, splatconv = args.exe.resolve(), args.splatconv.resolve()
    size = (str(args.width), str(args.height))
    build = build_hash()
    rows = []
    for src in args.scene:
        src = Path(src).resolve()
        name = src.name.split(".")[0]
        work = (args.work / name).resolve()
        work.mkdir(parents=True, exist_ok=True)
        cleaned = {}
        for arm, alpha, budget in ARMS:
            dst = work / f"{name}.{arm}.ply"
            report, ops = clean(splatconv, src, dst, alpha, budget)
            cleaned[arm] = (dst, report, ops)
        ref_ply = cleaned["a0"][0]
        match = HOME_RE.search(run([exe, ref_ply, "--offscreen", "--no-hud", "--frames", "1", "--width", size[0],
                                    "--height", size[1], "--home-view"]))
        focus, eye, up = (vec(g) for g in match.groups())
        poses, names = [], []
        for pull in args.pull:
            offset = [pull * (e - f) for e, f in zip(eye, focus)]
            for swing in args.swing:
                e = [f + o for f, o in zip(focus, rotate(offset, up, math.radians(swing)))]
                poses.append(f"{fmt(e)} {fmt(focus)} {fmt(up)}\n")
                names.append(f"{swing:g}/{pull:g}")
        poses_file = work / "poses.txt"
        n = len(poses)
        poses_file.write_text("".join(poses + poses[:VISIBLE_LAG]))  # padding: visible counts lag
        for flag_name, flags in FLAGS.items():
            ref_dir = work / f"a0-{flag_name}"
            ref_visible = render(exe, ref_ply, size, poses_file, flags, ref_dir)
            entries = [("a0@repeat", ref_ply, work / f"a0-{flag_name}-repeat")]
            entries += [(arm, cleaned[arm][0], work / f"{arm}-{flag_name}") for arm, _, _ in ARMS if arm != "a0"]
            for arm, ply, out_dir in entries:
                visible = render(exe, ply, size, poses_file, flags, out_dir)
                scores, off4, off8, p999, worst = compare(out_dir, ref_dir, n)
                base = arm.split("@")[0]
                report, ops = cleaned[base][1], cleaned[base][2]
                opacity_removed = ops.get("prune_opacity", {}).get("removed", 0)
                row = {"build": build, "scene": name, "arm": arm, "render": flag_name,
                       "input_splats": report.get("input_count", ""), "splats": report.get("output_count", ""),
                       "removed_by_opacity": opacity_removed,
                       "psnr_min_db": f"{min(scores):.2f}", "psnr_mean_db": f"{sum(scores) / n:.2f}",
                       "psnr_per_pose_db": " ".join(f"{s:.2f}" for s in scores),
                       "off4_pct": f"{100 * sum(off4) / n:.4f}", "off8_pct": f"{100 * sum(off8) / n:.5f}",
                       "diff_p999_levels": f"{sum(p999) / n:.2f}", "diff_max_levels": worst,
                       "visible_mean": round(sum(visible[:n]) / n), "visible_ref_mean": round(sum(ref_visible[:n]) / n),
                       "poses": " ".join(names), "resolution": f"{size[0]}x{size[1]}",
                       "render_flags": " ".join(flags)}
                rows.append(row)
                print(f"{name:>16} {arm:>10} {flag_name:7s}: {row['splats']:>9} splats, min {min(scores):6.2f} "
                      f"mean {sum(scores) / n:6.2f} dB, >4 {row['off4_pct']} %, >8 {row['off8_pct']} %, "
                      f"p99.9 {row['diff_p999_levels']}, max {worst}, visible {row['visible_mean']:,} "
                      f"(ref {row['visible_ref_mean']:,})", flush=True)
        with open(args.csv, "w", newline="") as f:  # after every scene: partial results survive
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(f"summary csv written: {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
