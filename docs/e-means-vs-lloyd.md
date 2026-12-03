# e-means against Lloyd: training an SH 1 palette on a phone

PocketSplat stores each splat's degree-1 spherical-harmonic colour terms (SH1: 3 coefficients ×
3 colour channels, 9 floats) as a 16-bit index into a palette of 4,096 SH1 vectors
([ADR-0017](decisions/ADR-0017-sh1-palette.md); since Phase 10, 16,384 for imports of up to 1 M splats,
[palette-size.md](palette-size.md)). The palette is trained on the phone while a scene is
imported, from 0.3 M to 4 M splats. That makes it a k-means problem with an unusual budget: d = 9,
n up to millions, k = 4,096, and a user waiting for the import to finish on a phone CPU.

This page compares the two trainers that were measured for that job. **Lloyd** is the textbook
k-means: every epoch assigns every point to its nearest centroid, then moves each centroid to the
mean of its points. **e-means** (Meta FAIR, [arXiv 2611.09501](https://arxiv.org/abs/2611.09501),
2026) is a mini-batch k-means with exponential-moving-average centroid updates, a step size and
batch size from published scaling laws, and revival of dead clusters. It was implemented here from
the paper, in `core/src/palette.cpp`. The full protocol, the implementation's deviations from the
paper and every number are in [sh1-palette-research.md](sh1-palette-research.md) §3 and §6. This page
is the short version.

**The result in one line**: on the S24 Ultra, e-means with 3 epochs trains a *better* palette for the
bundled sample scene than Lloyd with 25 epochs, in a sixth of the time (15.4 s against 87.3 s on
the scalar kernel, 3.1 s with NEON). At equal time it is 19 % lower in loss than Lloyd. In loss per unit of work, the same holds for the
longer vectors of SH bands 2 and 3 (d = 15, 21, 45; [a desktop study](#across-dimensions-sh-bands-2-and-3-desktop-study),
no phone times), with a smaller lead at equal work.

## How the comparison was run

* **Scenes**: six, from 0.31 M to 4.05 M splats, imported at SH 1 as the app imports them: museum1,
  hornedlizard (the bundled sample, an SPZ file), beetle, giraffes_statue, and INRIA truck and stump.
* **Loss**: the mean squared distance from every splat's SH1 vector to its palette entry, divided
  by Lloyd-25's loss with the same seed. Below 1.0 is better than 25 epochs of Lloyd.
* **Work**: point-to-centroid distance evaluations during training, a machine-independent count,
  divided by Lloyd-25's (n × k × 25).
* **Time**: only from the Galaxy S24 Ultra (Snapdragon 8 Gen 3), 8 threads, phone unplugged and cool
  before each run. The dev laptop's times are not used: it is shared with other jobs.
* **Lloyd runs** are Hamerly-accelerated Lloyd on the desktop. They take Lloyd's iterations exactly
  (same labels, same loss) and are counted as plain Lloyd's work. On the phone, plain Lloyd ran.
* Seeds 1–5 at k 4,096; seed 1 at k 1,024 and 16,384.

## Loss against work

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/emeans-convergence-dark.svg">
  <img alt="Six panels, one per scene: palette loss relative to Lloyd-25 against training work on a log axis. e-means at 1, 2, 3 and 5 epochs lies below Lloyd at 3, 10 and 25 epochs in every panel; e-means at 3 epochs is at or below 1.0 on four scenes" src="figures/emeans-convergence-light.svg">
</picture>

| Scene | Lloyd-3 | Lloyd-10 | e-means-1 | e-means-2 | **e-means-3** | e-means-5 |
|---|---|---|---|---|---|---|
| museum1 | 1.077 | 1.021 | 1.054 | 1.011 | **0.998** | 0.987 |
| hornedlizard | 1.083 | 1.006 | 0.950 | 0.893 | **0.883** | 0.881 |
| beetle | 1.128 | 1.043 | 1.076 | 1.021 | **1.009** | 0.997 |
| giraffes_statue | 1.099 | 1.033 | 1.037 | 1.001 | **0.990** | 0.979 |
| truck | 1.125 | 1.041 | 1.066 | 1.017 | **1.005** | 0.996 |
| stump | 1.124 | 1.044 | 1.041 | 0.999 | **0.988** | 0.979 |
| Work vs Lloyd-25 | 0.12 | 0.40 | 0.04 | 0.08 | **0.12** | 0.20 |

Loss relative to Lloyd-25, k 4,096, mean of 5 seeds
(`benchmarks/palette-trainers-1cdd4cc-2026-11-19.csv`).

* **Same work, lower loss**: e-means-3 and Lloyd-3 do the same number of distance evaluations.
  e-means-3's loss is 7–19 % lower on every scene and every seed (30 pairs).
* **Same loss, an eighth of the work**: e-means-3 is within 1 % of Lloyd-25 on all six scenes,
  and at or below it on four. e-means-5 is at or below Lloyd-25 everywhere.
* At k 1,024 e-means-3 is 0.93–1.01 of Lloyd-25, and at k 16,384 0.81–1.01. The scaling laws were
  used as published, without tuning.
* The paper fitted its laws at d = 96 and up and never tested d = 9. These runs are the first
  evidence here that the advantage carries over to such a low dimension.

## Time on the phone

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/emeans-phone-time-dark.svg">
  <img alt="Scatter of wall time on the Galaxy S24 Ultra against loss for hornedlizard: Lloyd-25 at 87.3 s and Hamerly-25 at 70.1 s on the 1.0 line, Lloyd-3 at 10.8 s and 1.08, e-means-3 at 15.4 s and 0.88, e-means-5 at 20.7 s, e-means-3 with a training cap at 7.7 s and 0.91" src="figures/emeans-phone-time-light.svg">
</picture>

hornedlizard (765 K splats) on the S24 Ultra, k 4,096. Total = training plus a final assignment of
every splat. The scalar kernel was used (S30; `benchmarks/palette-trainers-s24u-e87cf48-2026-11-20.csv`):

| Run | Total | Loss vs Lloyd-25 | Unused entries |
|---|---|---|---|
| Lloyd-25 | 87.3 s | 1.000 | 243 |
| Hamerly-25 (exact Lloyd) | 70.1 s | 1.000 | 243 |
| Lloyd-3 | 10.8 s | 1.082 | 409 |
| **e-means-3** | **15.4 s** | **0.879** | **5** |
| e-means-5 | 20.7 s | 0.880 | 2 |
| e-means-3, cap 64 points per entry | 7.7 s | 0.914 | 26 |

After the NEON kernel and a dynamic work split (S31,
`benchmarks/palette-trainers-s24u-cd347ef-2026-11-23.csv`), both trainers run at the same cost per
distance evaluation, and the equal-time comparison is direct:

| Scene | e-means-3 | Lloyd-3 | e-means loss / Lloyd loss |
|---|---|---|---|
| hornedlizard (765 K) | 3.08 s | 3.11 s | 0.81 |
| stump (4.05 M) | 18.9 s | 18.6 s | 0.89 |

The S25 Ultra trains the same palettes, bit for bit, in 2.2 s and 12.0 s. The app's import adds
4.5 s at its 1 M default on the S24 Ultra with 4,096 entries, 23 s with the 16,384 entries it
trains there since Phase 10 ([palette-size.md](palette-size.md)), and about 11 s once the assignment
runs on the GPU (bit-identical palettes; `sh1-palette-research.md` §6, Phase 10).

## Dead entries

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/emeans-dead-dark.svg">
  <img alt="Bars of unused palette entries for hornedlizard: at k 1,024 Lloyd-25 19 and e-means-3 0; at k 4,096 245 and 6; at k 16,384 2,718 and 892" src="figures/emeans-dead-light.svg">
</picture>

hornedlizard came from an SPZ file, whose SH1 values are quantized: its 765 K splats hold only 106 K
distinct SH1 vectors. Lloyd's centroids settle on the dense lattice points and leave many entries
empty: 6 % of the palette at k 4,096, and 17 % at 16,384. A dead entry is wasted palette. e-means
revives clusters that fall under a tenth of the mean count by splitting a busy one. That is the
likely reason it beats Lloyd-25 by 12 % on this scene, its largest margin of the six. On the other
five scenes, Lloyd-25 and e-means-3 leave no entry empty at k 4,096.

## What it looks like

The same camera path, rendered four times by the desktop host: direct SH 1 (no palette, the
reference), SH 0 (no view-dependent colour at all), and the two palettes at k 4,096, seed 1. The
camera swings ±25° about the app's start view; the renderer settings are those of the quality runs
(32-bit keys, no contribution cull). Each label gives the variant's PSNR against direct SH 1 over all
40 frames of this swing, min / mean (400 × 300 per panel, so the numbers differ from the 864 × 1872
six-pose tables below).

**beetle** (1.68 M splats; car paint and plants carry most of the view-dependent colour):

![beetle: direct SH 1, SH 0, Lloyd-25 palette and e-means-3 palette on the same swing](media/palette-beetle-swing.webp)

| Variant | PSNR vs direct SH 1 over the swing, min / mean |
|---|---|
| SH 0 | 36.7 / 37.1 dB |
| Lloyd-25 palette | 46.9 / 47.3 dB |
| e-means-3 palette | 47.1 / 47.4 dB |

**hornedlizard** (765 K splats, a metal sculpture; the bundled sample):

![hornedlizard: direct SH 1, SH 0, Lloyd-25 palette and e-means-3 palette on the same swing](media/palette-hornedlizard-swing.webp)

| Variant | PSNR vs direct SH 1 over the swing, min / mean |
|---|---|
| SH 0 | 30.2 / 30.9 dB |
| Lloyd-25 palette | 48.7 / 48.8 dB |
| e-means-3 palette | 49.5 / 49.7 dB |

At this size the two palettes cannot be told from direct SH 1 by eye; SH 0 can, mostly in how the
metal and the paint change with the angle. The differences become visible when they are amplified.
Below, each pixel shows |variant − direct SH 1| × 16, on the same swing: black is identical.

![beetle: per-pixel difference to direct SH 1, times 16, for SH 0, Lloyd-25 and e-means-3](media/palette-beetle-diff.webp)

![hornedlizard: per-pixel difference to direct SH 1, times 16, for SH 0, Lloyd-25 and e-means-3](media/palette-hornedlizard-diff.webp)

Lossless stills at the start view, renders above and differences below:
[beetle](media/palette-beetle-still.webp), [hornedlizard](media/palette-hornedlizard-still.webp).
The animations are lossy WebP (quality 75 and 60), which adds its own small error; the stills
and the PSNR values are computed from the uncompressed renders.

Made with `scripts/make_palette_media.py` from the packs of the quality runs. beetle is from the
[loopce/gaussiansplats](https://huggingface.co/datasets/loopce/gaussiansplats) dataset
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)); hornedlizard is a sample asset of
[nianticlabs/spz](https://github.com/nianticlabs/spz) (MIT).

## Does the loss show in the image?

Worst of six camera poses at 864 × 1872, PSNR against direct SH 1 (no palette), seed 1, k 4,096
(`benchmarks/palette-quality-emeans-4cee8a0-2026-11-20.csv`, `palette-quality-c6f0a7f-2026-11-19.csv`):

| Scene | SH 0 (no SH1 at all) | Lloyd-25 palette | e-means-3 palette |
|---|---|---|---|
| giraffes_statue (hardest) | 29.6 dB | 42.6 dB | 41.8 dB |
| hornedlizard | 35.3 dB | 51.3 dB | 52.4 dB |

Both palettes are far above SH 0 and above the 40 dB bar. The difference between them is within
about 1 dB either way. On giraffes_statue e-means' loss is 1 % lower, yet its worst pose is 0.8 dB
lower: SH1-space loss ranks palettes, but it does not fix the worst-pose PSNR to a fraction of a dB.
The case for e-means here is time and dead entries, not image quality.

## Across dimensions: SH bands 2 and 3 (desktop study)

PocketSplat stores SH up to degree 1, and stays there (owner decision, 2026-11-30,
[sh23-feasibility.md](sh23-feasibility.md)). This section is a desktop study only, under the
CLAUDE.md §2.1 exception: nothing of it enters the renderer, the pack format or the app. It asks two
questions about the longer vectors a degree-3 palette would need. Does e-means still match Lloyd
there? And how well does a palette of 4,096 or 16,384 entries hold them?

### How it was run

* **Vectors**: from the same splats of each scene, SH band 1 (d = 9, today's palette), band 2
  (d = 15), band 3 (d = 21), and bands 1–3 as one vector (d = 45, the "whole-vector palette" of
  sh23-feasibility.md).
* **Scenes**: the five Phase 8 scenes that have an SH 3 source (museum1 has none). Raw PLY files with
  every splat, in RUB and Morton order like an import, but not cleaned: hornedlizard 786 K, beetle
  2.07 M, truck 2.54 M, giraffes_statue 3.00 M, stump 4.96 M splats. That is more splats than in the
  Phase 8 runs above, which used cleaned scenes, so the d = 9 rows here are this run's own baseline.
  The hornedlizard PLY was converted from the SPZ sample: its coefficients take only 11–24 distinct
  values per band, and it has 106 K distinct band-1 vectors among 786 K splats.
* **Trainers**: `tools/palettebench/palette_nd.h`, Lloyd and e-means ported line for line from the
  shipping trainer, with the vector length as a parameter. At d = 9 they return the shipping
  palettes and labels bit for bit (ctest `palettebench_nd_matches_production`, and on hornedlizard).
  The shipping 9-number trainer is unchanged. The band split was checked independently: the band-1
  columns are byte-equal to the shipping `.sh1` dump of the same file, and each band's energy matches
  `scripts/sh_energy.py` (`sh23-energy-07abf4d`) to four digits on all five scenes.
* **Batch size**: the paper picks its batch law by n (the "knee" law up to 2 M points, knee / 8
  above). Its reference code picks it by d (knee / 8 up to d = 16, the knee law above). The shipping
  trainer follows the reference code at d = 9, so this study does too. At d = 21 and 45 the batches
  are 8× larger, 32 K to 262 K, and stump's initial step reaches the law's cap of 1. An extra run
  with knee / 8 at d = 21 and 45 is reported below.
* **Measures** as in Phase 8: loss relative to Lloyd-25 with the same seed, and work in
  point–centroid distance evaluations. Lloyd-3 and Lloyd-10 are read from the 25-epoch run's
  per-epoch loss. Their loss matches separate 3- and 10-epoch runs to 0.02 %, but their counts of
  unused entries do not, so unused entries are given for Lloyd-25 and e-means only
  (`benchmarks/palette-dims-trace-check-751b35a-2026-11-30.csv`, hornedlizard, k 4,096).
* **Runs**: k 4,096 with seeds 1–3, k 16,384 with seed 1 (the Phase 8 pattern), on the dev laptop
  with 4 threads at idle priority, about 11 hours. Wall times are not reported: the laptop is shared.
  `benchmarks/palette-dims-318d876-2026-11-30.csv`, made with `scripts/palette_dims.py`.

### e-means holds at every length

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/emeans-dims-dark.svg">
  <img alt="Two panels, k 4,096 and k 16,384: loss relative to Lloyd-25 at d = 9, 15, 21 and 45 for Lloyd-3 and e-means-3, the same training work. Lloyd-3 falls from about 1.11 to 1.07 as d grows; e-means-3 stays at or just below 1.0 on four scenes and well below it on hornedlizard" src="figures/emeans-dims-light.svg">
</picture>

e-means-3, loss relative to Lloyd-25, k 4,096, mean of 3 seeds:

| Scene | d = 9 | d = 15 | d = 21 | d = 45 |
|---|---|---|---|---|
| hornedlizard | 0.875 | 0.830 | 0.923 | 0.991 |
| beetle | 1.006 | 1.004 | 1.000 | 1.002 |
| truck | 1.004 | 1.003 | 1.004 | 1.002 |
| giraffes_statue | 0.989 | 0.983 | 0.990 | 0.992 |
| stump | 0.987 | 0.991 | 0.994 | 0.995 |
| *Lloyd-3, mean of scenes* | *1.117* | *1.110* | *1.086* | *1.068* |
| e-means-3 / Lloyd-3, all scenes and seeds | 0.80–0.90 | 0.73–0.91 | 0.85–0.93 | 0.92–0.94 |

* **Same loss as Lloyd-25 at 12 % of the work, at every length.** e-means-3 is within 1 % of
  Lloyd-25 on every scene, seed and d (worst run 1.009, beetle, d = 9); at k 16,384 the range is
  0.78–1.006. e-means-5 is below Lloyd-25 in all 80 runs.
* **At equal work, the lead shrinks as d grows.** e-means-3 is 10–20 % below Lloyd-3 at d = 9 and
  6–8 % below at d = 45. Lloyd gets better faster on the longer vectors (Lloyd-3 is 1.068 of
  Lloyd-25 at d = 45, 1.117 at d = 9), and e-means stays at about Lloyd-25.
* **hornedlizard** is again e-means' best case (0.83–0.92 up to d = 21), as in Phase 8: on its
  quantized coefficients Lloyd leaves 229–431 entries unused at k 4,096 and 1,512–3,257 at 16,384,
  e-means 5–63 and 61–1,756. Its advantage fades at d = 45 (0.991), where the joint vectors are
  less repetitive than any single band and Lloyd leaves only 52 entries unused. The other four scenes leave no entry unused at k 4,096.
* **e-means-1** is 2–4 % above Lloyd-25 at d = 45, against 4–8 % at d = 9 (hornedlizard aside):
  one pass is relatively better on long vectors too.

The batch law at d = 21 and 45, e-means-3, k 4,096, seed 1:

| Scene | Reference rule (knee law) | knee / 8 |
|---|---|---|
| hornedlizard | 0.919 / 0.990 | 0.913 / 0.988 |
| beetle | 1.000 / 1.002 | 1.001 / 1.002 |
| truck | 1.004 / 1.002 | 1.003 / 1.002 |
| giraffes_statue | 0.990 / 0.992 | 0.984 / 0.988 |
| stump | 0.994 / 0.995 | 0.991 / 0.993 |

(d = 21 / d = 45, both columns seed 1.) The smaller batches are at most 0.7 % better. The reference rule is safe here;
on a phone, the larger batches would mean 8× fewer synchronised steps.

### How well a palette holds the longer vectors

The training error is the mean squared distance in SH coefficients. With the orthonormal SH basis,
that distance divided by 4π is the mean squared colour change over all view directions
(Parseval). Below it is given in the unit of [sh23-feasibility.md](sh23-feasibility.md): RMS over all
directions, per colour channel, in 8-bit levels, unweighted by opacity. This is a per-splat colour
measure, not image PSNR.

| | d = 9 | d = 15 | d = 21 | d = 45 |
|---|---|---|---|---|
| Palette error left, share of the vectors' variance, k 4,096 | 2–6 % | 5–11 % | 13–17 % | 21–27 % |
| The same at k 16,384 | 1–4 % | 3–8 % | 8–12 % | 16–21 % |

The longer the vector, the more of it 4,096 entries cannot hold, and four times as many entries
recover little: at d = 45 the RMS error falls by 11–14 % from k 4,096 to 16,384.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/emeans-dims-error-dark.svg">
  <img alt="Bars per scene of colour error against exact SH 3 in 8-bit levels at k 4,096: today's SH 1 palette with bands 2 and 3 dropped 14.9 to 25.6 levels; one 45-number SH 3 palette 7.5 to 14.4; one palette per band 5.7 to 9.6" src="figures/emeans-dims-error-light.svg">
</picture>

Colour error against exact SH 3, k 4,096, e-means-3, mean of 3 seeds, in RMS 8-bit levels over all
directions. Squared errors of separate bands add, so the rows follow from the per-band runs:

| Scene | SH 1 palette, bands 2–3 dropped (today) | One SH 3 palette, 45 numbers, 2 B index | One palette per band, three 2 B indices |
|---|---|---|---|
| hornedlizard | 24.1 | 14.4 | 7.5 |
| beetle | 19.0 | 9.9 | 7.4 |
| truck | 14.9 | 7.5 | 5.7 |
| giraffes_statue | 25.6 | 13.6 | 9.6 |
| stump | 16.4 | 8.5 | 6.1 |

* A whole-vector SH 3 palette at 4,096 entries keeps 73–79 % of the view-dependent colour energy;
  three per-band palettes keep 87–93 %, for 4 more bytes per splat. Today's SH 1 palette keeps
  band 1 almost whole (1.5–2.1 levels of error) but drops bands 2 and 3, which hold most of the
  energy on these scenes.
* By this measure, the whole-vector palette roughly halves today's colour error against exact
  SH 3 (0.50–0.60 of it), and per-band palettes cut it to about a third (0.31–0.39).
  Whether that shows on a phone screen is the question sh23-feasibility.md answered with images
  and the owner's look: there, SH 1 against exact SH 3 was 26–31 dB at the start view, and the
  owner kept SH 1. Nothing here changes that decision. The images below measure the two
  palettes the same way.

### The same palettes as images

The renderer evaluates a splat's SH once, toward the camera centre, so each splat's SH 3 colour
toward one camera, baked into its DC colour, renders the exact SH 3 image of that pose with our own
renderer ([sh23-feasibility.md](sh23-feasibility.md) §5, `scripts/sh23_image_ab.py`). Here the same
bake runs on each splat's SH 1–3 coefficients after snapping them to a palette:

* **SH 3 palette, 45 numbers**: one e-means-3 palette of 4,096 entries over bands 1–3 together, one
  16-bit index per splat, today's memory;
* **SH 3 palette per band**: one 4,096-entry palette for each of bands 1, 2 and 3, three indices
  (+4 B per splat).

The palettes are trained by palettebench (`--write-snapped`) in the PLY's own order and frame, so their
random draws differ from the runs above; their losses agree with those runs' seed means to within
0.3 %.
Same setup as sh23-feasibility.md §5: raw SH 3 PLYs, the app's home view for the portrait phone frame
swung −25° to +25° at the home distance and at 0.6 of it (10 poses), 864 × 1872, whole-frame PSNR
against the exact SH 3 image. The bake's control (band 1 alone against the direct SH 1 render) is
53.3 dB or more on every pose. `benchmarks/sh3pal-image-fb133e1-2026-12-01.csv`.

| Scene | Splats | SH 1 (today), mean (worst) | SH 3 palette, 45 numbers | SH 3 palette per band | Pixels off by > 8 levels: SH 1 / 45 numbers / per band |
|---|---|---|---|---|---|
| hornedlizard (SPZ) | 0.79 M | 19.3 (18.2) | 30.0 (29.3) | 36.0 (34.9) | 70 % / 37 % / 12 % |
| giraffes_statue | 3.00 M | 26.8 (25.6) | 32.5 (31.1) | 36.4 (35.6) | 57 % / 30 % / 11 % |
| museum1 | 0.32 M | 27.1 (26.7) | 32.8 (32.2) | 36.4 (35.8) | 66 % / 28 % / 10 % |
| truck | 2.54 M | 28.1 (26.3) | 33.3 (30.7) | 37.7 (36.1) | 47 % / 20 % / 6 % |
| beetle | 2.07 M | 28.9 (27.5) | 33.5 (32.8) | 36.6 (35.8) | 45 % / 22 % / 9 % |
| stump | 4.96 M | 30.1 (29.5) | 34.2 (33.8) | 37.6 (37.1) | 45 % / 18 % / 5 % |

dB against the exact SH 3 image, mean over the 10 poses (worst pose).

* **Both palettes recover most of what SH 1 loses.** The 45-number palette gains 4.2–10.7 dB over
  today's SH 1 and halves the share of pixels off by more than 8 levels. Per-band palettes gain
  7.5–16.7 dB, to 36–38 dB on every scene, and leave 5–12 % of pixels off by more than 8 levels.
* **The order matches the coefficient measure above**: per band ahead of 45 numbers ahead of SH 1,
  on every scene and pose. The largest gain is where SH 1 loses most, hornedlizard's polished steel.
* **For scale**: today's SH 1 palette against direct SH 1 is 41.8–52.4 dB (ADR-0017). An SH 3 palette
  is still a visible step from exact SH 3 in error maps, not a near-lossless substitute as the SH 1
  palette is for SH 1.
* **What this does not say**: the reference is the trained SH 3 model, not the real scene, and these
  are whole-frame numbers at the home view. Shipping either palette would need SH 3 evaluation in the
  shader and the owner lifting constraint #1 (an ADR); the decision to stay at SH 1 stands.

Per-pixel error against the exact SH 3 image at the home view, one shared colour scale (0–24 levels),
over the reference in dimmed grey. Below: the window where SH 1's error is largest (white box) and the
window where the 45-number palette's error is largest (blue box), both chosen from the error maps with
no hand-picking, enlarged × 3 (`scripts/make_sh3pal_media.py`). Open-licence scenes only.

<img alt="hornedlizard at the home view: the exact SH 3 image of the polished steel sculpture; today's SH 1 error map (20.21 dB) is saturated over most of the steel; the 45-number SH 3 palette (30.40 dB) leaves scattered bright spots; the per-band palettes (36.51 dB) leave a faint purple haze. In the crop on the lit steel, SH 1 is matte grey (12.0 dB), the 45-number palette is close to the bright reference (26.4 dB), the per-band palettes closer still (35.9 dB)" src="media/sh3pal-hornedlizard-home.webp" width="846">

<img alt="beetle at the home view: SH 1's error (29.66 dB) sits in the car's windows and in the foliage; the 45-number palette (33.67 dB) and the per-band palettes (36.56 dB) remove most of it. The crop in the side window: SH 1 22.7 dB, 45-number palette 34.1 dB, per band 38.0 dB. Where the 45-number palette is worst, a table leg in the background, it is 30.5 dB against SH 1's 31.2" src="media/sh3pal-beetle-home.webp" width="846">

<img alt="museum1 at the home view: SH 1's error (27.03 dB) covers much of the marble relief; the 45-number palette (32.95 dB) leaves small spots; the per-band palettes (36.63 dB) are nearly dark. Where the 45-number palette is worst, the cool blue tint of the marble is lost about as much as with SH 1 (29.0 against 28.5 dB); the per-band palettes keep it (32.7 dB)" src="media/sh3pal-museum1-home.webp" width="846">

hornedlizard is a sample asset of [nianticlabs/spz](https://github.com/nianticlabs/spz) (MIT); beetle is
from [loopce/gaussiansplats](https://huggingface.co/datasets/loopce/gaussiansplats)
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)); museum1 is from the
[Carsamba/gaussian-splats](https://huggingface.co/datasets/Carsamba/gaussian-splats) dataset (MIT).

## What did not work, and limits

* **Hamerly's bounds** save only 6–30 % of Lloyd's work on SH1 data. The second-nearest centroid is
  only ~13 % farther than the nearest, and the largest centroid drift per epoch eats that gap. This
  is a negative result; Hamerly stays in the code as an exact check of Lloyd.
* **A training cap** (64 points per entry) cuts e-means' work to 1–4 % of Lloyd-25. On four scenes it
  costs 6–8 % loss. Since NEON made full training 3–19 s, the import does not use it.
* e-means pays a barrier per mini-batch. With an equal static work split, the S24 Ultra's two small
  cores made it 12–58 % slower per distance evaluation than Lloyd. A dynamic split removed that.
* The paper is a preprint. These results come from a trainer that implements its v1 (2026-11-06).
  v2 (2026-11-27) changes how dead entries are chosen and split (by removal cost, along the cluster's
  long axis). Measured on these palettes (2026-12-03, [sh1-palette-research.md](sh1-palette-research.md)
  §3.2 and §6): v2 lowers the loss by 4–10 % against v1 and takes e-means-3 below Lloyd-25 on every
  scene, but moves the home-view image by only −0.10 to +0.42 dB, as the section above would
  predict. Not adopted (owner, 2026-12-03): the trainer stays v1
  ([emeans-v2-revival.md](emeans-v2-revival.md)). The paper's own headline numbers
  (embedding datasets, 200–3,072 dimensions) are not reproduced here; only this palette task is.

Figures: `python scripts/plot_emeans.py`, regenerated from the committed CSVs. Renders:
`scripts/make_palette_media.py` (usage in its header). Dimension study: `scripts/palette_dims.py`
(dump, run, summary).
