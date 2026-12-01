# SH bands 2 and 3: how much colour do they carry? (Phase 11, item 1)

Desktop-only feasibility study under the exception to CLAUDE.md constraint #1 (owner, 2026-11-24).
Nothing here enters the renderer, the pack format, the app or a default. PocketSplat stores SH
degree 0 and 1 and truncates degree-3 inputs on import. This note measures what that truncation
removes from the trained SH 3 models we import.

**The result.** In every trained scene, bands 2 and 3 carry most of the view-dependent colour
energy: **73–87 %** on 24 trained scenes from six sources, with energy per coefficient rising with the
band. At the directions the capture saw, truncation moves a splat's colour by **14–32 RMS levels**
(8-bit), 2.6–3.5× what band 1 contributes. In images, measured exactly with our own renderer (§5),
today's SH 1 is **25.8–31.3 dB** from the SH 3 image at the app's start view, and 19.3 dB on a polished
metal sculpture. Glossy metal, glass and the tone of large surfaces show it. SH 0 is only 1–3 dB
further away, and the palette adds at most 0.14 dB. A refit of DC and band 1 at import gains only
1.3–2.7 dB and not consistently (§6). Storing SH 3 directly would cost ≈ 2.7× the GPU memory per
splat (§7). The reference is the trained SH 3 model, not the real scene. **Decision (owner,
2026-11-30): PocketSplat stays at SH 1** (§9). Specular reflections are the visible loss, too small
to notice reliably on a phone screen (§8).

## 1. Method

`scripts/sh_energy.py` (stdlib + numpy) memory-maps each raw PLY and parses the header by
property name. The colour of a splat from direction d is `0.5 + C0 f_dc + Σ_l v_l(d)`, with
`v_l(d) = Σ_m c_lm Y_lm(d)` in the real orthonormal SH basis that 3DGS uses (Condon–Shortley phase,
the order of `coords.cpp`'s parity table, band 1 as the renderer's `splat_preprocess.comp`).

* **Whole sphere (Parseval).** The mean of `v_l(d)²` over all directions is `Σ_m c_lm² / 4π`.
  Per splat and band, `e_l = Σ_{m,channel} c_lm² / (4π · 3)`, per colour channel. A scene's band
  energy is the mean of `e_l` over splats, weighted by opacity α (unweighted in the CSV too),
  reported as RMS in 8-bit levels, `255 √E`. Every splat is read.
* **Observed directions.** For a seeded sample of 200,000 splats per scene, `v_l` is evaluated at
  d = normalize(splat − camera centre), 3DGS's view direction, for every camera in the scene's
  `cameras.json` whose frustum holds the splat centre. There is no occlusion test. Cross terms
  between bands do not vanish over a few directions, so "drop bands 2 and 3" is evaluated as the
  mean of `(v_2 + v_3)²` directly.
* **Refit estimate.** Per splat, the least-squares change of DC + band 1 (and of DC alone) that
  best matches `v_2 + v_3` at the directions of the even-numbered cameras. It is scored on the
  odd-numbered ones (held out), and over the whole sphere, where the correction itself adds error
  `|Δc|² / 4π`. A band-1 ridge per fitting view (0.01) bounds the slopes that a narrow cone of views
  cannot pin down. Without it, the whole-sphere error explodes (§4).

**Checks** (`--selftest`):
* Sampled mean squares match `Σc²/4π` within 0.2 % in every band, and the band 1 × band 2 cross
  term vanishes.
* All 15 basis constants and signs match the Condon–Shortley definition.
* A synthetic PLY reads back its planar-per-channel `f_rest` layout.
* On real data, band 1 is identical in `museum1.sh1/.sh2/.sh3` and band 2 in `.sh2/.sh3`.

Sources: `benchmarks/sh23-energy-07abf4d-2026-11-30.csv` (whole sphere, every SH ≥ 1 PLY of
`data/manifest.json`) and `benchmarks/sh23-energy-observed-07abf4d-2026-11-30.csv` (13 INRIA scenes,
ridge 0 and 0.01). Scene names only. The rendered figures (§5) show open-licence scenes only.

## 2. Whole sphere: bands 2 and 3 hold most of the view-dependent energy

Opacity-weighted RMS per band (8-bit levels) and the share of bands 2 + 3 in the view-dependent
energy:

| Scene | Splats | Band 1 | Band 2 | Band 3 | Share of 2 + 3 | Per-splat RMS of 2 + 3, p50 / p90 |
|---|---|---|---|---|---|---|
| drjohnson | 3.41 M | 4.20 | 5.98 | 7.77 | 84.5 % | 8.0 / 13.8 |
| playroom | 2.55 M | 4.14 | 5.99 | 8.18 | 85.7 % | 8.1 / 14.0 |
| room | 1.59 M | 4.82 | 6.69 | 8.90 | 84.3 % | 7.5 / 15.5 |
| garden | 5.83 M | 6.18 | 9.40 | 12.82 | 86.9 % | 13.1 / 22.9 |
| truck | 2.54 M | 6.89 | 9.91 | 12.89 | 84.8 % | 10.9 / 22.4 |
| stump | 4.96 M | 7.54 | 10.41 | 13.63 | 83.8 % | 12.1 / 25.2 |
| bicycle | 6.13 M | 8.57 | 11.59 | 14.85 | 82.9 % | 13.6 / 27.0 |
| treehill | 3.78 M | 9.35 | 13.33 | 16.96 | 84.2 % | 15.9 / 30.7 |
| museum1 | 0.32 M | 8.75 | 12.08 | 16.69 | 84.7 % | 18.9 / 29.3 |
| beetle | 2.07 M | 8.34 | 11.98 | 15.42 | 84.6 % | 13.9 / 28.5 |
| giraffes_statue | 3.00 M | 10.81 | 15.00 | 19.04 | 83.4 % | 21.7 / 38.9 |
| jimny | 1.12 M | 6.42 | 9.60 | 13.14 | 86.5 % | 11.5 / 25.2 |
| hornedlizard (SPZ) | 0.79 M | 13.29 | 15.50 | 17.10 | 75.1 % | 20.1 / 37.1 |
| racoonfamily (SPZ) | 0.93 M | 15.31 | 16.94 | 18.52 | 72.9 % | 22.6 / 34.0 |
| synthetic_sphere | 0.03 M | 19.21 | 7.20 | 5.11 | 17.4 % | 9.3 / 11.3 |

All 13 INRIA scenes and the four independent Voxel51 retrains fall in 81.9–86.9 %. The CSV has
every scene.

* **The energy per coefficient rises with the band.** Bands 1, 2 and 3 have 3, 5 and 7 coefficients.
  Equal energy per coefficient would give RMS ratios of 1 : 1.29 : 1.53. The trained scenes show
  about 1 : 1.4 : 1.8 (truck: 15.8, 19.6 and 23.7 levels² per coefficient). Smooth view-dependent
  effects put most of their energy in low bands. The generated sphere, made that way, shows the
  decaying shape (19.2 → 7.2 → 5.1), so the measure can tell the two apart. A rising spectrum
  suggests that much of bands 2–3 fits high-frequency detail or noise of the training views. It does
  not show that this energy is wasted: the trainer used it to match the training images.
* The two SPZ-derived scenes carry less in bands 2–3 (73–75 %), and 5–17 % of their splats have
  an all-zero band 2. SPZ quantizes the higher bands coarsely.
* `truck-it1000` (own trainer, iteration 1,000) has all-zero bands 1–3: the trainer had not yet
  switched them on. It is excluded from every statement here.

## 3. At the captured directions: truncation moves colour by 14–32 levels

13 INRIA scenes with their training cameras, 200,000 splats each, 94–100 % of them scored (stump:
72 %, a median of 10 views). Opacity-weighted RMS in 8-bit levels at the held-out (odd) cameras:

| Scene | Views per splat (median) | Band 1 alone | **Truncation** (drop 2 + 3) | Refit DC only | Refit DC + band 1 |
|---|---|---|---|---|---|
| room | 67 | 4.94 | **15.2** | 9.9 | 5.6 |
| playroom | 31 | 4.08 | **14.3** | 12.3 | 8.2 |
| drjohnson | 33 | 4.75 | **14.4** | 11.8 | 7.8 |
| garden | 48 | 6.24 | **21.1** | 13.0 | 8.8 |
| truck | 60 | 7.41 | **22.4** | 10.7 | 8.8 |
| bonsai | 55 | 6.31 | **16.7** | 11.5 | 10.2 |
| stump | 10 | 8.91 | **25.6** | 13.0 | 10.8 |
| bicycle | 20 | 8.89 | **27.2** | 13.4 | 11.5 |
| kitchen | 196 | 6.59 | **17.4** | 14.7 | 11.5 |
| treehill | 20 | 9.79 | **31.6** | 15.9 | 12.3 |
| train | 198 | 7.80 | **22.1** | 15.6 | 12.4 |
| counter | 80 | 6.91 | **18.9** | 15.5 | 12.6 |
| flowers | 26 | 9.31 | **27.4** | 15.6 | 13.6 |

(Refit DC + band 1 at ridge 0.01. Splats with ≥ 8 fitting views give the same picture: within
0.7 levels, stump 3.4.)

* **The whole-sphere figures do not overstate the effect.** Energy at the captured directions is
  as large as over the whole sphere or larger. Bands 2 and 3 add constructively there: truncation
  (14–32) exceeds the two bands taken separately.
* **The palette yardstick.** In these units the stump palette error is 1.55 levels at 4,096 entries
  and 1.30 at 16,384 (palette `mse` / (4π · 3), unweighted, whole sphere). The owner judged that gap
  negligible in the error maps. Truncation is 9–24× the palette error itself.
* **Splat colour is not pixel colour.** Pixels blend many splats, and uncorrelated per-splat errors
  partly average out. On the six scenes where SH 0 was rendered against SH 1, image mean PSNR at the
  gate A poses was 6.8–12.3 dB above the whole-sphere band-1 proxy (`sh0` rows of
  `palette-quality-c6f0a7f-2026-11-19.csv` against the same proxy on the same splats). That offset
  is not transferable to observed directions. §5 measures the images directly instead.

## 4. A refit helps at the captured views and costs elsewhere

Least-squares DC + band 1 changes, fitted on half the cameras, remove a large part of what
truncation loses at the other half: **22.4 → 8.8 levels on truck, 31.6 → 12.3 on treehill, 15.2 →
5.6 on room** (ridge 0.01). Over the narrow cone of directions a capture sees, much of `v_2 + v_3`
is a constant plus a slope. A DC shift alone takes about half of it. The trained models use bands
2–3 partly to set the average colour seen from the capture, and truncation drops that.

The cost is everywhere else. Over the whole sphere (the views an orbit outside the capture
reaches), truncation errs by 9.8–21.8 levels. The refit adds its own correction on top: 18.6–38.3
levels at ridge 0.01, 56.8–184.8 without a ridge. So the refit is a trade between captured views
and never-seen directions. It also needs the capture's cameras, which most user files do not carry;
virtual capture (ADR-0015) could stand in. It would change conversion, so it is an option for an
ADR, not a change.

## 5. Images: today's SH 1 against the exact SH 3 image

**Method** (`scripts/sh23_image_ab.py`). The renderer evaluates a splat's SH once, toward the camera
centre (`splat_preprocess.comp`), so a splat's colour depends on the camera position only. For one
pose, each splat's full SH 3 colour toward that camera, written as an SH 0 DC colour, renders the
SH 3 image of that pose exactly with *our* renderer. No SH 3 renderer and no external tool are
involved.
* The baked colour is `clamp(clamp(0.5 + C0 f_dc) + v1 + v2 + v3)`. The inner clamp mirrors the
  pack's 8-bit DC, so the SH 3 image and today's SH 1 differ by bands 2 and 3 only.
* **Control:** band 1 alone, baked the same way, reproduces the direct SH 1 render at **≥ 53.3 dB**
  on every pose of every scene. That is 8-bit rounding, so the bake and the frame conversion are exact.
* **Sign check** (bands 2–3 are not covered by the control): real spherical harmonics built
  independently from scipy's complex ones match all 15 basis functions in magnitude. The sign differs
  only for odd m, in every band, band 1 included. 3DGS's convention is one rule across the bands, and
  band 1 is verified against the renderer.
* **Setup:**
  * raw SH 3 PLYs, all splats, no cleaning, identical splats in every variant;
  * the app's home view for the portrait phone frame (ADR-0014), swung −25° to +25° about the up
    axis at the home distance and at 0.6 of it: 10 poses;
  * 864 × 1872, 32-bit sort keys, no contribution cull;
  * whole-frame PSNR against the SH 3 image.

  Source: `benchmarks/sh23-image-4c2cb4a-2026-11-30.csv`.

| Scene | Splats | SH 1 (today), mean (worst) | SH 1 + palette | SH 0 | Pixels off by > 8 levels, SH 1 / SH 0 |
|---|---|---|---|---|---|
| room300k | 0.30 M | 31.3 (29.4) | 31.3 | 30.1 | 22 % / 28 % |
| bonsai | 1.24 M | 30.3 (28.2) | 30.2 | 26.9 | 33 % / 50 % |
| beetle | 2.07 M | 28.9 (27.5) | 28.8 | 27.3 | 45 % / 56 % |
| garden | 5.83 M | 28.7 (27.7) | 28.6 | 26.2 | 45 % / 54 % |
| truck | 2.54 M | 28.1 (26.3) | 28.0 | 26.5 | 47 % / 55 % |
| racoonfamily (SPZ) | 0.93 M | 27.3 (26.1) | 27.3 | 24.7 | 51 % / 68 % |
| museum1 | 0.32 M | 27.1 (26.7) | 27.1 | 25.8 | 66 % / 72 % |
| giraffes_statue | 3.00 M | 26.8 (25.6) | 26.7 | 24.9 | 57 % / 66 % |
| jimny | 1.12 M | 25.8 (24.9) | 25.8 | 24.8 | 47 % / 52 % |
| hornedlizard (SPZ) | 0.79 M | **19.3** (18.2) | 19.3 | 16.6 | 70 % / 76 % |

* **Truncation is visible.** Today's SH 1 is 25.8–31.3 dB from the SH 3 image at the home view, and
  hornedlizard is at 19.3 dB. For scale: SH 0 against SH 1 was 29.6–38.7 dB (ADR-0017, "not a free
  substitute"), and the two palette sizes differ by about 1 dB at 46–48 dB.
* **SH 1 recovers little of it.** SH 0 is only 1.0–3.4 dB further away. The band 1 that the
  trainer fitted together with bands 2–3 is not, on its own, the best SH 1 for this view (§4).
* **The palette is not the problem.** It adds at most 0.14 dB to the distance from SH 3.
* **Where it shows** (figures below):
  * polished and glossy materials: hornedlizard's stainless steel loses its highlights and turns
    matte grey;
  * glass: beetle's windows, their reflections and the interior behind them;
  * the tone of large surfaces: museum1's marble is cooler and darker in SH 3, warmer and flatter in
    SH 1.

  Diffuse paint, paving and foliage change little.
* **What this does not say.** The reference is the trained SH 3 model, not the real scene: no
  ground-truth photos are involved. Some of the difference may be fitted noise of the training views
  (the rising spectrum, §2). Whole-frame PSNR also depends on how much of the frame the scene fills.

Per-pixel error against the SH 3 image at the home view, one shared colour scale (0–24 levels), over
the reference in dimmed grey. Below: the window where SH 1's error is largest, chosen from the error
map with no hand-picking, enlarged × 3 (`scripts/make_sh23_media.py`). Open-licence scenes only.

<img alt="hornedlizard at the home view: the exact SH 3 image of the polished steel sculpture shows bright specular highlights and reflections on its spiny back; today's SH 1 render (20.21 dB) shows the same shape in flat matte grey. The SH 1 error map is saturated over most of the sculpture; SH 0 is at 17.59 dB. The crop on the lit ridge: 13.2 dB" src="media/sh23-hornedlizard-home.webp" width="846">

<img alt="beetle at the home view: the rusty blue car among garden-centre plants. SH 1 (29.66 dB) differs from the SH 3 image mostly in the car's windows, where reflections and the interior behind the glass change, and in scattered spots in the foliage; the painted body and the paving barely change. SH 0: 28.02 dB. The crop in the rear side window: 23.5 dB" src="media/sh23-beetle-home.webp" width="846">

<img alt="museum1 at the home view: the marble relief. The SH 3 image has cooler, darker blue-grey shading in the folds; the SH 1 render (27.03 dB) is warmer and flatter, and the error map shows differences of 8 or more levels over much of the relief. SH 0: 26.10 dB. The crop at the top edge: 22.0 dB, a brightness offset" src="media/sh23-museum1-home.webp" width="846">

## 6. A refit at import: a small, inconsistent gain (negative result)

§4 showed that per splat, a least-squares change of DC (and band 1) can absorb much of what bands
2–3 add at the training cameras' directions. `sh23_image_ab.py --cameras` measures what that buys in
images.
* **Setup:** refit SH 1 packs fitted on every training camera (`refit_dc`: DC only; `refit_dc1`:
  DC + band 1 at ridge 0.01). They are rendered at the same 10 home-view poses against the exact SH 3
  image.
* **Scenes:** the three local scenes with cameras. Numbers only, no committed renders (INRIA
  licence).
* **Source:** `benchmarks/sh23-refit-d1c6a2e-2026-11-30.csv`. The bake control is ≥ 53.7 dB again.

Mean PSNR over the 10 poses (worst pose):

| Scene | SH 1 (today) | Refit DC | Refit DC + band 1 | SH 0 |
|---|---|---|---|---|
| bonsai | 30.3 (28.2) | 30.9 (27.7) | **32.3** (28.4) | 26.9 |
| truck | 28.1 (26.3) | **30.9** (28.3) | 29.1 (26.8) | 26.5 |
| garden | 28.7 (27.7) | 28.1 (26.6) | **30.0** (28.8) | 26.2 |

* The best refit gains **+1.3 to +2.7 dB**, and no variant wins everywhere. DC-only is best on
  truck but loses 0.7 dB on garden. DC + band 1 is best on bonsai and garden but well behind DC-only
  on truck, where the fitted slopes generalize poorly from the training views to the home view.
* Even the best refit stays **29–32 dB from SH 3**. Most of what bands 2–3 do at these views cannot
  be expressed in DC and band 1, whatever their values.
* A refit also needs the capture's cameras, which most user files do not carry.

**Disposition:** no refit at import. The per-splat gain at the training views (§4) does not carry
over to the views the app shows.

## 7. What SH 3 would cost

GPU-resident bytes per splat (`splatcore::gpu_bytes_per_splat`, ADR-0018) and what they mean on the
S24 Ultra:

| Storage | GPU bytes / splat | Scene limit, S24 Ultra at 3.7 GB free | Preprocess |
|---|---|---|---|
| SH 1 palette (today's default) | 29 | 27.7 M (measured, ADR-0018) | baseline |
| Direct SH 1 | 41 | ≈ 19.6 M | +2–4 % (measured, ADR-0017 gate C) |
| Direct SH 3, same snorm8 coding (45 B → 48 B) | ≈ 77 | ≈ 10.4 M | ≈ +12–24 % (extrapolated) |
| SH 3 palette (one 16-bit index, d = 45 entries) | ≈ 29 + table (3 MB at 65,536) | ≈ 27 M | SH 3 arithmetic only |

* **Scene limits.** The direct SH 1 and SH 3 limits are the ADR-0018 memory model (the 27.7 M
  budget, less 72 B per visible slot and 32 MB slack) divided by the per-splat bytes. They are
  estimates, not runs.
* **Preprocess.** The SH 3 cost scales the measured direct SH 1 cost (+12 B → +2–4 %, or +3–6 %
  over SH 0) by bytes read: +48 B. The 750 also evaluates 15 basis functions instead of 3, and
  arithmetic changes on it must be timed (CLAUDE.md, the constant-table trap). Preprocess is about
  3.9 of 10.6 ms of a stump frame on the S24 Ultra, so the frame would be ≈ 4–9 % slower: an estimate
  to measure, not a result.
* **Pack files** grow the same way: 28 → ≈ 76 B per splat stored directly.
* **What dropping SH 3 buys today** is therefore mainly memory: ≈ 2.7× more splats per scene on
  the 750 and ≈ 2.7× smaller packs than direct SH 3, plus an estimated 4–9 % of frame time.
* **A palette for the whole SH 3 vector** (d = 45) would keep today's memory: one 16-bit index per
  splat, as for SH 1. Phase 11 item 2 measured how well it holds the vector
  ([e-means-vs-lloyd.md](e-means-vs-lloyd.md#across-dimensions-sh-bands-2-and-3-desktop-study)): at
  4,096 entries it leaves 21–27 % of the vectors' variance, a colour error against exact SH 3 of
  7.5–14.4 levels in this section's unit, about half of today's 14.9–25.6 (raw scenes, unweighted).
  One palette per band (three indices, +4 B per splat) leaves 5.7–9.6 levels. e-means trains either
  as well as Lloyd-25 at 12 % of the work. Baked like §5 at the home view, it is 30.0–34.2 dB from exact SH 3
  (today's SH 1: 19.3–30.1), per-band palettes 36.0–37.7 dB (six scenes, `sh3pal-image-fb133e1`).

## 8. In motion

The still images (§5) hide what view-dependent colour does best: change with the view. These
animations swing the camera ±15° about the home view. The left side is the exact SH 3 image of every
frame, baked into the SH 0 pack's colour bytes per frame; it matches the §5 bake at 87–89 dB. The
right side is today's direct SH 1 pack (`scripts/make_sh23_split.py`; open-licence scenes only).

![hornedlizard swinging about its home view: exact SH 3 on the left, today's SH 1 on the right. On the left, reflections and specular highlights move across the polished steel as the camera turns; on the right the steel keeps a flatter, uniform sheen](media/sh23-hornedlizard-swing.webp)

![beetle swinging about its home view: exact SH 3 on the left, SH 1 on the right. The reflections on the car's roof and windows and the tint of the foliage change with the angle on the left; on the right they change less](media/sh23-beetle-swing.webp)

![museum1 swinging about its home view: exact SH 3 on the left, SH 1 on the right. The left side has cooler shading and slightly more contrast in the folds of the marble](media/sh23-museum1-swing.webp)

The owner's reading (2026-11-30): with SH 3, contrast and detail are slightly better and reflections
are noticeably better, specular ones most of all: hornedlizard's steel and the roofs of the cars
(beetle, jimny). On a large high-resolution screen this would show more. On a phone screen, the
display PocketSplat is built for, it is not enough to notice reliably.

## 9. Decision

**PocketSplat stays at SH 1** (owner, 2026-11-30). Constraint #1 is unchanged, and no ADR is
needed. Against an SH 3 renderer, today's format saves:
* about 2.7× the GPU memory per splat, and with it the scene size on the Adreno 750 (§7);
* an estimated 4–9 % of the frame;

and loses specular reflections that a phone screen does not show reliably. The refit at import is a
negative result (§6). Phase 11 item 2, palette training at d = 15, 21 and 45, would find the one
cheap way to ship SH 3: a palette of the whole vector at today's 29 B per splat. It continues as a
desktop study (owner, 2026-11-30) and does not reopen this decision.
