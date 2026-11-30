#!/usr/bin/env python3
"""Side-by-side animation for docs/sh23-feasibility.md: the exact SH 3 image (left) against today's SH 1
(right) while the camera swings around the app's start view. Desktop-only study (CLAUDE.md
constraint #1 exception): SH 3 is evaluated here and baked away; nothing of it enters a pack format.

Per frame the eye swings +-amplitude degrees about the home view's up axis through its focus,
amplitude * sin(2 pi i / frames) (a seamless loop near the capture, as make_turntable.py). The SH 3
side is exact, as in sh23_image_ab.py: each splat's SH 3 colour toward the frame's eye,
clamp(clamp(0.5 + C0 f_dc) + v1 + v2 + v3), is written into the RGB bytes of a copy of the scene's
SH 0 pack (docs/formats.md section 3: the `color` word, alpha kept), whose splat order is recovered by
matching the pack's float32 positions to the PLY's (RDF -> RUB: y and z negated, exact in float32).
The SH 1 side renders the scene's direct SH 1 pack. Both packs come from sh23_image_ab.py's --work.

    python scripts/make_sh23_split.py --exe build/desktop/Release/pocketsplat-desktop.exe \\
        --scene hornedlizard=data/raw/hornedlizard.ply --work bench-out/sh23-image \\
        --out bench-out/sh23-media/sh23-hornedlizard-split.mp4

ffmpeg (on PATH) encodes .mp4, .webp or .gif by the output's extension. matplotlib + numpy (media script).
"""
import argparse
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_palette_error_media import SURFACE, hstack, text_strip, vstack  # noqa: E402
from make_palette_media import read_ppm, write_ppm  # noqa: E402
from palette_home_ab import HOME_RE, fmt, rotate, vec  # noqa: E402
from sh23_image_ab import Scene, render  # noqa: E402
from sh_energy import kShC0, low_priority, sh_basis  # noqa: E402

HEADER = 64


def pack_order(pack_bytes: bytes, scene: Scene):
    """Index into the PLY for each pack slot, from the stored float32 positions."""
    count = int(np.frombuffer(pack_bytes, "<u4", 1, 8)[0])
    sh_degree = int(np.frombuffer(pack_bytes, "<u4", 1, 16)[0])
    if count != scene.n or sh_degree != 0:
        sys.exit(f"pack has {count} splats at SH {sh_degree}; the PLY has {scene.n} (need the SH 0 pack)")
    pos = np.frombuffer(pack_bytes, "<f4", 3 * count, HEADER).reshape(count, 3)
    ply = scene.pos.astype(np.float32) * np.array([1, -1, -1], np.float32)  # RDF -> RUB
    a = np.lexsort((pos[:, 2], pos[:, 1], pos[:, 0]))
    b = np.lexsort((ply[:, 2], ply[:, 1], ply[:, 0]))
    if not np.array_equal(pos[a], ply[b]):
        sys.exit("pack positions do not match the PLY's")
    dup = int((np.diff(pos[a], axis=0) == 0).all(axis=1).sum())
    order = np.empty(count, np.int64)
    order[a] = b  # pack slot a[i] holds PLY splat b[i]
    color_at = HEADER + 24 * count  # pos 12 B + scale_rot 12 B per splat
    return order, color_at, dup


def baked_rgb(scene: Scene, eye_rub, chunk=1 << 20):
    eye = np.array([eye_rub[0], -eye_rub[1], -eye_rub[2]])
    out = np.empty((scene.n, 3), np.uint8)
    for s in range(0, scene.n, chunk):
        rel = scene.pos[s:s + chunk] - eye
        d = rel / np.linalg.norm(rel, axis=1, keepdims=True)
        c = np.clip(0.5 + kShC0 * scene.dc[s:s + chunk], 0.0, 1.0)
        c += np.einsum("nck,nk->nc", scene.rest[s:s + chunk].astype(np.float64), sh_basis(d))
        out[s:s + chunk] = np.rint(np.clip(c, 0.0, 1.0) * 255.0).astype(np.uint8)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", required=True, type=Path)
    ap.add_argument("--scene", required=True, help="name=raw SH 3 PLY")
    ap.add_argument("--work", required=True, type=Path, help="sh23_image_ab.py's --work (holds <name>/sh0|sh1.pspk)")
    ap.add_argument("--out", required=True, type=Path, help=".mp4, .webp or .gif")
    ap.add_argument("--frames", type=int, default=72)
    ap.add_argument("--amplitude", type=float, default=15.0, help="swing, degrees each side")
    ap.add_argument("--size", default="864x1872", help="render size WxH (the phone portrait frame)")
    ap.add_argument("--panel-width", type=int, default=540, help="each side's width in the video")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--low-priority", action="store_true")
    args = ap.parse_args()
    if args.low_priority:
        low_priority()
    if shutil.which("ffmpeg") is None:
        sys.exit("ffmpeg not found on PATH")
    name, src = args.scene.split("=", 1)
    w = (args.work / name).resolve()
    size = tuple(int(x) for x in args.size.lower().split("x"))
    exe = args.exe.resolve()
    scene = Scene(Path(src).resolve())
    base = (w / "sh0.pspk").read_bytes()
    order, color_at, dup = pack_order(base, scene)
    alpha = np.frombuffer(base, "<u4", scene.n, color_at) & 0xFF000000
    print(f"{name}: {scene.n} splats, {dup} duplicate positions", flush=True)
    pw = args.panel_width
    ph = round(size[1] * pw / size[0])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        match = HOME_RE.search(render(exe, w / "sh1.pspk", size, ["--home-view"], tmp / "home.ppm"))
        if not match:
            sys.exit("no 'home view:' line in the host's output")
        focus, eye, up = (vec(g) for g in match.groups())
        offset = [e - f for e, f in zip(eye, focus)]
        heads = hstack([text_strip(["exact SH 3", "the trained model"], pw, 62),
                        text_strip(["SH 1 (PocketSplat today)", "bands 2 and 3 dropped"], pw, 62)])
        baked = bytearray(base)
        for i in range(args.frames):
            angle = math.radians(args.amplitude * math.sin(2 * math.pi * i / args.frames))
            eye_i = [f + o for f, o in zip(focus, rotate(offset, up, angle))]
            pose = ["--look-from", fmt(eye_i), "--look-at", fmt(focus), "--up", fmt(up)]
            rgb = baked_rgb(scene, eye_i)[order].astype(np.uint32)
            words = alpha | rgb[:, 0] | (rgb[:, 1] << 8) | (rgb[:, 2] << 16)
            baked[color_at:color_at + 4 * scene.n] = words.astype("<u4").tobytes()
            (tmp / "sh3.pspk").write_bytes(baked)
            render(exe, tmp / "sh3.pspk", size, pose, tmp / "a.ppm")
            render(exe, w / "sh1.pspk", size, pose, tmp / "b.ppm")
            left, right = (read_ppm(tmp / f) for f in ("a.ppm", "b.ppm"))
            ys = (np.arange(ph) * size[1] / ph).astype(int)
            xs = (np.arange(pw) * size[0] / pw).astype(int)
            body = hstack([left[ys][:, xs], right[ys][:, xs]])
            write_ppm(tmp / f"f{i:03d}.ppm", vstack([heads, body], body.shape[1], 0))
            print(f"\r{name}: frame {i + 1}/{args.frames}", end="", flush=True)
        print()
        frames = ["-framerate", str(args.fps), "-i", str(tmp / "f%03d.ppm")]
        ext = args.out.suffix.lower()
        if ext == ".mp4":
            codec = ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
                     "-movflags", "+faststart"]
        elif ext == ".webp":
            codec = ["-c:v", "libwebp", "-quality", "80", "-compression_level", "6", "-loop", "0"]
        elif ext == ".gif":
            codec = ["-vf", "split[a][b];[a]palettegen=max_colors=192[p];[b][p]paletteuse=dither=bayer", "-loop", "0"]
        else:
            sys.exit(f"unsupported output type {ext}")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *frames, *codec, str(args.out)], check=True)
    print(f"{args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
