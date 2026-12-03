# e-means paper v2: the new dead-cluster revival, measured and not adopted

PocketSplat trains each scene's SH 1 palette at import with e-means, a mini-batch k-means from a 2026
preprint (arXiv 2611.09501), for 3 epochs ([ADR-0017](decisions/ADR-0017-sh1-palette.md),
[e-means against Lloyd](e-means-vs-lloyd.md)). Our trainer implements **v1** of that paper
(2026-11-06). **v2** (2026-11-27) keeps the update rule, the step schedule and the scaling laws, and
replaces one part: how entries that have lost their points ("dead" clusters) are found and moved.
This page records how we compared the two on our palettes, what we found, and why we kept v1.

**The result in one paragraph.** v2 trains a clearly better palette. On six scenes, two palette
sizes and three seeds, its loss is **3.9–9.5 % lower** than v1's, the worst 0.1 % of splats get
**17–42 % less** error, and 3 epochs of e-means with v2 end below 25 epochs of Lloyd on every scene.
None of this is visible in the rendered image. At the view the app opens with, v2 changes PSNR
against the unpaletted render by **−0.10 to +0.42 dB**: about 0.1 dB either way on three of four
scenes. Its error maps look like v1's, and where they differ they differ no more than two seeds of
v1 do. Adopting v2 would mean changing the GPU shader that assigns splats to the palette, timing it
on the phones and changing the palettes of every new import, for no gain a user could see.
**Decision (owner, 2026-12-03): not adopted; the import keeps the v1 trainer.**

The research details are in [sh1-palette-research.md](sh1-palette-research.md) §3.2. The data are in
`benchmarks/palette-revival-9632b09-2026-12-03.csv` (training) and
`benchmarks/palette-revival-home-1a6d043-2026-12-03.csv` (images).

## 1. What v2 changes

Both versions check every 5 mini-batches for entries to revive. A revived entry is moved next to
a busy "donor" entry and takes half of its points.

| | v1 (our trainer) | v2 |
|---|---|---|
| Which entries are revived | those with less than a tenth of the mean mass | those whose **removal cost** is zero or below 0.3 × the median: the loss increase if the entry were deleted and its points went to their second-nearest entry |
| Donor | drawn at random, in proportion to mass | the entries with the longest **long axis**, a running estimate of each cluster's largest-variance direction |
| Gate | none: every candidate is moved | a move happens only if the donor's estimated split gain exceeds the candidate's removal cost |
| Placement | two near-identical copies of the donor (±2⁻⁷ relative) | the two half-means of the donor's cluster along its long axis |

The paper's argument for v2 is that selecting by mass cannot tell a small redundant entry from a
small entry that is the only one serving a rare, isolated group of points.

## 2. What we expected

The paper's own ablation (v2, Table 22; DEEP 1M, 96 dimensions, 16,384 entries) puts each of v2's
two parts at **0.15–0.19 %** of test loss. That is too small to matter for us. But our setting is
different: SH 1 vectors (9 numbers per splat), short runs (3 epochs) and few points per entry, so
the trainer revives entries every few batches. We listed what v2 could change for a palette:

* **Rare view-dependent colour.** A few splats with unusual view-dependence (a strong highlight)
  can lose their entry under v1 and snap to a distant one. The mean loss would hardly move, but the
  error would show as wrong highlights. The per-splat error tail and error maps would show it.
* **Compressed (SPZ) scenes**, whose colours sit on a lattice and leave many entries empty: revival
  matters most there.
* **Near-duplicate entries** left by v1's near-identical split, which waste palette.
* **Harmful moves**: v1 moves every candidate; v2 only when its gate expects a gain.

Before measuring we fixed the rule: adopt only if the error tail or the error maps improve
**visibly**; a mean-loss gain alone does not justify a change to the phone's shader.

## 3. How we measured

* **Training** (desktop, 108 runs): the six test scenes of the palette work (museum1, hornedlizard,
  beetle, truck, giraffes_statue, stump; 0.31–4.05 M splats), palettes of 4,096 and 16,384 entries,
  seeds 1–3, e-means 3 epochs, three arms: **v1**, **v2** and **off** (no revival). One trainer
  serves all three (`palettebench --revival v1|v2|off`). Its v1 arm reproduces the app's import
  palettes bit for bit. Its v2 follows the paper; where the paper leaves a rule open, it follows
  Faiss's reference code (`contrib/e_means`, MIT). Lloyd-25 (25 full passes) is the reference loss.
* **Images**: the four scenes with public licences, each at the palette size the app uses for it
  (16,384 up to 1 M splats, 4,096 above). v1 and v2 palettes for seeds 1–3 are rendered at the
  app's home view: 5 swings × 2 distances, 864 × 1872, the phone's portrait frame. Each is compared
  with the same splats rendered without a palette (direct SH 1). v2 palettes reach a pack through
  `splatconv pack --palette-entries`; that route turns v1's palette into a pack byte-identical to
  the app's.
* **Control**: two seeds of v1 against each other, to see how much any two palettes differ.

Training losses, error tails and counts do not depend on the machine. Laptop times are indicative
only.

## 4. The comparison: fit

At each scene's shipping palette size (seed means; spreads across seeds within ±0.4 points for the
loss and ±2.5 for the p99.9 tail). Loss is relative to Lloyd-25. p99.9 is the error of the worst
0.1 % of splats, also as the RMS colour change over all view directions in 8-bit levels:

| scene (entries) | loss / Lloyd-25: v1 · v2 · off | loss, v2 vs v1 | off vs v1 | p99.9, v2 vs v1 | p99.9 levels, v1 → v2 | empty entries: v1 · v2 · off |
|---|---|---|---|---|---|---|
| museum1 (16,384) | 0.984 · 0.911 · 0.968 | −7.4 % | −1.6 % | −40.9 % | 5.39 → 4.14 | 0 · 17 · 0 |
| hornedlizard (16,384) | 0.804 · 0.739 · 0.965 | −8.1 % | +20.0 % | −17.0 % | 5.28 → 4.81 | 881 · 12 · 3,363 |
| beetle (4,096) | 1.009 · 0.949 · 0.974 | −6.0 % | −3.5 % | −32.1 % | 10.44 → 8.60 | 0 · 0 · 7 |
| truck (4,096) | 1.006 · 0.957 · 0.976 | −4.8 % | −2.9 % | −29.5 % | 7.81 → 6.56 | 0 · 0 · 0 |
| giraffes_statue (4,096) | 0.990 · 0.945 · 0.979 | −4.6 % | −1.1 % | −20.6 % | 8.84 → 7.88 | 0 · 0 · 0 |
| stump (4,096) | 0.988 · 0.949 · 0.967 | −4.0 % | −2.1 % | −21.4 % | 7.16 → 6.34 | 0 · 0 · 0 |

At the other size the same holds: v2's loss is 3.9–9.5 % below v1's and its p99.9 17–42 % lower, on
all 12 scene and size combinations and every seed.

* **v2 is the better trainer on its own terms**, by far more than the paper's ablation suggested
  (a different dataset and metric). With v2, e-means-3 reaches 0.74–0.96 of Lloyd-25's loss; with
  v1, 0.80–1.01.
* **v1's revival often does harm.** No revival at all beats v1 on 10 of 12 combinations, by
  1.0–3.8 %. Of the entries v1 moves, 7–80 % are ones v2 would have kept: 68–80 % on beetle, truck,
  giraffes and stump at 4,096 entries. The exception is the compressed scene, hornedlizard: there
  revival itself is needed (without it 3,363 of 16,384 entries stay empty and the loss rises 20 %).
  v2 keeps that gain and leaves 12 entries empty where v1 leaves 881.
* **Near-duplicates** come from the data, not from v1's split. On giraffes at 16,384 entries, 983
  entries sit very close to another one under v1 and 1,063 without revival; v2 leaves 4.

## 5. The comparison: on screen

PSNR against direct SH 1, mean over the 10 home-view poses, three seeds:

| scene (entries) | v1 (seed range) | v2 (seed range) | v2 − v1 | worst pose, v1 → v2 |
|---|---|---|---|---|
| museum1 (16,384) | 48.59 (48.58–48.60) | 48.68 (48.66–48.69) | +0.09 dB | 48.19 → 48.29 |
| hornedlizard (16,384) | 48.55 (48.35–48.85) | 48.97 (48.68–49.23) | +0.42 dB | 47.60 → 48.09 |
| beetle (4,096) | 46.30 (46.26–46.33) | 46.20 (46.16–46.25) | −0.10 dB | 45.89 → 45.74 |
| giraffes_statue (4,096) | 46.03 (46.00–46.05) | 46.12 (46.08–46.17) | +0.09 dB | 45.44 → 45.51 |

The pixel tail: for each pixel, the largest channel difference from direct SH 1 in 8-bit levels.
Shares and p99.9 are means over poses and seeds; the last column is the largest error over all of
them:

| scene (entries) | pixels > 4 levels, v1 → v2 | pixels > 8 levels | p99.9 (levels) | largest pixel error |
|---|---|---|---|---|
| museum1 (16,384) | 0.053 → 0.038 % | 0.0000 → 0.0001 % | 4.0 → 4.0 | 11 → 14 |
| hornedlizard (16,384) | 0.469 → 0.394 % | 0.0014 → 0.0013 % | 5.4 → 5.2 | 15 → 16 |
| beetle (4,096) | 0.831 → 0.850 % | 0.0120 → 0.0095 % | 6.2 → 6.1 | 18 → 15 |
| giraffes_statue (4,096) | 1.620 → 1.408 % | 0.0122 → 0.0086 % | 7.0 → 6.7 | 16 → 17 |

What the figures below show: on the left the unpaletted render, then each palette's error per pixel
over it, on one shared colour scale. Below, two windows are chosen automatically: where v2 gains
most over v1, and where it loses most.

![v1 and v2 palettes against direct SH 1, hornedlizard 16,384 entries, home view](media/revival-hornedlizard-k16384-home.webp)

![The same for beetle, 4,096 entries (v2 0.10 dB worse over the 10 poses; at this pose 46.32 → 46.30 dB)](media/revival-beetle-k4096-home.webp)

The windows look like a verdict, with v2 ahead by 1.5–2.0 dB in one and behind by 0.5–3.2 dB in
the other. But the control shows two seeds of the *same* v1 trainer differing as much (+2.8 dB and
−1.9 dB):

![Control: two seeds of v1 against each other, giraffes_statue 4,096 entries](media/revival-control-giraffes_statue-k4096-home.webp)

So on screen: the error maps of v1 and v2 look alike. v2 has 13–29 % fewer pixels off by more than
4 levels on three of four scenes, but those are under 2 % of the frame, off by 4–8 levels out of
255, with no isolated hot pixels in either. On beetle v2 is consistently, if slightly, worse.

## 6. Our estimate: why the better fit does not show

* **The gain is small in dB to begin with.** The palette's error in the image sits at 46–49 dB
  against direct SH 1. If it fell in proportion to the loss, 4.6–8.1 % lower loss would be worth
  +0.20 to +0.37 dB. hornedlizard gets all of that (+0.42 dB), museum1 and giraffes about a third to
  a half (+0.09 dB), beetle none (−0.10 dB). Even a perfect transfer would be a few tenths of a dB,
  well below what shows on an error map (the 16,384-entry palette's +1 to +2.6 dB in
  [palette-size.md](palette-size.md) is the kind of gain that does).
* **Not because v2's gain lands on splats that do not show.** Weighting each splat's error by its
  opacity × footprint area gives loss ratios v2 / v1 of 0.88 (beetle), 0.95 (hornedlizard,
  giraffes) and 1.02 (museum1). Beetle has the largest weighted gain and the only image loss
  (`scripts/palette_weight_diag.py`).
* **The loss measures the wrong thing for one view.** It integrates the colour error over every
  direction and every splat. A view sees each splat from one direction, blended with many others,
  and only the splats in front of the camera. Beetle's departure is not explained further.
* **One side effect is negligible.** v2 keeps more extreme entries, so its packs quantize SH 1 with a
  7–17 % coarser step. That is about 0.002 RMS per coefficient against the palette's own 0.016,
  worth ~0.02 dB.

## 7. Why we did not move forward

1. **No visible gain.** By the rule fixed before measuring, the error maps had to improve visibly.
   They do not. The SH 1 error tail improves a lot (p99.9 −17 to −42 %), but that tail does not reach
   the screen beyond a 13–29 % thinner sliver of 4–8-level pixels.
2. **The cost is on the phone.** The import assigns training points to the palette on the phone's GPU
   ([sh1-palette-research.md](sh1-palette-research.md) §6, Phase 10). v2 needs every training
   point's distance to its second-nearest entry, so the GPU assignment shader would have to compute
   and return it. A shader change on the Adreno 750 needs phone timing before it ships
   (CLAUDE.md §5: the 750 has miscompiled shaders that looked harmless), and one more number per
   point adds traffic to every training batch. The trainer's state grows by ~0.6 MB at 16,384
   entries.
3. **Every new import would get a different palette.** That is a change to a shipping default
   (CLAUDE.md §9: an ADR amendment with measurements). Old packs would keep working, but there
   would be no visible improvement to show for it.
4. **Reproducibility.** v2 starts each entry's axis from a random Gaussian direction. The standard
   library's normal distribution differs between compilers, so the Windows viewer and the Android
   app would train different v2 palettes from the same seed unless we wrote our own sampler.

**What stays.** The v2 trainer and the tools stay in the repository for later palette studies
(`palettebench --revival`, `splatconv pack --palette-entries`, `scripts/palette_revival.py`,
`scripts/palette_home_ab.py --tag`, `scripts/palette_weight_diag.py`).

**What would reopen it.**
* A setting where palette error is visible. Candidates: SH 3 palettes (45 numbers per splat), where
  a palette leaves 21–27 % of the variance ([e-means against Lloyd](e-means-vs-lloyd.md), "Across
  dimensions"), or a smaller palette.
* A change to the GPU assignment shader for another reason, which would make d2 nearly free.
* An image test of "no revival". v1's revival does worse than none in loss on 10 of 12 combinations,
  but that was not measured in images. Not pursued here, because compressed scenes need revival.

## 8. Reproducing

```
# training matrix (desktop, ~2.5 h at 4 threads; resumable)
python scripts/palette_revival.py run --palettebench build/tools/palettebench/Release/palettebench.exe \
    --work bench-out/palette/sh1 --scenes museum1,hornedlizard,beetle,truck,giraffes_statue,stump \
    --k 4096,16384 --seed 1,2,3 --threads 4 --low-priority --csv palette-revival.csv
python scripts/palette_revival.py summary palette-revival.csv \
    --lloyd-csv docs/benchmarks/palette-trainers-1cdd4cc-2026-11-19.csv
# a v2 palette into a pack (v1 through the same route gives the app's pack byte for byte)
palettebench bench-out/palette/sh1/beetle.sh1 --revival v2 --trainer emeans --k 4096 --seed 1 \
    --threads 4 --write-palette beetle.k4096.v2.s1.sh1
splatconv pack data/derived/bench/beetle-full.sh1.ply beetle.k4096.v2.s1.pspk \
    --palette-entries beetle.k4096.v2.s1.sh1 --palette-snap --palette-threads 4
# home-view images: packs named <scene>.k<K>.<v1|v2>.s<seed>.pspk next to <scene>.direct.pspk
python scripts/palette_home_ab.py --exe build/desktop/Release/pocketsplat-desktop.exe --work <dir> \
    --scene beetle --k 4096 --tag v1 v2 --seed 1 2 3 --csv home.csv
```

The `.sh1` dumps are `palettebench <scene> --write-sh1` of the scenes in `data/manifest.json`
(`scripts/palette_trainers.py dump`). Scene licences: museum1 and hornedlizard MIT, beetle CC-BY,
giraffes_statue MIT; truck and stump (INRIA) appear as numbers only.
