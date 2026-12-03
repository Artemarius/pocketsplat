# Creating splats on the phone: what is possible (research note, 2026-12-03)

**Status: research only; the direction is recorded and parked in
[ADR-0019](decisions/ADR-0019-on-device-splat-building-direction.md).** PocketSplat views and cleans
scenes; training is outside its scope until that ADR is unparked (CLAUDE.md §1, §9). This note answers the owner's question whether a simplified version of splat
creation from photos or video that are already aligned (camera poses and intrinsics known) could run
on our phones, and what it would take. Nothing here is implemented, and nothing was measured on a
phone: every time on our hardware below is an **estimate**. Times measured by others are labelled with
their device.

**The scenario (owner, 2026-12-03).** A companion visual-inertial odometry app on the same phone
(MSCKF filter, then a two-pass batch solve) gives metric, gravity-aligned camera poses and a sparse
point cloud of a few thousand points, and in future drives the capture: about **10–20 photos of a
room**. There is no splat model yet: the phone has to build one from those photos, at small scale,
in Vulkan on the S24 Ultra, and PocketSplat views the result.

**The answer in one paragraph.** Yes, at small scale, and others have shown the pieces. Niantic's
Scaniverse trains a splat on the phone (iPhone and Android) in "a minute or two". PocketGS trains on
an iPhone 15 (500 steps, ~4 min, 168 k splats, 23.7 dB) and Cross3DGS in Vulkan on an Adreno 740
tablet (3 k steps in 17.7 min). With 10–20 views the deciding factor is **where the geometry comes
from**, not the optimizer: few-shot papers gain under 1 dB over plain 3DGS once the start is dense
and metric. So the plan is two-stage: **build** a dense, metric splat cloud without gradients
(depth per photo, aligned to the VIO points, back-projected and merged), then **refine** it briefly
on the GPU. The refinement needs a second renderer (a compute tile rasterizer with a backward pass);
the viewer's hardware-blended draw cannot give gradients. Estimated total on the 750 for 15 photos at
960×540 and ~150 k splats: **1–5 min**, to be confirmed on the phone. Expected quality from comparable
published inputs: roughly 20–24 dB on held-out photos, with holes where no photo looked.

## 1. Method

Two rounds of parallel research passes: first the landscape, GPU feasibility on the Adreno 750 under
CLAUDE.md constraint 5 and simplified variants against this repository; then, for the room scenario,
the VIO app's outputs, few-view posed 3DGS, online splatting during tracking and concrete Vulkan
designs. The first round's load-bearing claims were checked against primary sources (arXiv pages, licence files through the GitHub API,
vendor pages, the vulkan.gpuinfo.org database). Corrections from that check are applied below.
Licence rule (constraint 2): only MIT/BSD/Apache-2.0/zlib code could ever be used; everything else is
read for ideas only.

## 2. What exists

| System | Where it trains | Reported numbers (their device) | Code licence |
|---|---|---|---|
| Niantic Scaniverse (app) | On the phone, iPhone and Android ([Niantic blog, 2024-09-26](https://nianticspatial.com/blog/intro-gaussian-splats): "train a splat entirely on your phone … within a minute or two"); a paid cloud tier exists too | ~1–2 min preview; no splat count or resolution published | closed |
| PocketGS ([arXiv 2601.17354](https://arxiv.org/abs/2601.17354)) | iPhone 15 (A16), Swift + Metal | 500 steps, 255 s post-capture incl. its own geometry, 168 k splats, 23.67 dB on its captures | no code released |
| Cross3DGS ([arXiv 2611.22240](https://arxiv.org/abs/2611.22240), 2026-11-17) | Vulkan compute; Adreno 740 (Xiaomi Pad 6S Pro tablet), Mali G1-Ultra, Apple A14 | Preview preset 3 k steps / 250 k cap: 17.7 min of training on the 740, 37.5 min for the whole session including on-device SfM. Full quality (bicycle, 30 k / 1 M): 2.84 h on the 740, 2.36 h on the G1-Ultra | **AGPL-3.0** or commercial: ideas only |
| Brush ([GitHub](https://github.com/ArthurBrussee/brush)) | Rust + wgpu; README: training "fully supported natively, on mobile" incl. Android | No Android speed published; per Cross3DGS it exceeds the 740's 128 MiB storage-buffer range at 1 M splats | **Apache-2.0** |
| msplat ([GitHub](https://github.com/rayanht/msplat)) | Metal, Apple Silicon Macs | its README benchmarks an M4 Max (not re-checked here) — not a phone | **Apache-2.0** |
| Fast desktop trainers (DashGaussian, FastGS, Taming 3DGS, Speedy-Splat, Mini-Splatting2) | Desktop CUDA | minutes per scene on desktop GPUs (claims not re-checked here) | non-commercial or Inria-derived (FastGS ships an Inria `LICENSE_ORIGINAL`): **ideas only** |
| Feed-forward models (pixelSplat, MVSplat, DepthSplat, AnySplat, VGGT-based) | No per-scene training | Low resolution, few views; the only phone result is an Oct 2026 preprint with 4 views at 256×448 on an iPhone (~10 s) | code often MIT, weights trained on datasets with unclear terms; none handles 50–200 views on a phone |

Things the other systems ran into that matter to us: Adreno exposes **no float32 atomic add** (no
Adreno device on vulkan.gpuinfo.org's Android reports has `shaderBufferFloat32AtomicAdd`);
Cross3DGS lost the device with compare-and-swap gradient scatter and saw a subgroup radix sort
corrupt keys on one 740 driver (our sort passes the cross-vendor probe, [cross-vendor.md](cross-vendor.md));
storage-buffer ranges can be small (128 MiB on the 740; the S24U's 750 also reports a 128 MB binding,
`benchmarks/README.md`). Both research systems above **refine the
poses** they get from ARKit/ARCore; on-device structure-from-motion was the longest stage of the
Cross3DGS sessions (19–30 min).

**Name collision.** An arXiv preprint from October 2026 ([2610.03192](https://arxiv.org/abs/2610.03192))
is titled "PocketSplat: Mobile Gaussian Reconstruction via World-Space Latent Allocation" (a
feed-forward method, iPhone). It is unrelated to this repository.

## 3. Why the viewer cannot train as it is

The viewer projects, sorts and then lets the GPU blend one triangle per splat back to front
([ADR-0010](decisions/ADR-0010-one-triangle-per-splat.md)). No pixel learns how much each splat
contributed, so there are no gradients. Training needs a tile-based compute rasterizer (splats binned
to 16×16 tiles, sorted by tile then depth, composited front to back per pixel), plus its backward
pass. It must use the viewer's own kernel (renormalized truncated Gaussian, 0.3 px dilation with
opacity compensation, the 0.99 / 1/255 alpha clamps), or trained scenes would look different in the
viewer.

## 4. Feasibility on the Adreno 750 (estimates)

* **Gradients without float atomics:** emit each splat's tile pairs contiguously (splat by splat, before
  the tile sort), write one partial gradient per pair, and let one thread per splat sum its pairs in a
  fixed order: deterministic, no atomics, no inter-workgroup waiting (constraint 5). Cost ≈ 80 MB of
  partials at 2 M pairs; split per component to stay under small binding limits.
* **Memory:** SH 1 parameters + gradients + two Adam moments ≈ 368 B per splat, plus pair buffers
  ≈ 0.9 KB per splat in total: 300 k splats ≈ 0.3 GB, 1 M ≈ 0.9 GB. 100 training images at 960×540
  ≈ 0.2 GB (streamed, never one binding). The app may use about half of MemAvailable (ADR-0018),
  ~1.85 GB on the S24U: 300 k splats fit, 1 M splats with 200 frames at 720p do not.
* **Time per step** (300 k splats, 960×540), built from the 750's measured sort (4.3 ns per 32-bit
  key, 2.4 ns per 16-bit key) and its measured dense-compute rate in the palette kernel: forward
  raster 10–35 ms, backward 25–90 ms, sorts ~6 ms, loss + optimizer ~10 ms → **55–150 ms cold,
  80–300 ms sustained** (in our 10-minute runs the S24U lost 31 % of its cold frame rate, the S25U
  35 %; longer runs are extrapolation). 7 k steps ≈ 10–40 min, 30 k steps ≈ 0.7–3 h. Cross3DGS measured 0.35 s per step on
  the older 740 (SH 3, live preview), so a first implementation would land near the upper end.
* **Densification** fits the existing building blocks (an order-preserving scan + scatter of the
  parameters and both Adam moments), or a fixed-count relocation scheme (3DGS-MCMC) avoids buffer growth.


## 5. What the VIO app gives, and what is missing

Usable as it is: metric, gravity-aligned poses per frame (the batch solve closes loops to about a
millimetre at the start spot and reaches 0.015 m ATE on EuRoC MH_01), a triangulated map of typically
4–14 k points with a per-point uncertainty along the ray, the 2D tracks, and the gravity direction (a
floor-plane prior for free). Its compute fits beside a trainer: the batch solve takes 10–90 s on the
S24U after the walk.

Missing for splats (estimates in engineering days): **full-resolution colour stills tied to poses**
(today it keeps grey 640×480 keyframes only — the critical gap, 3–5 d and a camera-stream probe on the
phone); pose per still by time lookup (0.5 d); intrinsics at the still's size (1–3 d); undistortion to
pinhole (1–2 d); an export PocketSplat can read (1–2 d — `splatcore` already reads COLMAP text and
transforms.json); colour per sparse point (0.5–1 d); exposure and white balance locked across the
stills (1 d); sharpness/stillness-triggered capture (5–10 d). The two code bases hand off by files:
the VIO app links an MPL-2.0 library, which this repository may not.

Proposed export, per capture: `frames.csv` (image, timestamps, exposure, camera-to-world pose, sharpness),
undistorted RGB `images/`, `intrinsics.json` (pinhole after undistortion, the original model kept),
`points.ply` (x y z rgb ray_sigma), optional COLMAP text, `meta.json` (world up, metres, solve
provenance). Poses in the VIO world are z-up; one fixed rotation brings them to PocketSplat's
convention.

## 6. Ideas for a simplified phone builder

Ranked from least to most GPU engineering. Times are estimates for 15 photos at 960×540 and ~150 k
splats on the Adreno 750, built from rates measured in this repository (sort 2.4–4.3 ns per key, the
palette kernel's ~9.6 G pairs/s); quality figures are guesses anchored to PocketGS's 23.7 dB.

| # | Idea | What it produces | Gradients? | 750 time (est.) | Main risk |
|---|---|---|---|---|---|
| 1 | **Depth per photo** from a monocular network, aligned to the VIO points | metric depth maps for every photo | no | 20–50 ms per photo on the NPU | licences of weights and runtime; inconsistency between views |
| 2 | **Plane-sweep stereo** between neighbouring posed photos (Vulkan compute) | depth where there is texture | no | 0.5–1.5 s | fails on blank walls |
| 3 | **Room planes** from the sparse points (RANSAC floor, walls, ceiling, gravity and Manhattan priors) | depth anchors and fill for blank walls | no | seconds (CPU) | too few points on a blank wall |
| 4 | **Back-project and merge**: pixels with depth → one splat each (colour from the pixel, size from depth/focal, flat along the surface normal), voxel-hash dedupe or TSDF fusion across photos | a dense splat cloud, ~100–300 k | no | 20–50 ms | blurry texture, duplicated layers where depths disagree |
| 5 | **Colour from all photos** with a visibility test (median or least squares, SH 0 then SH 1) | consistent colours, view dependence | no | < 1 s | occlusion errors at depth edges |
| 6 | **Prune by visibility**: a splat that is never in front in any photo goes | fewer, cleaner splats | no | < 1 s | integer-atomic contention, untested |
| 7 | **Fit colour and opacity** with geometry fixed, on a compute tile rasterizer that matches the viewer | +1–3 dB over 4–6 (guess) | yes, colour/opacity only | 10–45 s (~600 steps, coarse to fine) | the new rasterizer must match the viewer (≥ 40 dB gate); Adreno driver traps |
| 8 | **Short full refinement**: all parameters, fixed count with relocation instead of densification, depth loss against idea 1, flatness and opacity terms, DropGaussian | +2–4 dB over 7 if the depth holds (guess) | yes | 1–5 min (300–2 k steps) | heat, the 128 MB binding, floaters off the capture path |
| 9 | **Online, during the walk**: ideas 1, 4, 5 run per keyframe (1–2 per second) as a live preview that shows the user where coverage is missing; ideas 7–8 run after the walk | a growing preview, then the final scene | no while walking | 5–10 ms GPU + 20–50 ms NPU per keyframe | contention with camera and VIO; re-posing the map after the batch solve |

Not pursued: feed-forward networks (few views at low resolution, unclear training-data terms, too large
for the phone), hardware-raster gradients (need fragment interlock or tile-image extensions outside
Vulkan 1.3 core, constraint 5), full-quality training (hours per scene on a phone).

**Depth sources and licences** (to verify before use): Depth Anything V2 **Small** weights are
Apache-2.0 (Base and larger are non-commercial), ~20–31 ms per frame on the Snapdragon 8 Gen 3 NPU
by Qualcomm's own measurement; Depth Anything 3 Small and Base are Apache-2.0 and, per its README, can
take camera poses as input for consistent depth across views; MiDaS (MIT) is a fast fallback. The NPU
runtime (QNN) is a closed Qualcomm binary; the owner chose it (ADR-0019): the NPU is not optional
for this task. Our own plane
sweep (idea 2) is licence-free but blind on blank walls; ideas 1–3 together cover each other's gaps.

**Gradients without float atomics** (ideas 7–8): each splat's per-tile partial gradients are summed
within the subgroup (`subgroupAdd`, any subgroup size), written to one slot per (splat, tile) pair,
and one thread per splat adds its slots in a fixed order — deterministic, no atomics, no waiting
between workgroups. Brush (Apache-2.0) uses a compare-and-swap loop instead; Cross3DGS lost the
Adreno 740 device with one, so that stays an A/B variant.

## 7. A first version and how to test it

**v1 = ideas 1–5 (+ 6), then 7.** Build the dense cloud without gradients, then fit colour and opacity
on the GPU: estimated 1–2 min on the 750 including I/O. **v2 adds idea 8** on the same rasterizer and
must beat v1 by ≥ 1 dB on held-out photos with no new floaters, or it is recorded as a negative result.
Idea 9 (live preview) can follow v1, since it reuses ideas 1, 4 and 5 per keyframe.

Development stays on the desktop (RTX 3060, same Vulkan code) until a phone timing is needed:
finite-difference checks of every gradient against a CPU reference in double precision; the tile
rasterizer against the viewer's offscreen render at ≥ 40 dB; bit-identical repeat runs. The quality
gate needs a **real posed capture of a room** (the owner's own, kept out of git with a manifest entry):
15 photos for building plus 3–5 extra photos taken off the walking path for evaluation only, at least
one blank wall. Score the exported pack through the viewer at each evaluation photo (masked PSNR over
pixels seen by ≥ 2 building photos, hole fraction, error heatmaps), with Brush (Apache-2.0) on the
desktop on the same photos as the upper reference. Then a headless benchmark on the S24 Ultra like
`sortbench`: correctness first, then the real rates, then a 10-minute warm run — each phone run with
the owner's go.

**Owner decisions (2026-12-03), recorded in [ADR-0019](decisions/ADR-0019-on-device-splat-building-direction.md):**
the direction is a short training run on the phone (which variant first is open); depth runs on the
NPU through Qualcomm's runtime (allowed as an exception to constraint 2, unmodified and never
committed); the code bases hand off by files; where the builder lives is open. **Parked** until the
VIO app exports full-resolution colour photos with poses: nothing can be built from grey 640×480
keyframes.
