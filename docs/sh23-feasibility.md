# SH bands 2 and 3: how much colour do they carry? (Phase 11, item 1)

Desktop-only feasibility study under the exception to CLAUDE.md constraint #1 (owner, 2026-11-24).
Nothing here enters the renderer, the pack format, the app or a default. PocketSplat stores SH
degree 0 and 1 and truncates degree-3 inputs on import. This note measures what that truncation
removes from the trained SH 3 models we import.

**The result in one paragraph.** In every trained scene, bands 2 and 3 carry most of the
view-dependent colour energy: **73–87 %** on 24 trained scenes from six sources. Their energy per
coefficient does not fall with the band; it rises. At the directions the capture actually saw (13
INRIA scenes, training cameras), truncation moves a splat's colour by **14–32 RMS levels** (8-bit),
2.6–3.5× what band 1 contributes. For scale: the palette difference the owner judged negligible
(4,096 against 16,384 entries) is about 1.5 levels in the same units. These numbers measure how far
truncation moves a splat from its SH 3 model. They do not measure fidelity to the real scene or
image error. A cheap exact image test is possible with our own renderer (§5). It decides whether
any of this is visible.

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
ridge 0 and 0.01). Scene names only. Every figure here is a number, not a render.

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
  is not transferable to observed directions, so no image PSNR is quoted for truncation.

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

## 5. What is still open and the next step

1. **Is any of this visible?** The 3DGS renderer evaluates SH once per splat, toward the camera
   centre. So for one fixed pose, baking each splat's full SH 3 colour toward that camera into an
   SH 0 cloud lets *our* renderer draw the exact SH 3 image at that pose, with no SH 3 renderer and
   no external tool. The proposed test: the home-view poses of open-licence scenes (museum1,
   giraffes_statue, jimny, beetle), comparing SH 3 (baked), today's SH 1 truncation and SH 0, as
   PSNR and error maps. A refit variant is possible only for scenes with cameras (the INRIA scenes
   locally, and their renders are not for committing).
2. **Phase 11 item 2** (e-means against Lloyd at d = 15, 21, 45) only matters if SH 3 could ship.
   It waits for item 1's image evidence.

**Gate for the owner:** the energy says bands 2–3 are large and that truncation moves splat colour
far more than any change the project has accepted so far. Whether that is visible, and whether it is
fidelity or fitted noise, needs the baked-pose image test before any ADR on constraint #1.
