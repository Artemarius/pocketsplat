#!/usr/bin/env python3
"""Does one SH 1 palette's gain over another land on splats that matter on screen? (Phase 13 diagnosis,
docs/sh1-palette-research.md §6.)

Per splat: the squared SH 1 error under palette A and palette B (nearest entry, as the import assigns),
and an importance weight from the direct SH 1 pack: opacity × the area of the splat's two largest axes
(world units). Prints the loss ratio B / A unweighted, weighted by opacity and by opacity × area, and
how B's gain splits over opacity / area / weight bins. Checks first that the pack's splat order is the
dump's (decoded snorm8 SH 1 within half a quantization step).

Palettes are PSH1 files of k entries (`palettebench <dump.sh1> --write-palette FILE`, one run):

  palettebench bench-out/palette/sh1/beetle.sh1 --revival v1 --trainer emeans --k 4096 --seed 1 --threads 4 \\
      --write-palette beetle.v1.sh1          (and --revival v2 ... --write-palette beetle.v2.sh1)
  python scripts/palette_weight_diag.py --dump bench-out/palette/sh1/beetle.sh1 \\
      --pack bench-out/palette-k/beetle.direct.pspk --a beetle.v1.sh1 --b beetle.v2.sh1

stdlib + numpy only.
"""
import argparse
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quantize_sim import log_scales, read_pack  # noqa: E402


def read_psh1(path) -> np.ndarray:
    raw = Path(path).read_bytes()
    magic, version, count, dims = struct.unpack_from("<4sIII", raw, 0)
    if magic != b"PSH1" or version != 1 or dims != 9:
        raise SystemExit(f"{path}: not a PSH1 file of 9-float vectors")
    return np.frombuffer(raw, dtype="<f4", count=count * 9, offset=16).reshape(count, 9).astype(np.float32)


def sq_err(x: np.ndarray, entries: np.ndarray) -> np.ndarray:
    out = np.empty(len(x), np.float32)
    cn = (entries * entries).sum(1)
    for b in range(0, len(x), 65536):
        xb = x[b:b + 65536]
        d = (xb * xb).sum(1)[:, None] - 2.0 * xb @ entries.T + cn[None, :]
        out[b:b + 65536] = np.maximum(d.min(1), 0.0)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dump", required=True, help="the scene's SH 1 vectors (.sh1, the palettes' training set)")
    ap.add_argument("--pack", required=True, help="the direct SH 1 pack of the same splats")
    ap.add_argument("--a", required=True, help="palette A (PSH1), the baseline")
    ap.add_argument("--b", required=True, help="palette B (PSH1)")
    args = ap.parse_args()

    x = read_psh1(args.dump)
    pack = read_pack(Path(args.pack))
    if pack["count"] != len(x):
        raise SystemExit(f"pack has {pack['count']} splats, dump {len(x)}")
    scale = struct.unpack_from("<f", pack["header"], 24)[0]
    q = pack["sh1"].view(np.int8).reshape(len(x), 12)[:, :9].astype(np.float32) / 127.0 * scale
    step = scale / 127.0
    order_err = float(np.abs(q - x).max())
    print(f"{len(x)} splats, sh1_scale {scale:.4f}, step {step:.5f}, max |decoded - dump| {order_err:.5f}")
    if order_err > 0.51 * step + 1e-6:
        raise SystemExit("the pack's splat order differs from the dump's")

    opacity = (pack["color"] >> 24).astype(np.float32) / 255.0
    ls = np.sort(log_scales(pack["scale_rot"]), axis=1)
    area = np.exp(ls[:, 1] + ls[:, 2])
    weight = opacity * area
    ea, eb = sq_err(x, read_psh1(args.a)), sq_err(x, read_psh1(args.b))

    def ratio(w=None):
        return np.average(eb, weights=w) / np.average(ea, weights=w)

    print(f"loss B / A: unweighted {ratio():.4f}, weighted by opacity {ratio(opacity):.4f}, "
          f"by opacity x area {ratio(weight):.4f}")
    gain = ea - eb
    for name, v in (("opacity", opacity), ("area", area), ("weight", weight)):
        order = np.argsort(v, kind="stable")  # rank bins: ties (opacity 1.0) cannot fill two bins
        parts = []
        for lo, hi, label in ((0.0, 0.5, "<p50"), (0.5, 0.9, "p50-90"), (0.9, 0.99, "p90-99"), (0.99, 1.0, ">p99")):
            m = order[int(lo * len(v)):int(hi * len(v))]
            r = f"{eb[m].mean() / ea[m].mean():.3f}" if ea[m].mean() > 0 else "-"  # exact on SPZ lattices
            parts.append(f"{label} {100 * gain[m].sum() / gain.sum():5.1f} % (B/A {r})")
        print(f"share of B's gain by {name:>7}: " + "; ".join(parts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
