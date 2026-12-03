#!/usr/bin/env python3
"""Error maps of conformance-probe images from several GPUs against one reference GPU.

docs/cross-vendor.md: hornedlizard (the bundled MIT sample) at its home view, each device's probe
image against the RTX 3060's rendered at the same pose (scripts/probe_matrix.py makes the
reference run). One panel per device: max channel error per pixel, on a fixed scale.

Usage:
  python scripts/make_xvendor_media.py --ref <reference run dir> \
      --device "Adreno 750=<dir>" --device "Mali-G715=<dir>" ... \
      [--image scene-k32] [--vmax 8] --out docs/media/xvendor-hornedlizard-errmap.webp
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from probe_matrix import read_png  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ref", required=True, help="reference run dir (report.json + PNGs)")
    parser.add_argument("--ref-label", default="RTX 3060 (reference)")
    parser.add_argument("--device", action="append", required=True, help="'label=dir', in panel order")
    parser.add_argument("--image", default="scene-k32")
    parser.add_argument("--vmax", type=float, default=8.0, help="error scale top, levels of 255")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    ref = read_png(Path(args.ref) / f"{args.image}.png").astype(np.int32)
    devices = []
    for item in args.device:
        label, folder = item.split("=", 1)
        devices.append((label, read_png(Path(folder) / f"{args.image}.png").astype(np.int32)))

    panels = 1 + len(devices)
    fig, axes = plt.subplots(1, panels, figsize=(2.6 * panels + 0.8, 5.6))
    axes[0].imshow(ref.astype(np.uint8))
    axes[0].set_title(args.ref_label, fontsize=10)
    image = None
    for ax, (label, img) in zip(axes[1:], devices):
        error = np.abs(img - ref)
        per_pixel = error.max(axis=2)
        image = ax.imshow(per_pixel, cmap="magma", vmin=0, vmax=args.vmax)
        ax.set_title(f"{label}\nmean {error.mean():.2f}, max {per_pixel.max()}", fontsize=10)
    for ax in axes:
        ax.axis("off")
    fig.colorbar(image, ax=list(axes[1:]), shrink=0.7, label="max channel error (levels of 255)")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=80, bbox_inches="tight", pil_kwargs={"quality": 85} if out.suffix == ".webp" else None)
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
