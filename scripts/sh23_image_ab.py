#!/usr/bin/env python3
"""Exact SH 3 images with our renderer: what truncation to SH 1 costs at the app's start view
(Phase 11 item 1, docs/sh23-feasibility.md §5). Desktop-only study (CLAUDE.md constraint #1 exception):
the SH 3 coefficients are read here and baked away; nothing of SH 2/3 enters the renderer or a pack.

Why baking is exact. The renderer evaluates a splat's SH once, toward the camera centre
(splat_preprocess.comp: dir = normalize(p - cam_pos)), so a splat's colour depends on the camera
position only. For one pose, each splat's full colour toward that camera, written as an SH 0 DC
colour, renders the SH 3 image of that pose exactly (up to 8-bit colour rounding in the pack).

Pipeline per scene (raw SH 3 PLY, no cleaning, identical splats in every variant):
  sh1      `splatconv pack --sh 1`: today's truncation, direct SH 1 (no palette)
  sh1pal   `splatconv pack --sh 1 --sh1-palette auto`: SH 1 through the import's palette (--palette)
  sh0      `splatconv pack --sh 0`
  poses    the desktop host's home view of the sh1 pack (portrait phone frame), swung about the up
           axis by each --swing, at each --pull, as palette_home_ab.py
  refit_dc, refit_dc1  with --cameras (scenes with a cameras.json): SH 1 packs whose DC (and band 1)
           absorb what bands 2 + 3 add at the training cameras' directions (least squares per splat over
           every camera whose frustum holds it, no occlusion test; band-1 ridge 0.01 per view) - what a
           refit at import could recover without storing SH 2/3
  per pose: sh3    colour = clamp(clamp(0.5 + C0 f_dc) + v1 + v2 + v3) toward the pose's eye, baked
                   into an SH 0 PLY and packed (the DC clamp mirrors the pack's 8-bit DC, so sh3 and
                   sh1 differ by bands 2 and 3 only)
            bake1  the same with band 1 only: must reproduce sh1 (the bake's control)
  with --sh3-palette K (Phase 11 item 2 follow-up, docs/e-means-vs-lloyd.md): SH 3 through a palette,
  trained by tools/palettebench (e-means, 3 epochs, --palette-seed) on the scene's 45 SH 1-3
  coefficients per splat, then baked per pose like sh3:
            sh3pal      one palette of K entries over the whole 45-number vector (one 16-bit index)
            sh3palband  one palette of K entries per band (9, 15, 21 numbers; three indices)
           The palettes are trained in the PLY's own order and frame (RDF; the RUB conversion only
           flips signs, which keeps every distance), so their random draws differ from an import's.
Each variant is compared against sh3 at every pose: PSNR (whole frame), and the share of pixels off
by more than 2 and 8 levels. bake1 is compared against sh1. Renders (PPM) stay in --work for figures.

Usage:
  python scripts/sh23_image_ab.py --exe build/desktop/Release/pocketsplat-desktop.exe \\
      --splatconv build/tools/splatconv/Release/splatconv.exe \\
      --scene museum1=data/raw/museum1.sh3.ply --work bench-out/sh23-image \\
      --csv docs/benchmarks/sh23-image-<hash>-<date>.csv [--palette] [--low-priority]

stdlib + numpy only.
"""
import argparse
import csv
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from palette_home_ab import HOME_RE, RENDER_FLAGS, build_hash, fmt, psnr, read_ppm, rotate, vec  # noqa: E402
from sh_energy import kShC0, low_priority, read_ply_vertices, sh_basis  # noqa: E402


def run(cmd):
    result = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"failed ({result.returncode}): {' '.join(map(str, cmd))[:200]}\n{result.stderr.strip()[-600:]}")
    return result.stdout


def render(exe, pack, size, pose, out):
    return run([exe, pack, "--offscreen", "--width", size[0], "--height", size[1], "--no-hud", "--frames", "2",
                "--screenshot", out] + RENDER_FLAGS + pose)


def home_poses(exe, pack, size, swings, pulls, tmp):
    match = HOME_RE.search(render(exe, pack, size, ["--home-view"], tmp))
    if not match:
        sys.exit("no 'home view:' line in the host's output")
    focus, eye, up = (vec(g) for g in match.groups())
    poses = []
    for pull in pulls:
        offset = [pull * (e - f) for e, f in zip(eye, focus)]
        for swing in swings:
            e = [f + o for f, o in zip(focus, rotate(offset, up, math.radians(swing)))]
            poses.append((f"{swing:g}/{pull:g}", e,
                          ["--look-from", fmt(e), "--look-at", fmt(focus), "--up", fmt(up)]))
    return poses


class Scene:
    """The raw PLY's fields needed for baking, in its own frame (RDF, as 3DGS writes it)."""

    def __init__(self, path: Path):
        data, per_channel = read_ply_vertices(path)
        if per_channel != 15:
            sys.exit(f"{path.name}: needs SH 3 (f_rest x 45)")
        self.n = len(data)
        self.pos = np.stack([np.asarray(data[a], dtype=np.float64) for a in ("x", "y", "z")], axis=1)
        self.dc = np.stack([np.asarray(data[f"f_dc_{i}"], dtype=np.float64) for i in range(3)], axis=1)
        self.rest = np.stack([np.asarray(data[f"f_rest_{i}"], dtype=np.float32) for i in range(45)],
                             axis=1).reshape(-1, 3, 15)  # planar per channel
        self.keep = {name: np.asarray(data[name], dtype=np.float32)
                     for name in ["opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"]}

    def bake(self, eye_rub, bands, out: Path, chunk=1 << 20, rest=None):
        """SH 0 PLY whose DC colour is the splat's colour toward eye (renderer frame, RUB) with `bands`,
        from `rest` ((n, 3, 15) planar per channel) instead of the PLY's coefficients when given."""
        rest = self.rest if rest is None else rest
        eye = np.array([eye_rub[0], -eye_rub[1], -eye_rub[2]])  # RUB -> RDF: negate y and z
        base = np.clip(0.5 + kShC0 * self.dc, 0.0, 1.0)
        colour = base.copy()
        ks = [k for l, r in ((1, range(0, 3)), (2, range(3, 8)), (3, range(8, 15))) if l in bands for k in r]
        for s in range(0, self.n, chunk):
            rel = self.pos[s:s + chunk] - eye
            d = rel / np.linalg.norm(rel, axis=1, keepdims=True)
            y = sh_basis(d)[:, ks]
            colour[s:s + chunk] += np.einsum("nck,nk->nc", rest[s:s + chunk][:, :, ks].astype(np.float64), y)
        colour = np.clip(colour, 0.0, 1.0)
        f_dc = ((colour - 0.5) / kShC0).astype(np.float32)
        names = ["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2"] + list(self.keep)
        rec = np.empty(self.n, dtype=[(nm, "<f4") for nm in names])
        for i, a in enumerate(("x", "y", "z")):
            rec[a] = self.pos[:, i]
        for i in range(3):
            rec[f"f_dc_{i}"] = f_dc[:, i]
        for nm, v in self.keep.items():
            rec[nm] = v
        head = (f"ply\nformat binary_little_endian 1.0\nelement vertex {self.n}\n"
                + "".join(f"property float {nm}\n" for nm in names) + "end_header\n")
        with open(out, "wb") as f:
            f.write(head.encode())
            f.write(rec.tobytes())


SH3_MAGIC = b"PSH3"


def write_sh3(rest, out: Path):
    """palettebench's .sh3: 'PSH3', u32 version 1, count, 45, then 45 floats per splat, coefficient-major
    (c0.rgb c1.rgb ...), from rest (n, 3 channels, 15 coefficients)."""
    cm = np.ascontiguousarray(rest.transpose(0, 2, 1).reshape(len(rest), 45), dtype="<f4")
    with open(out, "wb") as f:
        f.write(SH3_MAGIC + np.array([1, len(rest), 45], dtype="<u4").tobytes())
        f.write(cm.tobytes())


def read_sh3(path: Path):
    raw = np.fromfile(path, dtype="<f4", offset=16)
    return np.ascontiguousarray(raw.reshape(-1, 15, 3).transpose(0, 2, 1))


def sh3_palettes(scene, w: Path, palettebench: Path, k: int, seed: int, threads: int):
    """{'sh3pal': rest, 'sh3palband': rest} snapped to e-means-3 palettes of k entries, cached in w."""
    src = w / "sh3.sh3"
    plan = {"sh3pal": [("123", src)], "sh3palband": [("1", src), ("2", None), ("3", None)]}
    out = {}
    for variant, steps in plan.items():
        final = w / f"{variant}.k{k}.s{seed}.sh3"
        if not final.exists():
            if not src.exists():
                write_sh3(scene.rest, src)
            current = src
            for i, (bands, _) in enumerate(steps):
                target = final if i == len(steps) - 1 else w / f"{variant}.step{i}.sh3"
                rows = run([palettebench, current, "--bands", bands, "--trainer", "emeans", "--k", k, "--epochs", 3,
                            "--seed", seed, "--threads", threads, "--write-snapped", target])
                mse = rows.strip().splitlines()[-1].split(",")[18]
                print(f"  {variant} bands {bands}: palette mse {mse}", flush=True)
                if current != src:
                    current.unlink()
                current = target
        out[variant] = read_sh3(final)
    return out


def refit_coefficients(scene, cams, ridge=0.01, chunk=1 << 19):
    """Per splat, the least-squares change of DC alone and of DC + band 1 that best matches v_2 + v_3
    at the directions of every camera whose frustum holds the splat centre (sh_energy.py's refit,
    fitted on all cameras; band-1 ridge per fitting view). Returns (delta_dc_only (n, 3),
    delta_dc1 (n, 4, 3): row 0 = DC, rows 1-3 = band 1 coefficients in 3DGS order)."""
    n = scene.n
    d_dc = np.zeros((n, 3), np.float32)
    d_dc1 = np.zeros((n, 4, 3), np.float32)
    cam_r = [np.asarray(c["rotation"], dtype=np.float64) for c in cams]
    cam_c = [np.asarray(c["position"], dtype=np.float64) for c in cams]
    for s in range(0, n, chunk):
        pos = scene.pos[s:s + chunk]
        c = scene.rest[s:s + chunk].astype(np.float64)
        m = len(pos)
        gram = np.zeros((m, 4, 4))
        rhs = np.zeros((m, 4, 3))
        views = np.zeros(m)
        for cam, rot, centre in zip(cams, cam_r, cam_c):
            rel = pos - centre
            local = rel @ rot
            z = local[:, 2]
            with np.errstate(divide="ignore", invalid="ignore"):
                inside = ((z > 1e-3) & (np.abs(local[:, 0] / z * cam["fx"]) < cam["width"] / 2)
                          & (np.abs(local[:, 1] / z * cam["fy"]) < cam["height"] / 2))
            if not inside.any():
                continue
            d = rel[inside] / np.linalg.norm(rel[inside], axis=1, keepdims=True)
            y = sh_basis(d)
            t = np.einsum("mck,mk->mc", c[inside][:, :, 3:15], y[:, 3:15])
            phi = np.concatenate([np.full((len(y), 1), kShC0), y[:, 0:3]], axis=1)
            gram[inside] += phi[:, :, None] * phi[:, None, :]
            rhs[inside] += phi[:, :, None] * t[:, None, :]
            views[inside] += 1
        seen = views > 0
        lam = np.zeros((m, 4, 4))
        lam[:, 1:, 1:] = (ridge * views)[:, None, None] * np.eye(3)
        beta = np.linalg.solve(gram + lam + 1e-9 * np.eye(4), rhs)
        beta[~seen] = 0.0
        d_dc1[s:s + chunk] = beta
        d_dc[s:s + chunk] = np.where(seen[:, None], rhs[:, 0, :] / np.maximum(gram[:, 0, 0], 1e-30)[:, None], 0.0)
    return d_dc, d_dc1


def write_sh1_ply(scene, dc, band1, out: Path):
    """SH 1 PLY (planar per channel: f_rest[ch * 3 + k]) from DC (n, 3) and band 1 (n, 3 channels, 3)."""
    names = (["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2"] + [f"f_rest_{i}" for i in range(9)] + list(scene.keep))
    rec = np.empty(scene.n, dtype=[(nm, "<f4") for nm in names])
    for i, a in enumerate(("x", "y", "z")):
        rec[a] = scene.pos[:, i]
    for i in range(3):
        rec[f"f_dc_{i}"] = dc[:, i]
    for ch in range(3):
        for k in range(3):
            rec[f"f_rest_{ch * 3 + k}"] = band1[:, ch, k]
    for nm, v in scene.keep.items():
        rec[nm] = v
    head = (f"ply\nformat binary_little_endian 1.0\nelement vertex {scene.n}\n"
            + "".join(f"property float {nm}\n" for nm in names) + "end_header\n")
    with open(out, "wb") as f:
        f.write(head.encode())
        f.write(rec.tobytes())


def compare(img, ref):
    diff = np.abs(img.astype(np.int16) - ref.astype(np.int16)).max(axis=2)
    return psnr(img, ref), 100.0 * float((diff > 2).mean()), 100.0 * float((diff > 8).mean())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", required=True, type=Path)
    ap.add_argument("--splatconv", required=True, type=Path)
    ap.add_argument("--scene", action="append", required=True, help="name=raw SH 3 PLY")
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--csv", required=True, type=Path)
    ap.add_argument("--palette", action="store_true", help="also the import's SH 1 palette (auto size)")
    ap.add_argument("--cameras", type=Path, default=None,
                    help="directory of <scene>.json (3DGS cameras.json): also refit_dc / refit_dc1 SH 1 packs "
                         "(DC, or DC + band 1 at ridge 0.01, fitted to bands 2 + 3 at the training cameras)")
    ap.add_argument("--sh3-palette", type=int, default=0,
                    help="also SH 3 through palettes of this many entries (sh3pal, sh3palband; needs --palettebench)")
    ap.add_argument("--palettebench", type=Path, default=None)
    ap.add_argument("--palette-seed", type=int, default=1)
    ap.add_argument("--palette-threads", type=int, default=4)
    ap.add_argument("--swing", type=float, nargs="+", default=[-25, -12.5, 0, 12.5, 25])
    ap.add_argument("--pull", type=float, nargs="+", default=[1.0, 0.6])
    ap.add_argument("--width", type=int, default=864)
    ap.add_argument("--height", type=int, default=1872)
    ap.add_argument("--low-priority", action="store_true")
    args = ap.parse_args()
    if args.low_priority:
        low_priority()
    exe, conv = args.exe.resolve(), args.splatconv.resolve()
    size = (args.width, args.height)
    build = build_hash()
    args.work.mkdir(parents=True, exist_ok=True)
    rows = []
    for spec in args.scene:
        name, src = spec.split("=", 1)
        src = Path(src).resolve()
        w = (args.work / name).resolve()
        w.mkdir(exist_ok=True)
        packs = {"sh1": w / "sh1.pspk", "sh0": w / "sh0.pspk"}
        if args.palette:
            packs["sh1pal"] = w / "sh1pal.pspk"
        for variant, pack in packs.items():
            if not pack.exists():
                extra = {"sh1": ["--sh", "1"], "sh0": ["--sh", "0"],
                         "sh1pal": ["--sh", "1", "--sh1-palette", "auto"]}[variant]
                run([conv, "pack", src, pack] + extra)
        poses = home_poses(exe, packs["sh1"], size, args.swing, args.pull, w / "home.ppm")
        scene = Scene(src)
        cams_json = args.cameras / f"{name}.json" if args.cameras else None
        if cams_json is not None and cams_json.exists():
            refit = {"refit_dc": w / "refit_dc.pspk", "refit_dc1": w / "refit_dc1.pspk"}
            if not all(p.exists() for p in refit.values()):
                d_dc, d_dc1 = refit_coefficients(scene, json.loads(cams_json.read_text(encoding="utf-8")))
                band1 = scene.rest[:, :, 0:3]
                for variant, dc, b1 in (("refit_dc", scene.dc + d_dc, band1),
                                        ("refit_dc1", scene.dc + d_dc1[:, 0, :],
                                         band1 + d_dc1[:, 1:4, :].transpose(0, 2, 1))):
                    ply = w / f"{variant}.ply"
                    write_sh1_ply(scene, dc, b1, ply)
                    run([conv, "pack", ply, refit[variant], "--sh", "1"])
                    ply.unlink()
            packs.update(refit)
        snapped = {}
        if args.sh3_palette:
            snapped = sh3_palettes(scene, w, args.palettebench.resolve(), args.sh3_palette, args.palette_seed,
                                   args.palette_threads)
        print(f"{name}: {scene.n} splats, {len(poses)} poses", flush=True)
        per = {}
        for p, (label, eye, pose) in enumerate(poses):
            shots = {}
            for variant, pack in packs.items():
                out = w / f"{variant}.p{p}.ppm"
                render(exe, pack, size, pose, out)
                shots[variant] = read_ppm(out)
            baked = [("sh3", (1, 2, 3), None), ("bake1", (1,), None)]
            baked += [(v, (1, 2, 3), rest) for v, rest in snapped.items()]
            for variant, bands, rest in baked:
                ply, pack, out = w / f"{variant}.p{p}.ply", w / f"{variant}.p{p}.pspk", w / f"{variant}.p{p}.ppm"
                scene.bake(eye, bands, ply, rest=rest)
                run([conv, "pack", ply, pack, "--sh", "0"])
                render(exe, pack, size, pose, out)
                shots[variant] = read_ppm(out)
                ply.unlink()
                pack.unlink()
            for variant in [v for v in shots if v not in ("sh3", "bake1")]:
                per.setdefault(variant, []).append(compare(shots[variant], shots["sh3"]))
            per.setdefault("bake1_vs_sh1", []).append(compare(shots["bake1"], shots["sh1"]))
            print(f"  pose {label}: " + ", ".join(f"{v} {per[v][-1][0]:.2f} dB" for v in per), flush=True)
        for variant, scores in per.items():
            ps = [s[0] for s in scores]
            rows.append({"build": build, "scene": name, "splats": scene.n,
                         "variant": variant, "reference": "sh1" if variant == "bake1_vs_sh1" else "sh3",
                         "psnr_min_db": f"{min(ps):.2f}", "psnr_mean_db": f"{sum(ps) / len(ps):.2f}",
                         "psnr_per_pose_db": " ".join(f"{x:.2f}" for x in ps),
                         "px_over2_pct_mean": f"{sum(s[1] for s in scores) / len(scores):.2f}",
                         "px_over8_pct_mean": f"{sum(s[2] for s in scores) / len(scores):.2f}",
                         "poses": " ".join(label for label, _, _ in poses),
                         "resolution": f"{size[0]}x{size[1]}", "render_flags": " ".join(RENDER_FLAGS)})
        with open(args.csv, "w", newline="") as f:  # after every scene
            wr = csv.DictWriter(f, fieldnames=list(rows[0]))
            wr.writeheader()
            wr.writerows(rows)
        (w / "poses.json").write_text(json.dumps([{"label": l, "eye": e, "args": a} for l, e, a in poses]))
    print(f"csv written: {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
