#!/usr/bin/env python3
"""Which splats should an import budget keep? (docs/cleaning.md op 6, S41 finding)

The import's budget prune keeps the N splats with the largest importance alpha * (sx sy + sy sz + sz sx),
an area in world units. In a 360-degree outdoor capture the largest splats are the far background,
so a 5-6 M scene cut to 1 M keeps the trees and loses the subject (stump 16.7 dB at its start view).
This script compares ranking rules on cleaned scenes (`splatconv clean --no-sor --budget 1000000000`
output, i.e. the import before its budget step), with numpy, without touching the C++:

  world        today's rule
  core<q>      importance / max(d, r)^2: d = distance from the scene's robust centre (per-axis median
               of the positions), r = the q-quantile of d. Inside the core the order is today's;
               outside, a splat counts by about how large it looks from the core.

With --splatconv, the arms come from the C++ rule (`splatconv clean --budget-core Q` with every other
op neutral, i.e. splatcore::select_budget, the import's and the partial open's code); the numpy arm
is still computed, and the CSV records how many kept splats the two choose differently.

Each arm's kept splats are written as a PLY and rendered by the desktop host (exact settings:
32-bit keys, no cull) against the uncut scene at three sets of poses:
  home      the uncut scene's start view (ADR-0014), swung +-12.5 / 25 deg and pulled to 0.6 (10 poses)
  overview  the same direction pulled back to 2x, 4x and 8x the start distance (what the far views lose)
  own       the arm's own start view (what the app opens with after that import), swung as `home`;
            also reported: how far its focus lies from the uncut scene's focus, in units of the
            uncut start distance.
Visible splats at the uncut start view and at the arm's own start view give the render cost the cut
leaves the app with: `*_visible` with the desktop's defaults (32-bit keys, no cull: every splat in the
frustum), `*_visible_phone` with the phone's (16-bit keys, contribution cull 0.1 px). --visible-only
skips the images and records only these counts.

Usage:
  python scripts/budget_ab.py --exe build/desktop/Release/pocketsplat-desktop.exe --work bench-out/budget \\
      --scene stump --scene truck --budget 1000000 --csv docs/benchmarks/budget-<hash>-<date>.csv \\
      [--splatconv build/tools/splatconv/Release/splatconv.exe]

--work holds <scene>.clean.ply; arm PLYs and frames are written next to them. Frames are deleted after
scoring except each set's centre pose (--keep-frames keeps all). stdlib + numpy only.
"""
import argparse
import csv
import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_check import read_ppm  # noqa: E402

HOME_RE = re.compile(r"home view: focus (\S+) eye (\S+) up (\S+)")
FLAGS = ["--key-bits", "32", "--min-contribution", "0"]


def read_ply(path):
    data = Path(path).read_bytes()
    end = data.index(b"end_header") + len(b"end_header\n")
    header = data[:end].decode()
    props = [line.split()[-1] for line in header.splitlines() if line.startswith("property")]
    count = int(re.search(r"element vertex (\d+)", header).group(1))
    arr = np.frombuffer(data, dtype="<f4", count=count * len(props), offset=end).reshape(count, len(props))
    return header, props, arr


def write_ply(path, header, arr):
    header = re.sub(r"element vertex \d+", f"element vertex {arr.shape[0]}", header)
    with open(path, "wb") as f:
        f.write(header.encode())
        f.write(np.ascontiguousarray(arr, dtype="<f4").tobytes())


def importances(props, arr, quantiles):
    col = {p: i for i, p in enumerate(props)}
    alpha = 1.0 / (1.0 + np.exp(-arr[:, col["opacity"]].astype(np.float64)))
    s = np.exp(arr[:, [col["scale_0"], col["scale_1"], col["scale_2"]]].astype(np.float64))
    world = alpha * (s[:, 0] * s[:, 1] + s[:, 1] * s[:, 2] + s[:, 2] * s[:, 0])
    pos = arr[:, [col["x"], col["y"], col["z"]]].astype(np.float64)
    centre = np.median(pos, axis=0)
    d = np.linalg.norm(pos - centre, axis=1)
    rules = {"world": world}
    for q in quantiles:
        r = float(np.quantile(d, q))
        rules[f"core{q:g}"] = world / np.maximum(d, r) ** 2
    return rules


def cpp_arm(splatconv, src, dst, budget, q):
    """The C++ budget cut alone: every other clean op is made a no-op, the order is kept."""
    run([splatconv, "clean", src, dst, "--alpha", "0", "--scale-frac", "1e9", "--no-needle-clamp", "--no-sor",
         "--no-morton", "--budget", budget, "--budget-core", q])


def row_keys(arr, props):
    col = {p: i for i, p in enumerate(props)}
    xyz = np.ascontiguousarray(arr[:, [col["x"], col["y"], col["z"]]], dtype="<f4")
    return xyz.view(np.dtype((np.void, 12))).ravel()


def run(cmd):
    out = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"{cmd[0]} failed ({out.returncode}): {out.stderr.strip()[-400:]}")
    return out.stdout


def home(exe, ply, size):
    m = HOME_RE.search(run([exe, ply, "--offscreen", "--no-hud", "--frames", "1", "--width", size[0], "--height",
                            size[1], "--home-view"]))
    return [[float(x) for x in g.split(",")] for g in m.groups()]


def rotate(v, axis, angle):
    c, s = math.cos(angle), math.sin(angle)
    d = sum(a * b for a, b in zip(axis, v))
    cross = [axis[1] * v[2] - axis[2] * v[1], axis[2] * v[0] - axis[0] * v[2], axis[0] * v[1] - axis[1] * v[0]]
    return [v[i] * c + cross[i] * s + axis[i] * d * (1 - c) for i in range(3)]


def poses_around(focus, eye, up, pulls, swings):
    out = []
    for pull in pulls:
        off = [pull * (e - f) for e, f in zip(eye, focus)]
        for sw in swings:
            e = [f + o for f, o in zip(focus, rotate(off, up, math.radians(sw)))]
            out.append((e, focus, up))
    return out


def fmt(v):
    return ",".join(f"{x:.6f}" for x in v)


def render(exe, ply, size, poses, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    pf = out_dir / "poses.txt"
    pf.write_text("".join(f"{fmt(e)} {fmt(f)} {fmt(u)}\n" for e, f, u in poses))
    run([exe, ply, "--offscreen", "--no-hud", "--width", size[0], "--height", size[1], "--pose-file", pf,
         "--screenshot-dir", out_dir] + FLAGS)
    imgs = []
    for t in range(len(poses)):
        w, h, rgb = read_ppm(out_dir / f"frame_{t:04d}.ppm")
        imgs.append(np.frombuffer(rgb, np.uint8).reshape(h, w, 3))
    return imgs


PHONE = ["--key-bits", "16", "--min-contribution", "0.1"]


def visible(exe, ply, size, pose, out_dir, flags=()):
    """Visible splats at one pose: the pose repeated 4 frames (the count lags 2), last CSV row."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pf, csv_path = out_dir / "visible-poses.txt", out_dir / "visible.csv"
    e, f, u = pose
    pf.write_text(f"{fmt(e)} {fmt(f)} {fmt(u)}\n" * 4)
    run([exe, ply, "--offscreen", "--no-hud", "--width", size[0], "--height", size[1], "--pose-file", pf,
         "--csv", csv_path] + list(flags))
    rows = list(csv.DictReader(line for line in csv_path.open() if not line.startswith("#")))
    return int(rows[-1]["visible"])


def prune_frames(out_dir, keep_index):
    for ppm in out_dir.glob("frame_*.ppm"):
        if ppm.name != f"frame_{keep_index:04d}.ppm":
            ppm.unlink()


def compare(imgs, refs):
    ps, off8 = [], []
    for a, b in zip(imgs, refs):
        diff = a.astype(np.int16) - b.astype(np.int16)
        mse = float((diff.astype(np.float64) ** 2).mean())
        ps.append(math.inf if mse == 0 else 10 * math.log10(255.0 ** 2 / mse))
        off8.append(float((np.abs(diff).max(axis=2) > 8).mean()))
    return ps, off8


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--scene", action="append", required=True)
    ap.add_argument("--budget", type=int, default=1000000)
    ap.add_argument("--quantiles", type=float, nargs="+", default=[0.02, 0.05, 0.1])
    ap.add_argument("--splatconv", type=Path, help="make the arms with the C++ rule (select_budget)")
    ap.add_argument("--keep-frames", action="store_true")
    ap.add_argument("--visible-only", action="store_true", help="only the visible counts, no images")
    ap.add_argument("--width", type=int, default=864)
    ap.add_argument("--height", type=int, default=1872)
    ap.add_argument("--csv", required=True)
    args = ap.parse_args()
    exe = args.exe.resolve()
    size = (str(args.width), str(args.height))
    swings, rows = [-25, -12.5, 0, 12.5, 25], []
    centre = {"home": 2, "overview": 1, "own": 2}  # the unswung pose of each set, kept as images
    for scene in args.scene:
        src = (args.work / f"{scene}.clean.ply").resolve()
        header, props, arr = read_ply(src)
        focus, eye, up = home(exe, src, size)
        dist = math.dist(focus, eye)
        sets = {"home": poses_around(focus, eye, up, [1.0, 0.6], swings),
                "overview": poses_around(focus, eye, up, [2.0, 4.0, 8.0], [-25, 0, 25])}
        work = args.work / scene
        refs = {} if args.visible_only else {k: render(exe, src, size, p, work / f"full-{k}") for k, p in sets.items()}
        if not args.keep_frames and not args.visible_only:
            for k in sets:
                prune_frames(work / f"full-{k}", centre[k])
        full_visible = visible(exe, src, size, sets["home"][2], work / "full-visible")
        full_visible_phone = visible(exe, src, size, sets["home"][2], work / "full-visible", PHONE)
        keys = row_keys(arr, props) if args.splatconv else None
        for rule, imp in importances(props, arr, args.quantiles).items():
            n = min(args.budget, arr.shape[0])
            keep = np.sort(np.argpartition(-imp, n - 1)[:n])  # file (Morton) order kept
            ply = work / f"{scene}.{rule}.ply"
            differ = ""
            if args.splatconv:
                q = 1 if rule == "world" else float(rule[4:])
                cpp_arm(args.splatconv.resolve(), src, ply, args.budget, q)
                _, cprops, carr = read_ply(ply)
                cpp_kept = np.isin(keys, row_keys(carr, cprops))
                differ = int(n - np.count_nonzero(cpp_kept[keep]))
            else:
                write_ply(ply, header, arr[keep])
            f2, e2, u2 = home(exe, ply, size)
            own = poses_around(f2, e2, u2, [1.0, 0.6], swings)
            results = {}
            if not args.visible_only:
                results = {k: compare(render(exe, ply, size, p, work / f"{rule}-{k}"), refs[k])
                           for k, p in sets.items()}
                results["own"] = compare(render(exe, ply, size, own, work / f"{rule}-own"),
                                         render(exe, src, size, own, work / f"full-own-{rule}"))
            if not args.keep_frames and not args.visible_only:
                for k in results:
                    prune_frames(work / f"{rule}-{k}", centre[k])
                prune_frames(work / f"full-own-{rule}", centre["own"])
            moved = math.dist(f2, focus) / dist
            row = {"scene": scene, "rule": rule, "source": "cpp" if args.splatconv else "numpy",
                   "cpp_vs_numpy_differ": differ, "input_splats": arr.shape[0], "kept": n,
                   "own_focus_moved": f"{moved:.2f}", "own_distance_ratio": f"{math.dist(f2, e2) / dist:.2f}",
                   "full_home_visible": full_visible,
                   "home_visible": visible(exe, ply, size, sets["home"][2], work / f"{rule}-visible"),
                   "own_visible": visible(exe, ply, size, own[2], work / f"{rule}-own-visible"),
                   "full_home_visible_phone": full_visible_phone,
                   "home_visible_phone": visible(exe, ply, size, sets["home"][2], work / f"{rule}-visible", PHONE),
                   "own_visible_phone": visible(exe, ply, size, own[2], work / f"{rule}-own-visible", PHONE)}
            for k, (ps, off8) in results.items():
                row[f"{k}_psnr_min"] = f"{min(ps):.2f}"
                row[f"{k}_psnr_mean"] = f"{sum(ps) / len(ps):.2f}"
                row[f"{k}_off8_pct"] = f"{100 * sum(off8) / len(off8):.3f}"
                row[f"{k}_psnr_per_pose"] = " ".join(f"{p:.2f}" for p in ps)
            rows.append(row)
            if args.visible_only:
                print(f"{scene:>8} {rule:>9}: visible home {row['home_visible']} / phone {row['home_visible_phone']}, "
                      f"own {row['own_visible']} / phone {row['own_visible_phone']} (full {full_visible} / phone "
                      f"{full_visible_phone}), own focus moved {moved:.2f}", flush=True)
                continue
            print(f"{scene:>8} {rule:>9}: home {row['home_psnr_min']}/{row['home_psnr_mean']}  overview "
                  f"{row['overview_psnr_min']}/{row['overview_psnr_mean']}  own {row['own_psnr_min']}/"
                  f"{row['own_psnr_mean']} dB  own focus moved {moved:.2f}, distance x{row['own_distance_ratio']}"
                  f"  visible home {row['home_visible']} own {row['own_visible']} (full {full_visible})"
                  + (f"  cpp/numpy differ {differ}" if args.splatconv else ""), flush=True)
        with open(args.csv, "w", newline="") as f:
            f.write(f"# budget_ab.py: budget {args.budget}, {args.width}x{args.height}, exact render (32-bit keys, "
                    f"no cull), reference = the uncut cleaned scene; visible counts with the desktop's defaults "
                    f"(32-bit keys, no cull) and the phone's (16-bit keys, cull 0.1 px); desktop RTX"
                    f"{'; visible counts only' if args.visible_only else ''}\n")
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
