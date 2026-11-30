#!/usr/bin/env python3
"""Error-map figure for docs/sh23-feasibility.md: where truncating SH 3 to SH 1 changes the image.

Reads the renders that scripts/sh23_image_ab.py left in its --work/<scene> directory for one pose
(sh3.p<N>.ppm = the exact SH 3 image baked toward that camera, sh1 / sh0 = today's truncations) and
writes one WebP:

  top     the SH 3 render (reference), the SH 1 render, and the per-pixel error |variant - SH 3|
          (mean over RGB, 8-bit levels) of SH 1 and SH 0 over the reference in dimmed grey, one
          shared colour scale, each labelled with its PSNR against SH 3 at this view;
  crop    the window where SH 1's error is largest (chosen automatically), enlarged with
          nearest-neighbour resampling: SH 3 pixels, SH 1 pixels, SH 1's error;
  scale   the colour bar.

Pose index N: sh23_image_ab.py's order, swings (-25, -12.5, 0, 12.5, 25) at pull 1 then at 0.6, so
N = 2 is the home view itself.

    python scripts/make_sh23_media.py --work bench-out/sh23-image/museum1 --pose 2 --name museum1-home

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
from make_palette_error_media import (CMAP, SURFACE, enlarge, error_map, hstack, outline, psnr,  # noqa: E402
                                      resize_nearest, text_strip, vstack)
from make_palette_media import read_ppm, write_ppm  # noqa: E402

import matplotlib.pyplot as plt  # noqa: E402  (configured by make_palette_error_media)


def colour_bar(width, height, vmax):
    from make_palette_error_media import INK2
    fig = plt.figure(figsize=(width / 100, height / 100), dpi=100)
    fig.patch.set_facecolor(np.array(SURFACE) / 255)
    ax = fig.add_axes([0.25, 0.45, 0.5, 0.22])
    ax.imshow(np.linspace(0, 1, 256)[None, :], aspect="auto", cmap=CMAP, extent=(0, vmax, 0, 1))
    ax.set_yticks([])
    ticks = list(range(0, int(vmax) + 1, max(1, int(vmax) // 6)))
    ax.set_xticks(ticks, [f"{t}" for t in ticks[:-1]] + [f"≥ {ticks[-1]}"])
    ax.tick_params(colors=INK2, labelsize=10, length=3)
    for s in ax.spines.values():
        s.set_visible(False)
    fig.text(0.5, 0.86, "error per pixel: |variant − exact SH 3|, mean over R, G, B, in 8-bit levels",
             color=INK2, fontsize=10.5, ha="center", va="center", family=["Segoe UI", "DejaVu Sans"])
    fig.canvas.draw()
    img = np.asarray(fig.canvas.buffer_rgba())[:, :, :3].copy()
    plt.close(fig)
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True, type=Path, help="sh23_image_ab.py's --work/<scene>")
    ap.add_argument("--pose", type=int, default=2)
    ap.add_argument("--name", required=True, help="output: <out-dir>/sh23-<name>.webp")
    ap.add_argument("--title", default="")
    ap.add_argument("--panel-width", type=int, default=420)
    ap.add_argument("--zoom", type=int, default=3)
    ap.add_argument("--vmax", type=float, default=24.0)
    ap.add_argument("--quality", type=int, default=92)
    ap.add_argument("--out-dir", type=Path, default=Path("bench-out/sh23-media"))
    args = ap.parse_args()
    if shutil.which("ffmpeg") is None:
        sys.exit("ffmpeg not found on PATH")
    p = args.pose
    ref = read_ppm(args.work / f"sh3.p{p}.ppm")
    sh1 = read_ppm(args.work / f"sh1.p{p}.ppm")
    sh0 = read_ppm(args.work / f"sh0.p{p}.ppm")
    label = json.loads((args.work / "poses.json").read_text())[p]["label"]
    swing, pull = label.split("/")
    where = f"home view, swing {swing}°, distance × {pull}"
    m1, e1 = error_map(ref, sh1, args.vmax)
    m0, _ = error_map(ref, sh0, args.vmax)
    s1, s0 = psnr(sh1, ref), psnr(sh0, ref)
    pw = args.panel_width
    cw = (pw * 4 // 3) // args.zoom
    ch = cw * 3 // 4
    y, x = np.unravel_index(np.argmax(
        np.pad(e1, ((1, 0), (1, 0))).cumsum(0).cumsum(1)[ch:, cw:]
        - np.pad(e1, ((1, 0), (1, 0))).cumsum(0).cumsum(1)[:-ch, cw:]
        - np.pad(e1, ((1, 0), (1, 0))).cumsum(0).cumsum(1)[ch:, :-cw]
        + np.pad(e1, ((1, 0), (1, 0))).cumsum(0).cumsum(1)[:-ch, :-cw]), (e1.shape[0] - ch + 1, e1.shape[1] - cw + 1))
    y, x = int(y), int(x)
    box = (255, 255, 255)
    top_ref = outline(ref, y, x, ch, cw, box, t=max(3, ref.shape[1] // 250))
    panels = [
        vstack([text_strip(["exact SH 3", "baked toward this camera"], pw, 62), resize_nearest(top_ref, pw)], pw, 0),
        vstack([text_strip(["SH 1 (today)", f"{s1:.2f} dB at this view"], pw, 62), resize_nearest(sh1, pw)], pw, 0),
        vstack([text_strip(["SH 1 error", "against exact SH 3"], pw, 62), resize_nearest(m1, pw)], pw, 0),
        vstack([text_strip(["SH 0 error", f"{s0:.2f} dB at this view"], pw, 62), resize_nearest(m0, pw)], pw, 0),
    ]
    top = hstack(panels)
    width = top.shape[1]
    cell = cw * args.zoom
    local = psnr(sh1[y:y + ch, x:x + cw], ref[y:y + ch, x:x + cw])
    crop = hstack([
        vstack([text_strip(["exact SH 3", f"{cw} × {ch} px, × {args.zoom}"], cell, 56),
                enlarge(ref[y:y + ch, x:x + cw], args.zoom)], cell, 0),
        vstack([text_strip(["SH 1", f"{local:.1f} dB in this box"], cell, 56),
                enlarge(sh1[y:y + ch, x:x + cw], args.zoom)], cell, 0),
        vstack([text_strip(["SH 1 error", ""], cell, 56), enlarge(m1[y:y + ch, x:x + cw], args.zoom)], cell, 0),
    ])
    parts = []
    if args.title:
        parts.append(text_strip([args.title, where], width, 70))
    parts += [top, text_strip(["white box: the window where SH 1's error is largest (chosen automatically)"],
                              width, 40), crop, colour_bar(width, 90, args.vmax)]
    figure = vstack(parts, width)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / f"sh23-{args.name}.webp"
    with tempfile.TemporaryDirectory() as tmp:
        ppm = Path(tmp) / "f.ppm"
        write_ppm(ppm, figure)
        q = ["-lossless", "1"] if args.quality == 0 else ["-quality", str(args.quality)]
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ppm)] + q + [str(out)], check=True)
    print(f"{out}: SH 1 {s1:.2f} dB, SH 0 {s0:.2f} dB vs exact SH 3 ({where}); crop at {x},{y} {local:.1f} dB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
