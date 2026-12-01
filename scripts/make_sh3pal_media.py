#!/usr/bin/env python3
"""Error-map figure for docs/e-means-vs-lloyd.md ("Across dimensions"): SH 3 through a palette against
exact SH 3, next to today's SH 1. Desktop-only study (CLAUDE.md constraint #1 exception).

Reads the renders that scripts/sh23_image_ab.py --sh3-palette left in its --work/<scene> directory for
one pose: sh3.p<N>.ppm (exact SH 3, baked toward that camera), sh1 (today, direct SH 1), sh3pal (one
palette over the 45 SH 1-3 coefficients), sh3palband (one palette per band). Writes one WebP:

  top     the exact SH 3 render with the two crop boxes, then the per-pixel error |variant - SH 3|
          (mean over RGB, 8-bit levels) of SH 1, the SH 3 palette and the per-band palettes over the
          reference in dimmed grey, one shared colour scale, each with its PSNR at this view;
  crops   two windows chosen from the error maps, no hand-picking: where SH 1's error is largest
          (white box) and where the SH 3 palette's error is largest (blue box), each enlarged with
          nearest-neighbour resampling: exact SH 3, SH 1, SH 3 palette, per-band palettes (pixels);
  scale   the colour bar.

Pose index N as in make_sh23_media.py (N = 2 is the home view).

    python scripts/make_sh3pal_media.py --work bench-out/sh3pal-image/hornedlizard --pose 2 \\
        --name hornedlizard-home --title "hornedlizard"

matplotlib + numpy (docs media script), ffmpeg on PATH for the WebP.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_palette_error_media import (best_window, enlarge, error_map, hstack, outline, psnr,  # noqa: E402
                                      resize_nearest, text_strip, vstack)
from make_palette_media import read_ppm, write_ppm  # noqa: E402
from make_sh23_media import colour_bar  # noqa: E402

VARIANTS = [("sh1", "SH 1 (today)"), ("sh3pal", "SH 3 palette, 45 numbers"),
            ("sh3palband", "SH 3 palette per band")]
WHITE, BLUE = (255, 255, 255), (90, 170, 255)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True, type=Path, help="sh23_image_ab.py's --work/<scene>")
    ap.add_argument("--pose", type=int, default=2)
    ap.add_argument("--name", required=True, help="output: <out-dir>/sh3pal-<name>.webp")
    ap.add_argument("--title", default="")
    ap.add_argument("--panel-width", type=int, default=420)
    ap.add_argument("--zoom", type=int, default=3)
    ap.add_argument("--vmax", type=float, default=24.0)
    ap.add_argument("--quality", type=int, default=92)
    ap.add_argument("--out-dir", type=Path, default=Path("bench-out/sh3pal-media"))
    args = ap.parse_args()
    if shutil.which("ffmpeg") is None:
        sys.exit("ffmpeg not found on PATH")
    p = args.pose
    ref = read_ppm(args.work / f"sh3.p{p}.ppm")
    imgs = {v: read_ppm(args.work / f"{v}.p{p}.ppm") for v, _ in VARIANTS}
    label = json.loads((args.work / "poses.json").read_text())[p]["label"]
    swing, pull = label.split("/")
    where = f"home view, swing {swing}°, distance × {pull}"
    maps, errs, db = {}, {}, {}
    for v, _ in VARIANTS:
        maps[v], errs[v] = error_map(ref, imgs[v], args.vmax)
        db[v] = psnr(imgs[v], ref)
    pw = args.panel_width
    cw = pw // args.zoom  # four enlarged cells fill the width of the four panels above
    ch = cw * 3 // 4
    boxes = [(best_window(errs["sh1"], ch, cw), WHITE, "white box: where SH 1's error is largest"),
             (best_window(errs["sh3pal"], ch, cw), BLUE, "blue box: where the SH 3 palette's error is largest")]
    t = max(3, ref.shape[1] // 250)
    top_ref = ref
    for (y, x), colour, _ in boxes:
        top_ref = outline(top_ref, y, x, ch, cw, colour, t=t)
    panels = [vstack([text_strip(["exact SH 3", "baked toward this camera"], pw, 62),
                      resize_nearest(top_ref, pw)], pw, 0)]
    for v, name in VARIANTS:
        panels.append(vstack([text_strip([f"{name}: error", f"{db[v]:.2f} dB at this view"], pw, 62),
                              resize_nearest(maps[v], pw)], pw, 0))
    top = hstack(panels)
    width = top.shape[1]
    cell = cw * args.zoom
    parts = [text_strip([args.title, where], width, 70)] if args.title else []
    parts.append(top)
    for (y, x), _, caption in boxes:
        cells = [vstack([text_strip(["exact SH 3", f"{cw} × {ch} px, × {args.zoom}"], cell, 56),
                         enlarge(ref[y:y + ch, x:x + cw], args.zoom)], cell, 0)]
        for v, name in VARIANTS:
            local = psnr(imgs[v][y:y + ch, x:x + cw], ref[y:y + ch, x:x + cw])
            cells.append(vstack([text_strip([name, f"{local:.1f} dB in this box"], cell, 56),
                                 enlarge(imgs[v][y:y + ch, x:x + cw], args.zoom)], cell, 0))
        parts += [text_strip([caption + " (chosen automatically)"], width, 40), hstack(cells)]
    parts.append(colour_bar(width, 90, args.vmax))
    figure = vstack(parts, width)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / f"sh3pal-{args.name}.webp"
    with tempfile.TemporaryDirectory() as tmp:
        ppm = Path(tmp) / "f.ppm"
        write_ppm(ppm, figure)
        q = ["-lossless", "1"] if args.quality == 0 else ["-quality", str(args.quality)]
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ppm)] + q + [str(out)], check=True)
    print(f"{out}: " + ", ".join(f"{v} {db[v]:.2f} dB" for v, _ in VARIANTS) + f" ({where}); boxes "
          + "; ".join(f"{x},{y}" for (y, x), _, _ in boxes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
