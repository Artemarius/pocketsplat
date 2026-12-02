#!/usr/bin/env python3
"""Cross-vendor matrix (Phase 12): one row per conformance-probe report.

A probe run (pocketsplat-probe on a desktop, or the app's ProbeActivity on a phone - adb, Samsung
Remote Test Lab, Firebase Test Lab's Game Loop) leaves report.json plus one PNG per render. This
script renders the reference on this machine's GPU at exactly the poses the device reported
(pocketsplat-probe --pose, so a home view estimated differently cannot skew the comparison),
computes PSNR of every device image against it, and appends one row to the matrix CSV.

PSNR is reported, not judged: no cross-GPU threshold exists until enough devices set one
(PROJECT.md Phase 12). The verdict columns are the device's own checks (exact sort, chiral gate).

Usage:
  python scripts/probe_matrix.py --report-dir <dir with report.json + PNGs> \
      --exe build/render/Release/pocketsplat-probe.exe --scene data/raw/hornedlizard.spz \
      --workdir <scratch dir> [--csv docs/benchmarks/xvendor-matrix.csv] [--source lab name]
"""
import argparse
import csv
import datetime
import hashlib
import json
import math
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import numpy as np

COLUMNS = [
    "date", "source", "host", "gpu", "vendor_id", "driver", "api", "subgroup_default", "subgroup_min",
    "subgroup_max", "size_control", "subgroup_linear", "sort_ballot_direct", "sort_mask_direct",
    "sort_ballot_staged", "sort_forced_subgroup", "chiral_correlation", "psnr_chiral", "psnr_overlap_k32", "psnr_overlap_k16",
    "psnr_scene_k32", "psnr_scene_k16", "k16_vs_k32_overlap", "k16_vs_k32_scene", "visible_scene",
    "reference_gpu", "packs_match_reference", "validation_messages", "all_passed",
]


def read_png(path: Path) -> np.ndarray:
    """RGB8 PNG without interlacing (the probe writes filter 0 only; other filters are decoded)."""
    data = path.read_bytes()
    pos, idat, width, height, color_type = 8, b"", 0, 0, 2
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, color_type = struct.unpack(">IIBB", body[:10])
            if depth != 8 or color_type not in (2, 6):
                raise ValueError(f"{path}: only 8-bit RGB/RGBA PNGs are supported")
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    channels = 3 if color_type == 2 else 4
    stride = width * channels
    raw = np.frombuffer(zlib.decompress(idat), np.uint8).reshape(height, stride + 1)
    out = np.zeros((height, stride), np.int32)
    for y in range(height):
        filt, line = raw[y, 0], raw[y, 1:].astype(np.int32)
        prev = out[y - 1] if y > 0 else np.zeros(stride, np.int32)
        if filt == 0:
            out[y] = line
        elif filt == 2:
            out[y] = (line + prev) & 0xFF
        else:  # sub / average / paeth: per-pixel loop (never produced by the probe)
            row = np.zeros(stride, np.int32)
            for x in range(stride):
                a = row[x - channels] if x >= channels else 0
                b, c = prev[x], (prev[x - channels] if x >= channels else 0)
                if filt == 1:
                    pred = a
                elif filt == 3:
                    pred = (a + b) // 2
                else:
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                row[x] = (line[x] + pred) & 0xFF
            out[y] = row
    return out.reshape(height, width, channels)[:, :, :3].astype(np.uint8)


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return float("nan")
    mse = float(((a.astype(np.float64) - b.astype(np.float64)) ** 2).mean())
    return 99.0 if mse == 0.0 else 10.0 * math.log10(255.0 ** 2 / mse)


def variant_verdict(variant: dict) -> str:
    if variant["init_error"]:
        return "refused: " + variant["init_error"]
    failed = [c for c in variant["checks"] if not c["passed"]]
    if not failed:
        return f"pass ({len(variant['checks'])} sizes)"
    first = failed[0]
    return (f"FAIL {len(failed)}/{len(variant['checks'])} (n={first['n']} bits={first['key_bits']}: "
            f"{first['wrong']} wrong, {first['missing']} missing)")


def sort_verdict(report: dict, ranking: str, scatter: str) -> str:
    for variant in report.get("sort", []):
        if (variant["ranking"] == ranking and variant["scatter"] == scatter
                and variant.get("forced_subgroup", 0) == 0):
            return variant_verdict(variant)
    return "not run"


def forced_verdicts(report: dict) -> str:
    """The renderer's variant with the downsweep's subgroup size forced, e.g. '64: pass; 128: pass'."""
    parts = [f"{v['forced_subgroup']}: {variant_verdict(v)}" for v in report.get("sort", [])
             if v.get("forced_subgroup", 0)]
    return "; ".join(parts) if parts else "none (no size control or one size)"


def packs_match(report: dict, ref_report: dict) -> str:
    """Which pack arrays differ from the reference's, per scene. color (alpha) and chunks (cull
    bounds) go through std::exp, which C libraries round differently in the last bit; positions,
    scale_rot and sh1 must match everywhere."""
    mine = {r["name"].split("-k")[0]: r.get("pack_fnv") for r in report.get("renders", [])}
    ref = {r["name"].split("-k")[0]: r.get("pack_fnv") for r in ref_report.get("renders", [])}
    parts = []
    for scene, hashes in mine.items():
        other = ref.get(scene)
        if not isinstance(hashes, dict) or not isinstance(other, dict):
            continue
        differ = [k for k in hashes if hashes[k] != other.get(k)]
        parts.append(f"{scene}: " + ("same" if not differ else "differ " + "+".join(differ)))
    return "; ".join(parts) if parts else "unknown"


def render_by_name(report: dict) -> dict:
    return {r["name"]: r for r in report.get("renders", [])}


def reference_dir(args, report: dict) -> Path:
    """The reference run for this report's scene pose (cached by pose)."""
    scene = render_by_name(report).get("scene-k32")
    pose = None
    if scene and "pose" in scene:
        p = scene["pose"]
        pose = p["eye"] + p["target"] + p["up"]
        size = f"{scene['width']}x{scene['height']}"
    key = hashlib.sha1(json.dumps([pose, args.scene]).encode()).hexdigest()[:12]
    out = Path(args.workdir) / f"ref-{key}"
    if not (out / "report.json").exists():
        cmd = [str(Path(args.exe).resolve()), "--out", str(out), "--sizes", "100000"]
        if pose is not None:
            cmd += ["--scene", args.scene, "--scene-size", size, "--pose", ",".join(f"{v:.9g}" for v in pose)]
        print("reference:", " ".join(cmd))
        subprocess.run(cmd, check=False)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-dir", required=True)
    parser.add_argument("--exe", required=True, help="pocketsplat-probe on this machine")
    parser.add_argument("--scene", default="data/raw/hornedlizard.spz")
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--csv", default="docs/benchmarks/xvendor-matrix.csv")
    parser.add_argument("--source", default="", help="where it ran: own phone, RTL, FTL, desktop")
    parser.add_argument("--dry-run", action="store_true", help="print the row, do not append")
    parser.add_argument("--logcat", help="a saved logcat holding 'conformance-json i/n' chunks: rebuild "
                        "report.json from it into --report-dir (no images: PSNR columns stay empty)")
    args = parser.parse_args()

    report_dir = Path(args.report_dir)
    if args.logcat:
        chunks = {}
        for line in Path(args.logcat).read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.search(r"conformance-json (\d+)/(\d+): (.*)$", line)
            if match:
                chunks[int(match.group(1))] = (int(match.group(2)), match.group(3))
        if not chunks or len(chunks) != next(iter(chunks.values()))[0]:
            print(f"{args.logcat}: incomplete or missing conformance-json chunks ({len(chunks)} found)")
            return 1
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / "report.json").write_text("".join(chunks[i][1] for i in sorted(chunks)))
    report = json.loads((report_dir / "report.json").read_text())
    ref_dir = reference_dir(args, report)
    ref_report = json.loads((ref_dir / "report.json").read_text())
    renders = render_by_name(report)

    def image_psnr(name: str) -> str:
        mine, ref = report_dir / f"{name}.png", ref_dir / f"{name}.png"
        if name not in renders or renders[name].get("error") or not mine.exists() or not ref.exists():
            return ""
        return f"{psnr(read_png(mine), read_png(ref)):.2f}"

    device = report.get("device", {})
    context = report.get("context", {})
    chiral = renders.get("chiral", {})
    row = {
        "date": datetime.date.today().isoformat(),
        "source": args.source,
        "host": report.get("host", ""),
        "gpu": device.get("name", "(no context: " + context.get("error", "")[:120] + ")"),
        "vendor_id": f"0x{device['vendor_id']:04x}" if "vendor_id" in device else "",
        "driver": " ".join((device.get("driver_name", "") + " " + device.get("driver_info", "")).split()),
        "api": device.get("api_version", ""),
        "subgroup_default": device.get("subgroup_size", ""),
        "subgroup_min": device.get("min_subgroup_size", ""),
        "subgroup_max": device.get("max_subgroup_size", ""),
        "size_control": device.get("compute_subgroup_size_control", ""),
        "subgroup_linear": report.get("subgroup_probe", {}).get("ok", ""),
        "sort_ballot_direct": sort_verdict(report, "ballot", "direct"),
        "sort_mask_direct": sort_verdict(report, "mask", "direct"),
        "sort_ballot_staged": sort_verdict(report, "ballot", "staged"),
        "sort_forced_subgroup": forced_verdicts(report),
        "chiral_correlation": f"{chiral['chiral_correlation']:.3f}" if "chiral_correlation" in chiral else "",
        "psnr_chiral": image_psnr("chiral"),
        "psnr_overlap_k32": image_psnr("overlap-k32"),
        "psnr_overlap_k16": image_psnr("overlap-k16"),
        "psnr_scene_k32": image_psnr("scene-k32"),
        "psnr_scene_k16": image_psnr("scene-k16"),
        "k16_vs_k32_overlap": f"{renders['overlap-k16']['psnr_vs_k32']:.2f}"
        if "psnr_vs_k32" in renders.get("overlap-k16", {}) else "",
        "k16_vs_k32_scene": f"{renders['scene-k16']['psnr_vs_k32']:.2f}"
        if "psnr_vs_k32" in renders.get("scene-k16", {}) else "",
        "visible_scene": renders.get("scene-k32", {}).get("visible", ""),
        "reference_gpu": ref_report.get("device", {}).get("name", ""),
        "packs_match_reference": packs_match(report, ref_report),
        "validation_messages": report.get("validation_messages", ""),
        "all_passed": report.get("all_passed", False),
    }
    for key in COLUMNS:
        print(f"  {key}: {row[key]}")
    if args.dry_run:
        return 0
    csv_path = Path(args.csv)
    new_file = not csv_path.exists()
    with csv_path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if new_file:
            writer.writeheader()
        writer.writerow(row)
    print(f"appended to {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
