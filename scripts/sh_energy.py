#!/usr/bin/env python3
"""Per-band SH colour energy of splat scenes (Phase 11 item 1, docs/sh23-feasibility.md).

Desktop-only feasibility study under CLAUDE.md constraint #1's exception (owner, 2026-11-24): it
reads SH 2/3 coefficients from raw PLY files; nothing of it enters the renderer, the pack format,
the app or a default.

What it measures. A splat's colour seen from direction d is 0.5 + C0 f_dc + sum over bands l >= 1
of v_l(d), v_l(d) = sum_m c_lm Y_lm(d), with the real orthonormal SH basis (3DGS conventions). By
Parseval, the mean of v_l(d)^2 over all directions is sum_m c_lm^2 / (4 pi). Per splat and band,
per colour channel (the three channels averaged):

    e_l = sum_{m, channel} c_lm^2 / (4 pi * 3)       [colour units^2, colour in [0, 1]]

and the scene's band energy E_l = the mean of e_l over splats, unweighted and weighted by opacity
(alpha = sigmoid(logit)). Dropping band l from every splat changes each splat's colour by an RMS
of sqrt(e_l) over directions. The script reports E_l as RMS in 8-bit levels (255 sqrt(E_l)), the
share of the view-dependent energy in bands 2 and 3, a "colour PSNR" of dropping bands
(10 log10(1 / E), peak 1: a splat-colour measure, NOT image PSNR - docs/sh23-feasibility.md
calibrates it against measured image PSNR), per-splat RMS percentiles of bands 2+3, and the share
of splats whose band 2 or 3 is exactly zero (untrained or quantized away).

Modes:
  python scripts/sh_energy.py --csv out.csv [--scenes a b ...]
        every SH >= 1 PLY entry of data/manifest.json (scene names only in the CSV, never paths;
        entries flagged internal in manifest.local.json are never read)
  python scripts/sh_energy.py --file name=path.ply [...] --csv out.csv
        explicit files (calibration on derived SH 1 PLYs)
  python scripts/sh_energy.py --cameras data/raw/public/cameras --csv out.csv
        energy at the directions the capture saw (scenes with a cameras.json; a seeded sample of
        --sample splats, frustum test without occlusion)
  python scripts/sh_energy.py --selftest
        Parseval check of the formula on random coefficients against sampled directions, and the
        PLY f_rest index layout

PLY reading: binary little-endian, header parsed by property name (float/double/uchar/... any
order), the vertex element memory-mapped and processed in chunks, float64 accumulation, splats
with any non-finite f_rest/opacity skipped (counted). The PLY f_rest layout is planar per
channel: f_rest[ch * K + k], K = (deg+1)^2 - 1, k = 0..2 band 1, 3..7 band 2, 8..14 band 3.
--low-priority runs at idle priority (shared laptop).

stdlib + numpy only.
"""
import argparse
import csv
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
PLY_TYPES = {"char": "i1", "uchar": "u1", "int8": "i1", "uint8": "u1", "short": "<i2", "ushort": "<u2",
             "int16": "<i2", "uint16": "<u2", "int": "<i4", "uint": "<u4", "int32": "<i4",
             "uint32": "<u4", "float": "<f4", "float32": "<f4", "double": "<f8", "float64": "<f8"}
BANDS = {1: range(0, 3), 2: range(3, 8), 3: range(8, 15)}
PERCENTILES = (50, 90, 99)
FOUR_PI = 4.0 * math.pi
kShC0 = 0.28209479177387814  # Y_0^0 (splatcore kShC0)


def low_priority():
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x40)
    else:
        os.nice(19)


def read_ply_vertices(path: Path):
    """(memmap structured array of the vertex element, f_rest coefficients per channel)."""
    with open(path, "rb") as f:
        head = b""
        while not head.endswith(b"end_header\n"):
            line = f.readline()
            if not line:
                raise ValueError(f"{path.name}: no end_header")
            head += line
        offset = f.tell()
    lines = head.decode("latin1").splitlines()
    if "format binary_little_endian 1.0" not in lines:
        raise ValueError(f"{path.name}: only binary_little_endian PLY is supported")
    count, fields, in_vertex = None, [], False
    for line in lines:
        parts = line.split()
        if parts[:1] == ["element"]:
            if in_vertex:
                break  # the vertex element must come first; later elements are ignored
            in_vertex = parts[1] == "vertex"
            if not in_vertex:
                raise ValueError(f"{path.name}: first element is not vertex")
            count = int(parts[2])
        elif parts[:1] == ["property"] and in_vertex:
            if parts[1] == "list":
                raise ValueError(f"{path.name}: list property in the vertex element")
            fields.append((parts[2], PLY_TYPES[parts[1]]))
    data = np.memmap(path, dtype=np.dtype(fields), mode="r", offset=offset, shape=(count,))
    rest = sum(1 for name, _ in fields if name.startswith("f_rest_"))
    if rest % 3:
        raise ValueError(f"{path.name}: {rest} f_rest properties is not a multiple of 3")
    return data, rest // 3


def scene_energy(path: Path, chunk: int = 1 << 20) -> dict:
    data, per_channel = read_ply_vertices(path)
    degree = {0: 0, 3: 1, 8: 2, 15: 3}[per_channel]
    bands = [l for l in (1, 2, 3) if l <= degree]
    n = len(data)
    sums_u = {l: 0.0 for l in bands}  # sum over splats of e_l
    sums_w = {l: 0.0 for l in bands}  # sum over splats of alpha * e_l
    w_total, used, skipped = 0.0, 0, 0
    zero = {l: 0 for l in bands}
    e23_all = []  # per-splat sqrt(e_2 + e_3) in 8-bit levels, subsampled for percentiles
    rng = np.random.default_rng(1)
    for s in range(0, n, chunk):
        block = data[s:s + chunk]
        logit = np.asarray(block["opacity"], dtype=np.float64)
        coef = np.stack([np.asarray(block[f"f_rest_{i}"], dtype=np.float64)
                         for i in range(3 * per_channel)], axis=1) if per_channel else None
        ok = np.isfinite(logit)
        if coef is not None:
            ok &= np.isfinite(coef).all(axis=1)
        skipped += int((~ok).sum())
        logit = logit[ok]
        alpha = 1.0 / (1.0 + np.exp(-np.clip(logit, -60, 60)))
        w_total += float(alpha.sum())
        used += int(ok.sum())
        if coef is None:
            continue
        coef = coef[ok]
        e = {}
        for l in bands:
            idx = [ch * per_channel + k for ch in range(3) for k in BANDS[l]]
            sq = np.square(coef[:, idx])
            e[l] = sq.sum(axis=1) / (FOUR_PI * 3.0)
            zero[l] += int((sq.sum(axis=1) == 0.0).sum())
            sums_u[l] += float(e[l].sum())
            sums_w[l] += float((alpha * e[l]).sum())
        if degree >= 2:
            e23 = e[2] + (e[3] if 3 in e else 0.0)
            take = min(len(e23), max(1, 200_000 * len(e23) // max(n, 1)))
            pick = rng.choice(len(e23), size=take, replace=False)
            e23_all.append(255.0 * np.sqrt(e23[pick]))
    row = {"splats": n, "skipped_nonfinite": skipped, "sh_degree": degree,
           "mean_alpha": w_total / max(used, 1)}
    for l in bands:
        for tag, total, norm in (("u", sums_u, used), ("w", sums_w, w_total)):
            row[f"E{l}_{tag}"] = total[l] / max(norm, 1e-30)
        row[f"zero_band{l}_pct"] = 100.0 * zero[l] / max(used, 1)
    for tag in ("u", "w"):
        e = {l: row[f"E{l}_{tag}"] for l in bands}
        for l in bands:
            row[f"rms{l}_{tag}_levels"] = 255.0 * math.sqrt(e[l])
        view = sum(e.values())
        if degree >= 2:
            high = e[2] + e.get(3, 0.0)
            row[f"share23_{tag}_pct"] = 100.0 * high / view if view > 0 else 0.0
            row[f"cpsnr_drop23_{tag}_db"] = 10 * math.log10(1.0 / high) if high > 0 else float("inf")
            row[f"cpsnr_drop123_{tag}_db"] = 10 * math.log10(1.0 / view) if view > 0 else float("inf")
        if 1 in e:
            row[f"cpsnr_drop1_{tag}_db"] = 10 * math.log10(1.0 / e[1]) if e[1] > 0 else float("inf")
    if e23_all:
        levels = np.concatenate(e23_all)
        for p in PERCENTILES:
            row[f"rms23_p{p}_levels"] = float(np.percentile(levels, p))
        row["rms23_over_2levels_pct"] = 100.0 * float((levels > 2.0).mean())
        row["rms23_over_8levels_pct"] = 100.0 * float((levels > 8.0).mean())
    return row


# --- self-test: Parseval with the 3DGS real SH basis (constants from the SH definition) ---------------
def sh_basis(d: np.ndarray) -> np.ndarray:
    """Real orthonormal SH Y_lm for l = 1..3 at unit directions d (n, 3) -> (n, 15), 3DGS order."""
    x, y, z = d[:, 0], d[:, 1], d[:, 2]
    c1 = 0.4886025119029199
    c2 = [1.0925484305920792, -1.0925484305920792, 0.31539156525252005, -1.0925484305920792,
          0.5462742152960396]
    c3 = [-0.5900435899266435, 2.890611442640554, -0.4570457994644658, 0.3731763325901154,
          -0.4570457994644658, 1.445305721320277, -0.5900435899266435]
    xx, yy, zz = x * x, y * y, z * z
    return np.stack([
        -c1 * y, c1 * z, -c1 * x,
        c2[0] * x * y, c2[1] * y * z, c2[2] * (2 * zz - xx - yy), c2[3] * x * z, c2[4] * (xx - yy),
        c3[0] * y * (3 * xx - yy), c3[1] * x * y * z, c3[2] * y * (4 * zz - xx - yy),
        c3[3] * z * (2 * zz - 3 * xx - 3 * yy), c3[4] * x * (4 * zz - xx - yy),
        c3[5] * z * (xx - yy), c3[6] * x * (xx - 3 * yy)], axis=1)


def selftest(tmp: Path) -> int:
    rng = np.random.default_rng(7)
    d = rng.normal(size=(2_000_000, 3))
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    y = sh_basis(d)
    coef = rng.normal(size=(15,))
    worst = 0.0
    for l, ks in BANDS.items():
        v = y[:, list(ks)] @ coef[list(ks)]
        sampled = float(np.mean(v * v))
        formula = float(np.sum(coef[list(ks)] ** 2) / FOUR_PI)
        worst = max(worst, abs(sampled / formula - 1.0))
        print(f"band {l}: sampled mean v^2 {sampled:.6f}, sum c^2 / 4pi {formula:.6f}")
    # Orthogonality across bands: the mean of the cross term vanishes.
    cross = float(np.mean((y[:, :3] @ coef[:3]) * (y[:, 3:8] @ coef[3:8])))
    print(f"band 1 x band 2 cross term {cross:.2e}")
    # PLY layout: write a 2-splat degree-3 PLY with f_rest[ch*15+k] = 100 ch + k and read it back.
    names = (["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2"] + [f"f_rest_{i}" for i in range(45)] +
             ["opacity"])
    rows = np.zeros((2, len(names)), dtype="<f4")
    for ch in range(3):
        for k in range(15):
            rows[:, 6 + ch * 15 + k] = 0.001 * (100 * ch + k)
    rows[:, -1] = [0.0, 50.0]
    path = tmp / "sh_energy_selftest.ply"
    head = "ply\nformat binary_little_endian 1.0\nelement vertex 2\n" + "".join(
        f"property float {n}\n" for n in names) + "end_header\n"
    path.write_bytes(head.encode() + rows.tobytes())
    row = scene_energy(path)
    path.unlink()
    expect = {}
    for l, ks in BANDS.items():
        expect[l] = sum((0.001 * (100 * ch + k)) ** 2 for ch in range(3) for k in ks) / (FOUR_PI * 3)
    ok_layout = all(abs(row[f"E{l}_u"] / expect[l] - 1) < 1e-5 for l in BANDS)
    print(f"PLY layout read-back: {'ok' if ok_layout else 'WRONG'}; mean alpha {row['mean_alpha']:.3f} (0.75)")
    # Basis constants against the real-SH definition with the Condon-Shortley phase (band 1 as the
    # renderer: kShC1 * (-c0 y + c1 z - c2 x)); the function order matches coords.cpp kRestParity.
    pi = math.pi
    want = [math.sqrt(3 / (4 * pi)),
            math.sqrt(15 / (4 * pi)), math.sqrt(5 / (16 * pi)), math.sqrt(15 / (16 * pi)),
            math.sqrt(35 / (32 * pi)), math.sqrt(105 / (4 * pi)), math.sqrt(21 / (32 * pi)),
            math.sqrt(7 / (16 * pi)), math.sqrt(105 / (16 * pi))]
    probe = np.array([[0.3, -0.5, 0.81]])
    probe /= np.linalg.norm(probe)
    x, y_, z = probe[0]
    xx, yy, zz = x * x, y_ * y_, z * z
    ref = np.array([
        -want[0] * y_, want[0] * z, -want[0] * x,
        want[1] * x * y_, -want[1] * y_ * z, want[2] * (2 * zz - xx - yy), -want[1] * x * z,
        want[3] * (xx - yy),
        -want[4] * y_ * (3 * xx - yy), want[5] * x * y_ * z, -want[6] * y_ * (4 * zz - xx - yy),
        want[7] * z * (2 * zz - 3 * xx - 3 * yy), -want[6] * x * (4 * zz - xx - yy),
        want[8] * z * (xx - yy), -want[4] * x * (xx - 3 * yy)])
    ok_basis = bool(np.allclose(sh_basis(probe)[0], ref, rtol=1e-9, atol=1e-12))
    print(f"basis constants and signs (Condon-Shortley): {'ok' if ok_basis else 'WRONG'}")
    passed = ok_basis and worst < 2e-3 and abs(cross) < 2e-3 and ok_layout and abs(row["mean_alpha"] - 0.75) < 1e-6
    print("SELFTEST", "PASS" if passed else "FAIL")
    return 0 if passed else 1


def observed_energy(path: Path, cameras_json: Path, sample: int = 200_000, seed: int = 1,
                    ridge: float = 0.0) -> dict:
    """Band energy at the directions the capture saw: for `sample` splats (uniform, seeded), the mean
    over every camera whose frustum holds the splat centre (no occlusion test) of v_l(d)^2 and of
    (v_2 + v_3)(d)^2, d = normalize(splat - camera centre) (3DGS's view direction, PLY frame).
    The cross terms between bands do not vanish over a few directions, so "drop bands 2 and 3" is
    evaluated directly, not as E_2 + E_3.

    Refit estimate: per splat, the least-squares change of DC + band 1 (and of DC alone) that best
    matches (v_2 + v_3) at the directions of the even-numbered cameras, scored on the odd-numbered
    ones (held out: a 4-parameter fit on m views otherwise absorbs ~4/m of a noise-like target), and
    over the whole sphere, where the correction itself adds error (orbits outside the capture)."""
    data, per_channel = read_ply_vertices(path)
    if per_channel != 15:
        raise ValueError(f"{path.name}: observed energy needs SH 3")
    cams = json.loads(cameras_json.read_text(encoding="utf-8"))
    rng = np.random.default_rng(seed)
    idx = np.sort(rng.choice(len(data), size=min(sample, len(data)), replace=False))
    block = data[idx]
    pos = np.stack([np.asarray(block[a], dtype=np.float64) for a in ("x", "y", "z")], axis=1)
    coef = np.stack([np.asarray(block[f"f_rest_{i}"], dtype=np.float64) for i in range(45)], axis=1)
    logit = np.asarray(block["opacity"], dtype=np.float64)
    ok = np.isfinite(pos).all(axis=1) & np.isfinite(coef).all(axis=1) & np.isfinite(logit)
    pos, coef, logit = pos[ok], coef[ok], logit[ok]
    alpha = 1.0 / (1.0 + np.exp(-np.clip(logit, -60, 60)))
    c = coef.reshape(-1, 3, 15)  # (splat, channel, k): planar per channel in the PLY
    n = len(pos)

    def views():
        """(camera index, splat mask, SH basis at the splat directions) for every camera."""
        for j, cam in enumerate(cams):
            rot = np.asarray(cam["rotation"], dtype=np.float64)  # camera-to-world, columns = RDF axes
            rel = pos - np.asarray(cam["position"], dtype=np.float64)
            local = rel @ rot  # world -> camera: R^T (x - C)
            z = local[:, 2]
            with np.errstate(divide="ignore", invalid="ignore"):
                inside = ((z > 1e-3) & (np.abs(local[:, 0] / z * cam["fx"]) < cam["width"] / 2)
                          & (np.abs(local[:, 1] / z * cam["fy"]) < cam["height"] / 2))
            if inside.any():
                d = rel[inside] / np.linalg.norm(rel[inside], axis=1, keepdims=True)
                yield j, inside, sh_basis(d)

    def bands_at(inside, y):
        ci = c[inside]
        return {l: np.einsum("mck,mk->mc", ci[:, :, list(ks)], y[:, list(ks)]) for l, ks in BANDS.items()}

    # Pass 1: energies over all observing cameras; refit normal equations on the even cameras only.
    acc = {key: np.zeros(n) for key in ("v1", "v2", "v3", "v23")}
    seen = np.zeros(n)
    fit_n = np.zeros(n)
    gram = np.zeros((n, 4, 4))
    rhs = np.zeros((n, 4, 3))
    for j, inside, y in views():
        v = bands_at(inside, y)
        t = v[2] + v[3]
        for l in (1, 2, 3):
            acc[f"v{l}"][inside] += np.mean(v[l] ** 2, axis=1)
        acc["v23"][inside] += np.mean(t ** 2, axis=1)
        seen[inside] += 1
        if j % 2 == 0:
            phi = np.concatenate([np.full((len(y), 1), kShC0), y[:, 0:3]], axis=1)  # DC + band 1
            gram[inside] += phi[:, :, None] * phi[:, None, :]
            rhs[inside] += phi[:, :, None] * t[:, None, :]
            fit_n[inside] += 1
    # Least-squares coefficient changes from the even cameras: DC + band 1 (ridge 1e-9) and DC only.
    # ridge: per fitting view, added to the band 1 diagonal (Y_1 ~ 0.28 RMS per view, so 0.01 is mild,
    # 0.1 strong); bounds the slopes a narrow cone of views cannot pin down.
    lam = np.zeros((n, 4, 4))
    lam[:, 1:, 1:] = (ridge * fit_n)[:, None, None] * np.eye(3)
    beta = np.linalg.solve(gram + lam + 1e-9 * np.eye(4), rhs)  # (n, 4, 3)
    beta_dc = rhs[:, 0, :] / np.maximum(gram[:, 0, 0], 1e-30)[:, None]  # (n, 3)
    # Pass 2: score truncation and both refits on the odd cameras (held out).
    held = {key: np.zeros(n) for key in ("trunc", "refit", "refit_dc")}
    held_n = np.zeros(n)
    for j, inside, y in views():
        if j % 2 == 0:
            continue
        v = bands_at(inside, y)
        t = v[2] + v[3]
        phi = np.concatenate([np.full((len(y), 1), kShC0), y[:, 0:3]], axis=1)
        held["trunc"][inside] += np.mean(t ** 2, axis=1)
        held["refit"][inside] += np.mean((t - np.einsum("mk,mkc->mc", phi, beta[inside])) ** 2, axis=1)
        held["refit_dc"][inside] += np.mean((t - kShC0 * beta_dc[inside]) ** 2, axis=1)
        held_n[inside] += 1

    obs = seen > 0
    w = alpha[obs]
    row = {"sample": int(n), "observed_pct": 100.0 * float(obs.mean()),
           "views_per_splat_median": float(np.median(seen[obs])) if obs.any() else 0.0}

    def put(name, per_splat, mask):
        for tag, weights in (("u", None), ("w", alpha)):
            e = float(np.average(per_splat[mask], weights=None if weights is None else weights[mask]))
            row[f"{name}_{tag}_levels"] = 255.0 * math.sqrt(e)

    for key in acc:
        put(f"obs_{key}", np.where(obs, acc[key] / np.maximum(seen, 1), 0.0), obs)
    # Held-out scores: splats with >= 2 fitting views and >= 2 held-out views (the rest are reported
    # as a share); "_ge8" restricts to >= 8 fitting views.
    scored = (fit_n >= 2) & (held_n >= 2)
    ge8 = scored & (fit_n >= 8)
    row["scored_pct"] = 100.0 * float(scored[obs].mean())
    row["scored_ge8_pct"] = 100.0 * float(ge8[obs].mean())
    for key in held:
        per_splat = held[key] / np.maximum(held_n, 1)
        put(f"held_{key}", per_splat, scored)
        if ge8.any():
            put(f"held_ge8_{key}", per_splat, ge8)
    # Whole sphere (Parseval; Y_0^0 = C0 is orthonormal like the rest): truncation error E_23, refit
    # error E_23 + |delta coefficients|^2 / (4 pi), per channel.
    e23_full = np.sum(np.square(c[:, :, 3:15]), axis=(1, 2)) / (FOUR_PI * 3.0)
    put("full_trunc", e23_full, scored)
    put("full_refit", e23_full + np.sum(np.square(beta), axis=(1, 2)) / (FOUR_PI * 3.0), scored)
    put("full_refit_dc", e23_full + np.sum(np.square(beta_dc), axis=1) / (FOUR_PI * 3.0), scored)
    for l, ks in BANDS.items():
        e_full = np.sum(np.square(c[:, :, list(ks)]), axis=(1, 2)) / (FOUR_PI * 3.0)
        put(f"full_v{l}", e_full, obs)
    return row


def manifest_scenes(names):
    entries = json.loads((REPO / "data/manifest.json").read_text(encoding="utf-8"))
    out = []
    for e in entries:
        if e.get("sh_degree", 0) < 1 or not e.get("file", "").endswith(".ply"):
            continue
        if names and e["name"] not in names:
            continue
        out.append((e["name"], REPO / "data" / e["file"]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--csv", type=Path)
    ap.add_argument("--scenes", nargs="*", default=[])
    ap.add_argument("--file", nargs="*", default=[], help="name=path.ply (instead of the manifest)")
    ap.add_argument("--build", default="", help="build hash for the CSV")
    ap.add_argument("--cameras", type=Path, default=None,
                    help="directory of <scene>.json (3DGS cameras.json): energy at observed directions")
    ap.add_argument("--sample", type=int, default=200_000, help="splats per scene for --cameras")
    ap.add_argument("--ridge", type=float, nargs="*", default=[0.0],
                    help="--cameras: band 1 ridge per fitting view; several values = one CSV row each")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--low-priority", action="store_true")
    args = ap.parse_args()
    if args.low_priority:
        low_priority()
    if args.selftest:
        return selftest(Path(os.environ.get("TEMP", "/tmp")))
    scenes = ([(s.split("=", 1)[0], Path(s.split("=", 1)[1])) for s in args.file] if args.file
              else manifest_scenes(set(args.scenes)))
    rows = []
    for name, path in scenes:
        if not path.exists():
            print(f"{name}: missing, skipped", file=sys.stderr)
            continue
        if args.cameras is not None:
            cams = args.cameras / f"{name}.json"
            if not cams.exists():
                continue
            for ridge in args.ridge[:-1]:
                rows.append({"build": args.build, "scene": name, "ridge": ridge,
                             **observed_energy(path, cams, args.sample, ridge=ridge)})
                print(f"{name} ridge {ridge}: " + ", ".join(f"{k} {v:.4g}" for k, v in rows[-1].items()
                      if k.startswith(("held", "full_trunc", "full_refit")) and k.endswith("_w_levels")))
            row = {"build": args.build, "scene": name, "ridge": args.ridge[-1],
                   **observed_energy(path, cams, args.sample, ridge=args.ridge[-1])}
        else:
            row = {"build": args.build, "scene": name, **scene_energy(path)}
        rows.append(row)
        print(f"{name}: {row.get('splats', row.get('sample'))} splats, SH {row.get('sh_degree', 3)}, "
              + ", ".join(f"{k} {v:.4g}" for k, v in row.items()
                          if k.startswith(("rms", "share23", "cpsnr", "obs", "held", "full", "observed", "views", "scored"))
                          and isinstance(v, float)), flush=True)
    if args.csv and rows:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            for r in rows:
                w.writerow({k: (f"{v:.6g}" if isinstance(v, float) else v) for k, v in r.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
