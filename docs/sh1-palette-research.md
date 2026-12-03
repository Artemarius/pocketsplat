# SH 1 palette research: view-dependent colour at the SH 0 footprint

Status: **gate A passed** (2026-11-19, S29, §6); **gate B complete** (2026-11-20, S30, §3.1, §6:
e-means, 3 epochs); **gate C passed** (2026-11-24, S31, §6: pack v3, preprocess no slower than
direct SH 1 on both phones). Written 2026-11-19 against `212b91b` (v0.3.0); gate A
measured at `c6f0a7f`, phase B at `1cdd4cc`, phase C at `cd347ef`. Where the implementation departs from §2, §6 says so;
for e-means, §3.1. This note follows
the pattern of `coverage-mask-research.md`: the question, the design, the protocol, then results and
negative results as they are measured. Numbers enter this file only from committed CSVs.

## 1. The question

The app imports every scene at SH 1 (`sh_target = 1`), so user scenes are 40 B/splat packs, while the
real-time promise and the phone benchmarks are for SH 0 (28 B). The `sh1` array is one of the 12 B
per-splat arrays that set the Adreno 750's scene limit (ADR-0016), and at that limit it is a full
128 MB binding of its own.

Per-splat SH1 vectors are redundant across a scene. Can a shared palette of SH1 vectors, indexed by
16 bits per splat, give SH 1 image quality at the SH 0 footprint, and what does training that palette
cost at import on the phone?

| Pack | Per splat | At 1 M splats | At 11.18 M (750 limit) |
|---|---|---|---|
| SH 0 | 28 B | 28 MB | 313 MB |
| SH 1 direct (today) | 40 B | 40 MB | 447 MB |
| SH 1 palette (proposed) | 28 B | 28 MB + palette | 313 MB + palette |

A palette entry is 12 B (the current SH1 encoding), so 4,096 entries are 48 KB, 16,384 are 192 KB and
65,536 are 768 KB.

Prior art: codebooks for Gaussian attributes are established practice. Compact3D / CompGS
(https://arxiv.org/abs/2311.18159) vector-quantizes Gaussian parameters with k-means. Niedermayr et al.
(https://arxiv.org/abs/2401.02436) use sensitivity-aware clustering. PlayCanvas SOG stores an optional SH
palette with per-Gaussian labels
(https://developer.playcanvas.com/user-manual/gaussian-splatting/formats/sog/). The palette itself is not
new. What this work adds is the measurement on Adreno phones, and a comparison of trainers at a
dimension the newest one was not tested at (§3).

## 2. Design

### 2.1 Where the bits go

* **Index**: `scale_rot` word 2 is `snorm8(y) | snorm8(z)<<8` with the high 16 bits zero
  (`formats.md` §3). The palette index goes into those 16 bits. No per-splat array grows.
* **Palette**: stored in the existing `sh1` array and bound at the existing binding, with
  `palette_count` entries of 3 × u32 in today's encoding (9 × snorm8 of `sh[k] / sh1_scale`). The
  preprocess shader already reads word 2, so palette mode changes one index: it reads `sh1[3 * (w2 >> 16)]`
  where it now reads `sh1[3 * idx]`. The decode is unchanged.
* **Header**: `kPackVersion` 2 → 3. The 4 reserved bytes at offset 28 are also wanted for the
  antialiased flag (open question in the roadmap), so they are split: low 24 bits `palette_count`
  (0 = direct SH 1), high 8 bits flags. Version 2 packs are rejected at load as before; scenes are
  re-imported. *Implemented differently (S31):* a v2 pack wrote zero in word 28 and in word 2's
  high 16 bits, so it is byte for byte a v3 pack without a palette; readers accept it as one and
  nothing needs re-importing (`formats.md` §3). v1 stays rejected.
* **`subset_pack`** copies `scale_rot` words, so indices survive; the palette is kept whole.
* **Coverage sidecar**: unaffected (bound to positions).
* The direct SH 1 pack stays. It is the quality reference and the fallback.

### 2.2 Training

Clustering runs on the float SH1 coefficients (9-D, coefficient-major) before snorm8 quantization, in
`splatcore`, on the CPU, inside the import's pack stage. The palette is trained once per import and
written into the `.pspk`.

Module `splatcore/palette.h`:

```
enum class PaletteTrainer { kLloyd, kEMeans };
struct PaletteParams { std::uint32_t k; std::uint32_t epochs; PaletteTrainer trainer;
                       std::uint64_t seed; std::uint32_t train_cap; };   // train_cap 0 = all splats
struct PaletteStats  { double mse; std::uint32_t dead; double used_entropy;
                       std::uint32_t epochs_run; double wall_ms; };
struct Sh1Palette    { std::vector<float> centroids;        // 9 * k
                       std::vector<std::uint16_t> labels;   // count
                       PaletteStats stats; };
Result<Sh1Palette> train_sh1_palette(const SplatCloud& cloud, const PaletteParams& params);
```

* One assignment kernel (`‖x‖² − 2 x·c + ‖c‖²`, argmin over k) shared by every trainer, so a comparison
  isolates the update rule. `std::thread`, no new dependency, written to auto-vectorise under MSVC,
  clang and the NDK's clang.
* Deterministic for a fixed seed and thread count.
* The import progress callback and cancellation apply between epochs.

### 2.3 Measuring quality before changing the format

Phase A needs no pack or shader change. `splatconv pack --sh1-palette K` trains a palette, replaces
each splat's SH1 by its centroid and writes an ordinary direct SH 1 pack (version 2). The existing
renderer and the `quality_ab.py` machinery then give the image-quality price of the palette. The
format and shader work happens only if that price is acceptable.

## 3. Trainers

**Lloyd** is the baseline: random initialisation from data points, full passes, empty clusters refilled
by splitting the largest.

**e-means** (Meta FAIR, arXiv 2611.09501 v1, 2026-11-06; https://e-means.github.io/; reference code in
the Faiss repository under `contrib/e_means`) is a mini-batch k-means with exponential-moving-average
updates. v1 reports beating Flash-KMeans' 25-epoch loss in 1.4 to 2.6 epochs on embedding datasets
(Section 4.3), CPU wall-clock 9.0–15.0× faster than Faiss's Lloyd to the same loss (Table 11) and far
fewer dead clusters. These are the authors' numbers from a preprint, not reproduced here. (This note
said "8 to 15×" until 2026-12-03; the 8.0× in that table is a GPU figure against Flash-KMeans.) v2
changes the revival and the headline numbers: §3.2.

What is open for our case:

* The paper validates on embeddings of 200 to 3,072 dimensions. **SH1 is 9-D.** Nothing published says
  the epoch advantage holds there.
* Points per centroid. The app's default import budget is 1 M splats: k = 16,384 gives about 61 points
  per centroid (the paper's main ablation ratio), k = 65,536 only 15. Large "all" imports (up to
  11.18 M) support k = 65,536.
* At low dimension, bound-based exact accelerations of Lloyd (Hamerly, Elkan) are strong and are
  not what the paper compares against. An honest comparison at d = 9 should include one.
* A training subsample (a cap on points per centroid) is common practice and shortens every trainer.
  It is a configuration of the comparison, not an afterthought.

Summary of the method, as a reading aid only. **Implement from the paper, not from this list:**

* Per cluster, an EMA count `N_j` and an EMA sum `S_j`; the centroid is `S_j / N_j`.
* Per mini-batch: assign, accumulate batch counts `n_j` and sums `s_j`, then
  `N_j ← γ N_j + (1 − γ) n_j`, `S_j ← γ S_j + (1 − γ) s_j`, step `α = 1 − γ`.
* Initialisation `N_j = 1e-10`, `S_j = N_j · c_j⁽⁰⁾` from random data points.
* Cosine step schedule from `α₀` down to `0.1 · α₀` over all updates.
* Batch size and `α₀` from scaling laws in (n, k, epochs). **The formulas are in the paper's appendix
  and are not reproduced in this note.**
* Dead-cluster revival every 5 batches: clusters under 0.1 × the mean count are rebuilt by splitting a
  donor.
* Final centroids are the means of the last epoch's assignments.

Licence: Faiss is MIT, so its `contrib/e_means` may be read for constants. The licence header of that
directory is confirmed before anyone reads it, per ADR-0005, and no code is copied.

### 3.1 What was implemented (S30)

Licence check (2026-11-19): `contrib/e_means/e_means.py` and `base.py` carry Meta's MIT header and
refer to the repository's MIT `LICENSE`. The directory has no licence file of its own. One GPU
file there, `cute_kernel.py`, adapts Apache-2.0 code from QuACK; it was not read and is not needed.
The paper itself is CC BY 4.0. The two MIT files were read for constants and for points the paper
leaves open, described in prose; no code was copied.

`splatcore/palette.cpp` has three trainers over one assignment kernel and one worker pool:

* **Lloyd** as in Phase A.
* **Hamerly** (G. Hamerly, "Making k-means even faster", SDM 2010): Lloyd's iterations with one
  upper and one lower bound per point. Each centroid's distance to its nearest other centroid gives a
  second lower bound. The skip test carries a slack for the float error of the kernel's scores, so a
  skipped point is one the kernel would have labelled the same. Same update step, same ranges, same
  summation order: labels and centroids equal Lloyd's bit for bit (unit test).
* **e-means**, from the paper's Algorithm 1, Eq. 2–8 and Table 2. Where the paper is silent or the
  implementation departs from it:

| Point | Paper | Here |
|---|---|---|
| Batch law | Undivided law for n ≤ 2 M, "knee / 8" above | Knee / 8 at every n: the reference code picks it for d ≤ 16, and d = 9. Table 2's constants (0.0044 k^0.13 n^0.88 T^0.81); the reference code's refit differs in the third digit |
| Batch rounding | Nearest power of two, capped at n | The same; "nearest" by ratio, ties up (as the reference code) |
| α0 | Eq. 6 with B | From the final, rounded B (the reference code does the same) |
| Updates per epoch | M = T·⌊n/B⌋ | ⌈n/B⌉: the last partial batch is kept, so every point is in the last-epoch mean |
| Schedule counter | t = 0 … M − 1 | The same; the first update uses α0 |
| Initial N | 1e-10 | 1e-10 (the reference code: 2^-16) |
| N, S precision | fp32 | double, so untouched clusters can decay for thousands of steps |
| Split δ | bf16 machine epsilon | 2^-7, multiplicative, alternating signs per coordinate (the reference code: 1e-4). An all-zero donor gets an additive offset |
| Donors | Among all clusters, ∝ N, without replacement | Among live clusters only (N ≥ τ), ∝ N, Efraimidis–Spirakis keys |
| Revival | Every 5 batches | The same, also in the last epoch |
| Labels returned | Last-epoch assignments | A full assignment of every splat against the final palette, as for the other trainers (needed with a training cap anyway). It is in `wall_ms`, not in `train_ms` or `pairs` |
| Epochs | Fractional allowed | Integers only |

The laws were fitted at d = 96 with n/k ≥ 8. Here d = 9; museum1 at k 65,536 (4.8 points per entry)
would be outside the fitted range too, and that size is no longer swept.

Work is counted as point–centroid distance pairs, which do not depend on the machine: Lloyd evaluates
m·k per epoch, e-means m·k per epoch in batches, Hamerly m·k in its first epoch, then k² for the
centroid distances plus k per point it cannot skip.

### 3.2 Paper v2 (2026-11-27): revival by removal cost

The trainer in §3.1 implements **v1** of the paper (arXiv 2611.09501v1, 2026-11-06). Every e-means
number in this note, in [e-means-vs-lloyd.md](e-means-vs-lloyd.md), in
[palette-size.md](palette-size.md) and behind ADR-0017 comes from that trainer. v2 (2026-11-27,
same arXiv id, no change log) keeps Eq. 2–7, the cosine schedule, the scaling laws (Table 2
unchanged) and the initialisation. Its algorithmic change to the trainer is the dead-cluster
revival (Section 4.1, Appendix J). Read 2026-12-03 from the arXiv HTML of both versions.

| | v1 (what we run) | v2 |
|---|---|---|
| Check | every 5 batches | every F = 5 batches |
| Candidates | N_j < τ · mean N, τ = 0.1 (mass) | removal cost R_i = 0 or R_i < τ_R · median R, τ_R = 0.3, lowest cost first |
| Removal cost | — | EMA of Σ (d2 − d1) over the cluster's batch points (Eq. 17): squared distance to the second-nearest centroid minus to the nearest, i.e. the loss increase if the centroid were deleted |
| Donor | drawn ∝ N without replacement (we: among live clusters) | non-candidates by decreasing ‖U_j‖, where U_j is an EMA of the cluster's largest-variance direction (Oja's rule, Eq. 18) |
| Gate | none: every candidate is moved | a pair moves only if (2/π)‖U_j‖ > R_i (the donor's estimated split gain exceeds the candidate's removal cost); revival stops at the first pair that fails |
| Split | c_j ⊙ (1 ± δ), δ = bf16 epsilon (Eq. 8): two near-identical copies | c_j ± s_j u_j, s_j = √(2‖U_j‖ / (π N_j)) (Eq. 19): the two half-means of a Gaussian along its long axis |
| Last epoch | not specified | points made stale by a late revival are relabelled (Algorithm 1, line 12) |

v2's stated reason (Appendix J, citing Weiss 2026): selection by mass cannot tell a small redundant
cluster from a small cluster that covers a rare, isolated group, so v1 "repeatedly removed
non-redundant centroids".

**The paper's own size of the effect is small.** In v2's revival ablation (Table 22, DEEP 1M,
d = 96, k = 16,384) the full v2 revival reaches test MSE 0.38630 with 13 dead clusters. Changing
one part back gives 0.38705 for mass-based candidates and 0.38689 for the ε split: each part is
worth 0.15–0.19 %. Comparisons across the two versions' tables are not clean: the "no revival" arm
itself moved from 0.39448 to 0.39613 between v1 and v2. v2's faster headline (0.7–1.6 epochs to
beat Flash-KMeans at 25 epochs, against v1's 1.4–2.6) also comes with new baseline versions (Faiss
1.12.0 in v1, 1.14.3 and 1.16.0 in v2) and changed baseline numbers, so it cannot be put down to
the revival alone.

**What it could change for SH 1 palettes** (analysis, not measured):

* **Rare view-dependent colour.** The candidates v2 protects are small clusters far from every
  other entry. In an SH 1 palette those are the few splats with unusual view-dependence (a strong
  highlight, a colour that flips with the angle). v1 can take their entry away when its mass falls
  below a tenth of the mean; those splats then snap to a distant entry. The mean loss barely moves,
  but the error lands on a few splats and could show as lost or wrong highlights. None of our
  metrics would see it: the loss is a mean, "dead" counts only empty entries, and the image tests
  report PSNR over the whole frame. The per-splat error tail (p99, p99.9) and error maps would.
* **SPZ lattices keep their benefit.** hornedlizard's quantized SH 1 (106 K distinct vectors among
  765 K splats) is where v1's revival beat Lloyd-25 by 12 % (§6, Phase B), against a Lloyd that
  left 245 of 4,096 entries empty. An empty cluster has R = 0, which v2 always treats as a
  candidate, so v2 should keep most of that gain. (Which entries v1 actually revived there was not
  recorded.)
* **Splits that separate at once.** v1's ε split leaves two copies at ±2^-7 of the donor (2^-6
  apart, relative) that must drift apart through later updates. Our runs have few updates (3 epochs of n/B batches, B from
  1,024 to 32,768) and a step that anneals to a tenth, so a late split can stay a near-duplicate
  pair: wasted palette that the "dead" count does not show. v2 places the two entries ±s_j along the
  donor's long axis immediately.
* **No harmful revival.** v1 revives every candidate. v2's gate moves a centroid only when the
  split is estimated to gain more than the removal costs.
* **Last epoch.** Our import assigns every splat to the finished palette afterwards (§3.1), so v2's
  relabelling rule does not apply here. One difference remains: when a split happens in the last
  epoch, our last-epoch sums mix the points assigned before and after the split; Faiss's reference
  clears them (so does the port below).

**What adopting it would cost.** v2 needs, for every batch point, the squared distance to the
second-nearest entry as well as the nearest. The CPU kernel can track a second best in two scalars.
The GPU assignment (§6, Phase 10) returns labels only, so its shader variants would have to return
d1 and d2 (or reduce R on the GPU): a shader change, which needs phone timing, with the second
best kept in scalars because of the Adreno 750's per-invocation-array trap (CLAUDE.md §5). The state grows by one
float R and nine floats U per entry, about 0.6 MB at 16,384 entries. The pack format does not
change, and existing packs stay valid; new imports would get different palettes, which needs an
ADR-0017 amendment with measurements (CLAUDE.md §9).

**Prior art in the owner's code.** A k-means port of this trainer in another, private project of
the same author (from commit 296b213, MIT) already implements the v2 revival, reading Faiss's
`contrib/e_means` for the constants v2 leaves open: R and U start at zero, each axis starts as a
random unit vector, donors need N > 0, a candidate with R ≤ 0 always moves, and a last-epoch split
clears both clusters' last-epoch sums. It is a starting point for a port back; being the same
author's MIT code, it needs no third-party licence entry.

**That port's measurements (2026-12-03, unpublished: a vocabulary study on 64-dimensional
feature descriptors on the unit sphere, n ≈ 186–200 K, three seeds).** With the v2 revival,
e-means-3 reaches 0.987 and 0.995 of Lloyd-25's loss at k 4,096 (two descriptor sets) and 0.950
and 0.962 at k 16,384; without revival 1.005 / 0.998 and 0.986 / 0.979. Revival is worth 0.3–3.6 %
of loss there, more at the larger k (about 11 points per centroid at 16,384). The study has no v1
arm, so it shows that v2's revival works, not that it beats v1's. The paper's ablation puts the
v1→v2 difference at a few tenths of a percent and revival against none at 2–3 %; the step from v1
to v2 is the smaller of the two effects, and the one our study would measure.

**Measurement (desktop study, run 2026-12-03, S40; results in §6, "Phase 13").** In short: v2 fits
the SH 1 vectors much better than v1 (loss −3.9 to −9.5 %, p99.9 error −17 to −42 %, below Lloyd-25
everywhere), far more than the paper's ablation suggests, and v1's revival does worse than no
revival on 10 of 12 scene and size cells. On screen none of it shows: at the home view v2 moves PSNR
by −0.10 to +0.42 dB (about 0.1 dB either way on three scenes), and the error maps differ no more
than two seeds of v1 do. Recommendation: do not adopt; the shipping trainer stays v1 unless the
owner decides otherwise.
The plan as run:

1. `palettebench`: a `--revival v1|v2|off` option in the d-generic trainer; the shipping trainer
   stays untouched until the study decides. All three arms, so the v1→v2 step is measured, not
   only revival against none (the arm that port's study lacks).
2. The six Phase B scenes, k 4,096 and 16,384, three seeds, e-means 3 epochs. Report loss against
   Lloyd-25, dead entries, a new **near-duplicate count** (entries closer to another entry than a
   small fraction of the median nearest-entry distance), revivals per epoch, and the **per-splat
   error tail** (p99, p99.9 of ‖SH1 − entry‖²).
3. Images at the home view: v1 palette, v2 palette and direct SH 1, with error maps and data-chosen
   crops where v1 and v2 differ most.
4. Decision: adopt (with the CPU and GPU kernels, phone timing and an ADR-0017 amendment) only if
   the error tail or the error maps improve visibly; a mean-loss gain of a few tenths of a percent
   alone does not justify a shader change. Otherwise record a negative result.

Implementation notes. v2 follows the paper (Eqs. 17–19) and, where the paper leaves a rule open,
Faiss `contrib/e_means` (MIT): R and U start at zero and each axis as a random unit vector, R ≤ 0
is always a candidate and always passes the gate, donors need mass > 0 and exclude every
candidate, the i-th candidate pairs with the i-th donor, s uses the donor's mass before halving,
both halves take half of the donor's R and U, and a split in the last epoch clears both entries'
last-epoch sums (Faiss's route without handover). The kernels return the second-best score, so R
costs no extra pass (d2 − d1 = 2 (s2 − s1)). v2's axes come from their own random stream, so v2 and
off share the initialisation and every shuffle; v1 draws its donors from the shared stream, as
production does, so v1 against v2 is read against the seed spread. `std::normal_distribution`
differs between standard libraries, so v2 palettes differ slightly between MSVC and libstdc++ builds
(v1 and off do not).

## 4. Protocol

Scenes (SH 3 sources truncated to SH 1 by the normal import path):

* Shown and quoted publicly: museum1.sh1 (321 K, MIT), hornedlizard (786 K, MIT), beetle (2.07 M,
  CC-BY), giraffes_statue (3.0 M, MIT).
* Numbers only, never imagery: INRIA truck, stump, bicycle.
* Tiled stress scenes are never used for image-quality claims.

Image quality: phone-sized offscreen renders (864 × 1872) at the `quality_ab.py` poses, 32-bit keys, no
contribution cull. Reference = the direct SH 1 pack. Reported per scene: PSNR and the share of pixels
moved by more than 2 LSB, for (a) the SH 0 pack, (b) each palette size, plus (c) the reference
re-rendered (`@repeat`) as the noise floor.

Palette sizes: 1,024, 4,096, 16,384, 65,536. Five seeds each.

Trainer comparison (Phase B): Lloyd at 10 and 25 epochs, Lloyd with a bound-based acceleration,
e-means at 3 and 5 epochs, each with and without a training cap. Reported: MSE in SH1 space, dead
codes, used-code entropy, wall time, and wall time to reach the Lloyd-25 loss. Losses, dead codes and
entropy can come from the desktop, since they don't depend on the machine. **Wall times come from
the S24 Ultra** (CLAUDE.md §7; the owner approves each run): a headless trainer bench pushed to
`/data/local/tmp` like `sortbench`, fixed thread count, phone cool and unplugged, with clock and
thermal status logged.

Cost on the phone (Phase C): added import time on the S24 Ultra and S25 Ultra per scene and budget,
against the current import time of the same scene; preprocess-pass GPU time and frame rate, palette
pack against direct SH 1 pack and SH 0 pack, with the standard cold and 5-minute protocol; resident
memory from `dumpsys meminfo`.

Every run is a CSV under `benchmarks/` with device, build hash, scene and method, a summary sentence
in `benchmarks/README.md`, and a row in the negative-results log for anything that was slower or worse.

## 5. Phases and gates

**Phase A. Is the palette worth having? (desktop only)**
Palette module with the Lloyd trainer, `splatconv pack --sh1-palette`, quality table.
Gate A: at some k ≤ 16,384, palette against direct SH 1 reaches the repository's quantization bar
(PSNR ≥ 40 dB, `CLAUDE.md` §7) on the public scenes, on scenes where SH 0 does not already reach it.
If SH 0 itself is within the noise floor of SH 1 everywhere, or the palette misses the bar at every
size, the work stops here and is written up as a negative result.

**Phase B. Trainers (desktop only).**
e-means from the paper, a bound-accelerated Lloyd, the comparison of §4.
Gate B: the table is complete, whichever trainer wins.

**Phase C. Format, shader, phone.**
Pack version 3, palette mode in preprocess, byte-exact and golden tests, `formats.md`, then the phone
measurements. The ADR is filed as proposed once these numbers exist.
Gate C: on both phones, the palette pack's preprocess time is no worse than the direct SH 1 pack's,
and the added import time is recorded for the default 1 M budget and for an "all" import.

**Stretch.** fp16 palette entries (the palette is small enough that entries could be stored more
precisely than snorm8 at no per-splat cost); importance-weighted training; a Vulkan compute
assignment pass if CPU training at import turns out too slow on the phones.

## 6. Results

### Gate A: image quality (desktop, 2026-11-19)

Source: `benchmarks/palette-quality-c6f0a7f-2026-11-19.csv` (`scripts/palette_ab.py`). PSNR in dB,
minimum over the six `quality_ab.py` poses (mean in brackets), against the direct SH 1 pack at
864 × 1872, 32-bit keys, no contribution cull. Lloyd 25 epochs, seed 1, one seed per cell.

| Scene | Splats | SH 0 | k 1,024 | k 4,096 | k 16,384 | k 65,536 | Noise floor |
|---|---|---|---|---|---|---|---|
| museum1.sh1 | 314,457 | 33.8 (35.6) | 46.2 (48.6) | 47.6 (50.0) | 48.8 (51.2) | 50.2 (52.6) | 92.0 |
| hornedlizard | 764,985 | 35.3 (37.4) | 48.8 (49.6) | 51.3 (52.2) | 52.8 (53.6) | 54.6 (55.9) | 101.2 |
| beetle | 1,681,983 | 29.7 (36.5) | 46.1 (48.9) | 47.5 (50.1) | 49.9 (51.8) | 51.2 (53.1) | 75.1 |
| giraffes_statue | 2,880,821 | 29.6 (35.1) | 40.6 (45.6) | 42.6 (47.4) | 46.9 (49.2) | 46.3 (50.1) | 78.4 |
| truck (INRIA) | 1,653,927 | 38.0 (40.2) | 50.8 (51.8) | 51.8 (53.2) | 53.1 (54.4) | 54.2 (55.6) | 89.2 |
| stump (INRIA) | 4,049,567 | 38.7 (40.3) | 51.6 (52.5) | 52.7 (53.8) | 53.8 (54.8) | 54.6 (55.7) | 83.8 |

Training wall time, Lloyd 25 epochs, on the shared dev laptop (seconds; threads in brackets).
**Indicative only, not used for any decision**: the laptop ran other projects' jobs during the
sweep. Timings that count come from the S24 Ultra (§4).

| Scene | k 1,024 | k 4,096 | k 16,384 | k 65,536 |
|---|---|---|---|---|
| museum1.sh1 | 2.6 (12) | 9.1 (12) | 41 (12) | 98 (12, 14 epochs) |
| hornedlizard | 5.3 (12) | 21 (12) | 96 (12) | 420 (12) |
| beetle | 12 (12) | 50 (12) | 226 (12) | 917 (12) |
| giraffes_statue | 20 (12) | 84 (12) | 704 (4) | 3,181 (4) |
| truck | 12 (12) | 49 (12) | 236 (12) | 889 (12) |
| stump | 39 (4) | 167 (4) | 731 (4) | 3,054 (4) |

Verdict against gate A:

* SH 0 is below the 40 dB bar on every scene (minimum 29.6–38.7 dB). SH 1 matters most on
  giraffes_statue, beetle and museum1; truck and stump sit at the bar on average (40.2–40.3 dB mean)
  and fall below it at their worst poses.
* The smallest palette tried, 1,024 entries (12 KB), reaches 40 dB on all six scenes. giraffes_statue
  has the thinnest margin: 40.6 dB at 1,024, 42.6 at 4,096, 46.9 at 16,384. The rest are at 46.1 dB or
  more at 1,024. Gate A passes at every k ≤ 16,384.
* Each ×4 in entries gains 0.8–2.5 dB at the worst pose. giraffes_statue is the exception: +2.0 and
  +4.3 dB, then −0.6 dB from 16,384 to 65,536 (one seed; its mean rises by 0.9 dB).
* The question moves to training cost. Plain Lloyd is n · k · 9 multiply-adds per epoch: 3.7e10 for
  a 1 M import at k 4,096, 9.2e11 over 25 epochs. On the laptop it took 9–167 s per scene (indicative only).
  Phase B (trainers, training cap) is where the work is; it gets its timings from the S24 Ultra.

Deviations from §2 and facts found on the way:

* **Kernel.** The assignment kernel is explicit SSE2 on x86-64, not auto-vectorized code (negative
  result below). It sums the dot product as a tree in the same order as the portable loop, which
  arm64 uses until a NEON kernel can be tested on a phone (Phase C). Throughput: count × k ×
  (epochs + 1) pairs at 3.0–3.9 G pairs/s on 12 threads and 1.5–2.8 on 4. The laptop CPU ran at
  ~2.6 GHz. The 12-thread runs shared the CPU with another project's jobs; the 4-thread runs were at
  idle priority.
* **Lloyd details** (`splatcore/palette.cpp`): there is no split after the last update, so the
  returned palette is always cluster means. Lloyd stops early when no label changes. The labels are
  a final assignment of every splat against the trained palette.
* **Distinct vectors.** SPZ-imported scenes carry far fewer distinct SH1 vectors: hornedlizard has
  106,045 distinct snorm8 vectors among 764,985 splats, so 25,896 of 65,536 entries stay unused.
  museum1, truck and giraffes_statue have 85–100 % distinct.
* **Scale.** `sh1_scale` of a palette pack is the max-abs over the palette, never larger than the
  direct pack's. Snapping to centroids shrinks extremes, so snorm8 steps get finer.
* **Format, for Phase C.** `subset_pack` copies `sh1` per kept splat today. In palette mode it has
  to keep the palette whole instead (§2.1 assumed this happens by itself). `pack_test` pins
  `scale_rot` word 2 to zero for its test splat. The palette saves memory but does not raise the
  Adreno 750's 11.18 M splat limit, since `positions` and `scale_rot` are 12 B per splat too.

### Phase B: trainers, losses and work (desktop, 2026-11-19)

Source: `benchmarks/palette-trainers-1cdd4cc-2026-11-19.csv` (`scripts/palette_trainers.py`,
`tools/palettebench`), the six scenes of gate A as `splatconv pack` trains on them. k 4,096 with
seeds 1–5, with and without a training cap of 64 points per entry; k 1,024 and 16,384 with seed 1.
Hamerly runs give Lloyd's losses (identical iterations). Loss is the MSE of every splat against its
nearest entry, relative to Lloyd-25 with the same seed. Work is distance pairs during training,
relative to Lloyd-25. Laptop wall times are in the CSV, indicative only.

k 4,096, no cap, mean of 5 seeds (worst seed in brackets):

| Scene | Lloyd-3 | Lloyd-10 | e-means-1 | e-means-2 | e-means-3 | e-means-5 | Dead: Lloyd-25 / e-means-5 |
|---|---|---|---|---|---|---|---|
| museum1.sh1 | 1.077 | 1.021 | 1.054 | 1.011 | 0.998 (1.000) | 0.987 (0.989) | 0 / 0 |
| hornedlizard | 1.083 | 1.006 | 0.950 | 0.893 | 0.883 (0.889) | 0.881 (0.885) | 245 / 1.6 |
| beetle | 1.128 | 1.043 | 1.076 | 1.021 | 1.009 (1.011) | 0.997 (1.000) | 0 / 0 |
| giraffes_statue | 1.099 | 1.033 | 1.037 | 1.001 | 0.990 (0.993) | 0.979 (0.981) | 0 / 0 |
| truck | 1.125 | 1.041 | 1.066 | 1.017 | 1.005 (1.007) | 0.996 (0.997) | 0 / 0 |
| stump | 1.124 | 1.044 | 1.041 | 0.999 | 0.988 (0.992) | 0.979 (0.983) | 0 / 0 |
| Work vs Lloyd-25 | 0.12 | 0.40 | 0.04 | 0.08 | 0.12 | 0.20 | |

* **e-means reaches the Lloyd-25 loss in 3 epochs on four scenes and in 5 on all six**, on every
  seed: an eighth to a fifth of the distance work, plus one final assignment pass that every trainer
  pays. With that pass counted, e-means-3 costs 4/26 of Lloyd-25.
* **At equal work e-means wins clearly**: e-means-3 is 7–18 % below Lloyd-3 on every scene. The
  paper's advantage carries over to d = 9, which it did not test.
* **hornedlizard** (an SPZ import: 106 K distinct snorm8 SH1 vectors among 765 K splats) is where
  the revival matters. Lloyd leaves 245 of 4,096 entries without a splat; e-means-5 leaves 1.6, and
  its loss is 12 % below Lloyd-25. At k 16,384: 2,718 dead entries for Lloyd-25, 643 for e-means-5,
  loss 0.78 of Lloyd-25.
* Other sizes (seed 1): e-means-3 is 0.93–1.01 of Lloyd-25 at k 1,024 and 0.81–1.01 at k 16,384;
  e-means-5 is 0.94–1.01 and 0.78–0.99. Over all runs the scaling laws gave batches of
  1,024–32,768 and α0 = 0.016–0.35. They worked as published, with no tuning.
* **Hamerly saves 6–30 % of the distance work** at k 4,096 (25 epochs: 0.70 of Lloyd's pairs on
  hornedlizard, 0.89–0.94 elsewhere), 10–36 % at k 1,024, and 4–25 % at k 16,384. A negative result
  (§7).
* **Training cap of 64 points per entry** (262,144 at k 4,096): e-means-3 does 0.8–4 % of the
  Lloyd-25 work (museum1, barely capped, 10 %), but its loss is 1.06–1.08 of Lloyd-25 on beetle, giraffes_statue, truck and stump
  (museum1, barely capped, 1.008; hornedlizard 0.91). Capped Lloyd-25 is 1.07–1.08. The cap trades
  5–8 % loss for training work; whether that costs image quality is not measured yet.

Image check (`benchmarks/palette-quality-emeans-4cee8a0-2026-11-20.csv`, gate A protocol, seed 1):
e-means-3 palettes at k 4,096 render at 41.8 dB min / 47.0 mean on giraffes_statue (Lloyd-25: 42.6 /
47.4) and 52.4 / 53.1 on hornedlizard (Lloyd-25: 51.3 / 52.2). Both are above 40 dB. On giraffes_statue
the worst pose is 0.8 dB lower although the SH1-space loss is 1 % lower: the loss ranks palettes,
but it does not fix the worst-pose PSNR to a fraction of a dB.

### Phase B: wall times on the phones (2026-11-20)

Sources: `benchmarks/palette-trainers-s24u-e87cf48-2026-11-20.csv` (**S24 Ultra: the deciding
numbers**, CLAUDE.md §7) and `benchmarks/palette-trainers-s25u-e87cf48-2026-11-20.csv` (S25 Ultra,
second phone). The same palettebench binary (arm64, the portable scalar kernel: no NEON yet), 8 threads,
k 4,096, seed 1. Phones unplugged on Wi-Fi adb, heads-up notifications off, and every run started
from skin ≤ 32 °C. Do Not Disturb was on for the S25U run and for the first six S24U runs; after
that the owner ruled it out for good. Training and total time in seconds; total = training plus the
final assignment of every splat. Both phones produced identical losses and dead counts.

| Scene | Run | S24U training | S24U total | S25U training | S25U total | Loss vs Lloyd-25 | Dead |
|---|---|---|---|---|---|---|---|
| hornedlizard (765 K) | Lloyd-25 | 83.6 | 87.3 | 56.2 | 59.0 | 1.000 | 243 |
| | Hamerly-25 | 66.5 | 70.1 | 46.1 | 48.2 | 1.000 | 243 |
| | Lloyd-3 | 7.9 | 10.8 | 5.3 | 7.3 | 1.082 | 409 |
| | e-means-3 | 12.5 | 15.4 | 6.7 | 8.7 | 0.879 | 5 |
| | e-means-5 | 17.8 | 20.7 | 11.7 | 14.2 | 0.880 | 2 |
| | e-means-3, cap 64 | 4.8 | 7.7 | 2.5 | 4.3 | 0.914 | 26 |
| stump (4.05 M) | Lloyd-3 | 51.5 | 70.6 | 36.7 | 50.0 | 1.117 | 0 |
| | e-means-3 | 57.5 | 76.3 | 42.6 | 55.6 | 0.990 | 0 |
| | e-means-5 | 95.1 | 114.4 | 74.5 | 88.9 | 0.983 | 0 |
| | e-means-3, cap 64 | 5.0 | 20.9 | 2.5 | 16.4 | 1.081 | 0 |

Loss is the phone's own MSE relative to Lloyd-25 with seed 1: the phone's run for hornedlizard, the
desktop's for stump, where Lloyd-25 was not run on the phone. Phone and desktop runs are not bit-identical.
The phone's Lloyd-25 loss on hornedlizard is 0.03 % below the desktop's, most likely because
arm64 clang contracts multiply-adds into FMAs (`-ffp-contract=on` by default), so near-ties break
differently. Each platform is deterministic on its own. Phase C must not assume identical palettes
across platforms: a test that pins a palette needs `-ffp-contract=off` or a tolerance.

* **On the bundled-sample-sized scene, e-means-3 trains a better palette than Lloyd-25 in a sixth of
  the time**: 15.4 s against 87.3 s on the S24U (5.7×), 8.7 s against 59.0 s on the S25U. Hamerly-25
  is 18–20 % faster than Lloyd-25 on the two phones, for 29 % fewer pairs.
* The scalar kernel runs at 0.8–0.95 G pairs/s on the S24U and 1.2–1.4 on the S25U, on 8 threads.
  Every trainer is bound by n·k·passes. For an "all" import of 4 M splats, the final assignment
  alone takes 16–19 s on the S24U, and e-means-3 takes 76 s in total. The cap removes the training
  (5 s) but not that pass. A NEON kernel (Phase C) is the next lever.
* At equal pairs, e-means' training takes 12–58 % longer than Lloyd's on the S24U (12.5 vs 7.9 s on
  hornedlizard, 57.5 vs 51.5 s on stump), and 16–26 % longer on the S25U. On the laptop the
  difference was within noise. Suspect: e-means waits at a barrier after every mini-batch, and the
  equal static split makes each batch wait for its slowest core. The S24U's two little A520
  cores make that worse than the S25U's six equal performance cores. Lloyd pays the same wait once per epoch.
  A dynamic work split is the fix to try in Phase C.
* Thermal status stayed 0 on the S24U, with skin up to 39.4 °C after the long runs. On the S25U it
  reached LIGHT once, at the end of stump's Lloyd-3; its skin readings stepped by up to 8 °C within
  a run, which is the sensor behaviour noted in CLAUDE.md, not the load.

**Gate B: complete (2026-11-20).** Verdict for the import: **e-means, 3 epochs, k 4,096, no cap** for
the default 1 M budget. It is the best palette at a sixth of Lloyd-25's time: about 15 s on the
S24U for the bundled sample, with today's scalar kernel. For "all" imports, a NEON kernel and the
cap decide whether the added time is acceptable (Phase C, against today's import time).

### Phase C: format, shader and import on the desktop (2026-11-20, S31)

What landed, before any phone run:

* **Pack v3** (`formats.md` §3): header word 28 = `palette_count | flags << 24`, entry index in
  `scale_rot` word 2's high 16 bits, the palette in `sh1` (12 B per entry). `sh1_scale` is the
  max-abs over the entries in use, so a palette pack decodes bit for bit like the direct pack of
  the snapped cloud (`pack_test`, `PackPalette.*`). Readers reject unknown flags and indices
  outside the palette. v2 packs read as v3 direct packs (deviation from §2.1: v2 wrote zero in
  both places, so no re-import is needed). 1 M splats at k 4,096: 28.05 MB instead of 40 MB
  (museum1, 314 K splats: 8.89 MB against 12.61 MB).
* **Preprocess**: one push-constant flag selects `sh1[3 · (w2 >> 16)]` instead of `sh1[3 · idx]`.
  Desktop check on museum1 (e-means-3, k 4,096): palette pack against the snapped direct pack
  93–105 dB at the six `quality_ab` poses, inside the renderer's repeat noise (93–101 dB);
  validation clean. ctest `golden_palette_equivalence` (`scripts/palette_check.py`) pins the same
  on the synthetic SH 1 sphere and checks that the palette render is not SH 0 (34 dB apart).
* **Trainer**: a NEON assignment kernel (the SSE2 kernel lane for lane, separate multiplies and
  adds), a dynamic work split for e-means' per-batch assignment and for the final assignment
  (ranges handed out from a counter, so fast cores take more), and `#pragma clang fp contract(off)`
  for `palette.cpp`. The pragma targets the cause suspected in §6 for phone ≠ desktop palettes:
  the arm64 build fused the e-means EMA update (`s += α·x`, doubles) into `fmla`; objdump now shows
  no fused multiply-adds in the palette code. Desktop results are unchanged by all three (museum1:
  e-means-3 and Lloyd-3 MSE, revivals and entropy identical at 3 and 4 threads). Phone results
  below.
* **Import**: `ImportOptions::sh1_palette` (e-means, 3 epochs) trains after the Morton reorder and
  writes a palette pack. Training reports its progress and can be cancelled between batches and
  in 16 slices of the final assignment. The app has an import toggle, off by default until the
  ADR, with "training SH palette… NN %" in the import status. Bench CSV headers record
  `sh1_palette`.

### Phase C: phones (2026-11-23/24, S31)

Sources: `benchmarks/palette-gatec-cd347ef-2026-11-23.csv`, `benchmarks/palette-import-cd347ef-2026-11-23.csv`,
`benchmarks/palette-trainers-s24u-cd347ef-2026-11-23.csv` (**S24U, deciding**) and
`benchmarks/palette-trainers-s25u-cd347ef-2026-11-23.csv`. Build cd347ef on both phones. Both were
on the charger (the owner's setup for this window), so these runs are warmer than the unplugged
protocol and carry no energy numbers; every run started cool (skin ≤ 32 °C for the trainers,
≤ 36 °C for rendering and imports, as the scripts' defaults), heads-up notifications off.

**arm64 unit tests.** `splatcore_tests` ran on a phone for the first time: 125 of 129 pass on both,
including every palette kernel and trainer test (brute-force assignment at k 1, 7, 512, 1,000;
cross-lane ties at 1–16 threads; e-means determinism; progress and cancel). Three fail on arm64:
`Palette.MoreEntriesThanDistinctValuesLeavesTheRestDead` expected an exact-zero MSE that depends on
which of two split copies wins a sub-resolution tie, and libc++ draws different test vectors than
MSVC (fixed in e2bf1dd: bound instead of zero). `HomeView.PicksTheSideWhoseViewShowsDetail` and
`QualityController.HotStartStepsDownAfterTheForecastWarmUpThenOncePerInterval` touch no palette
code. Both were reproduced off-device in S32 (WSL clang with FMA) and fixed: the controller's
slope by building all of `splatcore` without FP contraction (5142815), and the home view's ground
RANSAC, which missed a 13 %-share plane ~40 % of the time, by scoring hypotheses until a miss is
unlikely (99529ba, `benchmarks/README.md`).

**Trainer** (palettebench, k 4,096, 8 threads; total = training + final assignment):

| Scene | Run | S24U now | S24U S30 | S25U now | S25U S30 |
|---|---|---|---|---|---|
| hornedlizard (765 K) | e-means-3 | 3.1 s | 15.4 s | 2.2 s | 8.7 s |
| | Lloyd-3 | 3.1 s | 10.8 s | 2.0 s | 7.3 s |
| stump (4.05 M) | e-means-3 | 18.9 s | 76.3 s | 12.0 s | 55.6 s |
| | Lloyd-3 | 18.6 s | 70.6 s | 12.1 s | 50.0 s |

* NEON makes training 3.7–5× faster. At equal pairs e-means now costs what Lloyd costs (S24U: +0 %
  on hornedlizard, +2.5 % on stump; S30: +12 to +58 %), which confirms §6's suspicion: the static
  split made every mini-batch wait for the little cores.
* **The phones now train the same palettes as the desktop**: identical MSE, revivals, dead entries
  and entropy for both scenes and both trainers. The S30 difference was the clang FMA contraction.

**Rendering** (stump, 1 M = the default import budget, and 4.05 M; 16-bit keys, contribution cull
0.1 px, 1872×864, 5-minute runs; preprocess ms, mean over minute 4–5, thermal status 2 in all):

| Phone | Size | Palette | Direct SH 1 | SH 0 |
|---|---|---|---|---|
| S24U | 1 M | 3.41 / 3.46 (two runs) | 3.53 | 3.32 |
| S24U | 4.05 M | 5.29 | 5.52 | 5.35 |
| S25U | 1 M | 2.18 | 2.23 | 2.15 |
| S25U | 4.05 M | 3.56 | 3.72 | 3.49 |

The palette pack's preprocess is 2–4 % faster than direct SH 1, at both sizes on both phones, and
between 1 % faster and 4 % slower than SH 0 (the S24U at 1 M: +2.7 / +4.2 %; corrected in S32 from
"within ±2 %"): it reads 48 KB of palette instead of 12 B of SH1 per splat. Frame rates follow
(S24U 4.05 M: 70.3 / 68.5 / 69.5 fps). On the S24U the first 1 M direct SH 1 run was lost to an adb
host restart and was rerun with a second palette run right after it, so that pair is like for like.

**Memory.** The GPU-resident pack is 28.16 MB instead of 40.11 MB at 1 M (113.9 instead of 162.4 MB
at 4.05 M). `dumpsys meminfo` cannot show it: the per-splat buffers sit in shared VMA blocks and the
driver accounts whole blocks (§7).

**Import** (scripted through the app's new `import_src` intent; source: the cleaned stump SH 1 PLY,
4.05 M splats, already in the page cache, so read and clean are short):

| Phone | Budget | Without palette | With palette | Added |
|---|---|---|---|---|
| S24U | 1 M | 1.1 s | 5.6 s | +4.5 s |
| S24U | all (4.05 M) | 1.8 s | 21.3 s | +19.6 s |
| S25U | 1 M | 0.8 s | 3.8 s | +3.0 s |
| S25U | all (4.05 M) | 1.4 s | 14.4 s | +13.0 s |

The palettes the app trains at import equal the desktop's (same MSE). At the 1 M default the palette
adds 4.5 s on the S24U, a third of which is the final assignment of every splat.

**Gate C: passed (2026-11-24).** Preprocess is no slower than direct SH 1 on both phones at both
sizes, and the import cost is recorded. Next: ADR-0017 (proposed), with the default-on question for
the import toggle.

### Phase 10: palette size (2026-11-26)

16,384 entries against the import's 4,096, e-means-3, six scenes, three paired seeds, measured at the
app's home view as well as the gate A poses: +0.9 to +2.6 dB at the home view on every scene (+1.1 dB
on a 1 M import), palette training ×4.4–4.6 on the S24U (stump 4.05 M: 20.8 → 96.2 s), preprocess
+2 to +4 % at 4.05 M on the S25U and +2.3 % at 1 M on the S24U (ABBA). Decision: 16,384 entries
up to 1 M imported splats, 4,096 above (ADR-0017 amendment); a 1 M import on the S24U takes 24 s
instead of 5.6 s. Write-up and figures:
[palette-size.md](palette-size.md).

### Phase 10: palette assignment on the GPU (2026-11-27)

`splatcore::PaletteParams::assigner` lets an external kernel label the e-means batches and the final
assignment; `splatrender::PaletteAssigner` is that kernel as a Vulkan compute pass
(`render/shaders/palette_assign*.comp`), measured headless with `render/palettegpu`. Since S36 the
app's and the viewer's imports use it through `splatrender::PaletteAssignService` (below).

* **Bit-identical to the CPU on both GPUs.** The shader scores exactly as the CPU kernel: the CPU's
  half norms are uploaded, the dot product is the same tree of `precise` multiplies and adds (no
  fused multiply-add), entries are scanned in order with strictly smaller winning. The self-test
  (duplicate entries, zero vectors, points on entries, snorm8-quantized data, k = 1 and 13; ctest
  `gpu_palette_assign_identity`) finds no differing label on the RTX 3060 or the Adreno 750, and a
  full e-means-3 training at k 16,384 gives the CPU's centroids and labels bit for bit on both
  (hornedlizard; stump: the same MSE to nine digits). The laptop's Intel UHD iGPU passes the
  self-test with every kernel and trains hornedlizard at k 4,096 bit-identically too, and the S25U's
  Adreno 830 passes the self-test with every kernel. So on the four GPUs tested the palettes stay the
  CPU's; an untested GPU (whatever the Windows viewer meets) is not covered, so a host should run a small identity check at start-up and
  fall back to the CPU kernel if it fails.
* **S24 Ultra** (deciding; `benchmarks/palette-gpu-assign-s24u-f7bf2cf-2026-11-27.csv`, on battery):

  | | CPU, 8 threads | GPU | |
  |---|---|---|---|
  | hornedlizard 0.76 M, final assignment k 16,384 | 3.2–3.9 s | 1.31 s | 2.6× |
  | hornedlizard, e-means-3 training k 16,384 | 16.2–18.0 s | 8.3–9.1 s | ~2× |
  | stump 4.05 M, training k 16,384 | 96.2 s | 32.9–40.7 s (direct 34.8, lanes 32.9, vec4 40.7) | 2.4–2.9× |
  | stump, training k 4,096 | 20.8 s | 12.2–13.1 s | 1.7× |

  The 750 labels ~9.6 G pairs/s at k 16,384 (about 8 at k 4,096) whatever the kernel's shape
  (direct, vec4, lanes, workgroup 64–256: 1.308–1.315 s); shared-memory tiles are slower (negative
  results log). Not the clock: sampled every 100 ms (`palette-gpu-clock-s24u-3faefeb-2026-11-27.csv`),
  the GPU runs at its maximum 1000 MHz whenever it is busy (157 of 158 samples in a stump training). At
  1 GHz, 9.6 G pairs/s is ~10 pairs per cycle, which looks low for a GPU of this class (no peak
  figure checked). Not `precise` either: the same kernel without it (`--kernel fast`, measurement
  only) took 1.45–1.47 s against 1.33–1.48 s with it, ABBA, the phone warming through the runs. So
  bit-identity costs nothing measurable; the plateau's cause stays open. On the laptop's RTX
  (indicative only, CLAUDE.md §7) vec4 / lanes are 1.6× faster than direct (hornedlizard training
  38.5 s CPU → 1.2 s).
* Heat: the GPU stump training at k 16,384 ended at thermal status 0 (skin 35.9 → 37.7 °C), the CPU
  one at status 2 (32.0 → 42.5 °C). Heat and the 96 s were the reasons for ADR-0017's 1 M
  threshold, so a GPU import would reopen that rule (owner's decision).
* Remaining host cost per call (submit, copies, fence) is ~0.6–1 ms; e-means-3 makes 388–577 calls.
* Before the app can use it: `volk` loads device functions globally, so a second `Context` next to
  the renderer's is not safe in one process; the import has to run on the renderer's device and
  queue (submits synchronised with the render thread) or the loader has to move to per-device
  function tables. At the 1 M default with 16,384 entries the palette stage would drop from 23 s to
  an estimated 11–12 s on the S24U (scaled from hornedlizard's 8.3–9.1 s at 0.76 M; unmeasured).
  Before that: an assigner
  sized for the import (batch or n / 16 slices, ~10 MB) instead of palettegpu's whole-scene buffers.

**In the app (S36, 2026-11-28).** `PaletteAssignService` holds the renderer's `Context` while the
host lives (attach after init, detach first in teardown, so an import that outlives the host finishes
on the CPU); the import (`ImportOptions::palette_assigner`) uses it once a start-up identity check
(`PaletteAssigner::verify`, ties, zeros, duplicates) has passed on the device, the CPU kernel
otherwise. Every queue access holds `Context::queue_mutex()`; submits carry at most ~5e8 pairs (about
50 ms on the 750) and wait at most 5 s. `palettegpu --import` runs the same path headless: its packs
are byte-identical to `splatconv import`'s (hornedlizard, truck all 1.65 M; desktop).

S24 Ultra, scripted imports of stump with a scene open, APK 0.5.0-057557a
(`benchmarks/palette-gpu-import-s24u-057557a-2026-11-28.csv`):

| Import | CPU (earlier sessions) | GPU | |
|---|---|---|---|
| 1 M, 16,384 entries: palette stage / whole import | 23.1 / 23.9 s | 10.4–10.8 / 11.3–11.6 s | 2.1× |
| all 4.05 M, 4,096 entries: palette stage / whole import | 20.3 / 21.3 s (S31) | 21.7 / 22.8 s | none |

* Every call ran on the GPU (385 and 760, none on the CPU): the identity check passed in the app,
  and the 1 M palette has the CPU import's MSE (0.000477518).
* At 4.05 M with 4,096 entries the GPU gains nothing, against 12.2–13.1 s for the same training
  headless. Peak PSS 368 MB at 1 M and 686 MB at 4.05 M (no CPU import in the same session to
  compare with).

**Two fixes tried (S36, 2026-11-28; `benchmarks/palette-gpu-import-variants-s24u-bc0d138-2026-11-28.csv`,
APK 0.5.0-bc0d138, switched by `debug.pocketsplat.*` properties).** (B) stop drawing while an import
runs; (C) keep palette calls under 2e8 point-centroid pairs on the CPU (the e-means batches; the 16
final slices stay on the GPU); (D) both. Whole import, stump, S24U, one run each:

| Import | A: GPU for every call | B: no drawing | C: small calls on the CPU | D: B + C | CPU only |
|---|---|---|---|---|---|
| all 4.05 M, 4,096 entries | 22.1 s | 24.1 s | **17.9 s** | 19.4 s | 21.3 s (S31) |
| 1 M, 16,384 entries | **13.9 s** | 12.4 s | 20.2 s | 20.0 s | 23.9 s |

* **The app draws no frame during a scripted import** (0 in all eight runs, counted by the host):
  the frame-contention diagnosis above was wrong, and (B) changes nothing but noise (negative
  results log).
* The GPU itself is slower in the app: for the same 760 calls at 4.05 M its timestamps sum to
  16.8–19.0 s, against 7.3 s in `palettegpu` (wall 18.4–20.6 s, so the host overhead is small).
  At 1 M, 9.7–11.1 s against ~8 s scaled from hornedlizard. Cause not measured (the GPU clock in
  the app process is the first candidate).
* (C) gains at 4.05 M (17.9 s, 16 % under the CPU import) but loses at 1 M, where the 2e8 threshold
  also sent the batches to the CPU. Batch sizes from these logs: ~16,300 points × 4,096 = 6.7e7
  pairs at 4.05 M, ~8,100 × 16,384 = 1.3e8 at 1 M. A threshold of 1e8 separates the two (untested).
  Heat: with the batches on the CPU, skin rose 31.3 → 35.4 and 35.8 → 38.9 °C; on the GPU at most
  1.3 °C.
* All palettes equal the CPU import's (MSE 0.00138855 / 0.000477518 in every variant).

**Default: palette calls under 1e8 pairs stay on the CPU** (the app; `debug.pocketsplat.gpu_min_pairs`
overrides it; the Windows viewer uses the GPU for every call). Confirmed on the S24U, two imports
each, APK 0.5.0-027b57c (`benchmarks/palette-gpu-import-default-s24u-027b57c-2026-11-28.csv`):

| stump import | CPU only | GPU for every call | default (1e8) |
|---|---|---|---|
| all 4.05 M, 4,096 entries | 21.3 s (S31) | 22.1 s | **18.1 / 18.5 s** (744 batches on the CPU, 16 final slices on the GPU) |
| 1 M, 16,384 entries | 23.9 s | 11.3–13.9 s | **11.6 / 12.3 s** (382 calls on the GPU, 3 small tail batches on the CPU) |

* GPU clock in the app (kgsl, sampled from the host ~3 times a second): 834–903 MHz median while
  busy at 1 M, against a steady 1000 MHz in the headless runs. That explains 10–17 % of the in-app
  slowdown, not the rest; the default does not depend on it.
* So the app's import with a palette: 1 M default budget 23.9 → ~12 s (16,384 entries), all 4.05 M
  21.3 → ~18 s (4,096 entries), palettes identical to the CPU's.

### Phase 13: revival v1 / v2 / off (2026-12-03, S40, desktop)

The plan of §3.2 on the six Phase B dumps (`bench-out/palette/sh1`), e-means 3 epochs, k 4,096 and
16,384, seeds 1–3, three revival arms, 108 runs (`palette-revival-9632b09-2026-12-03.csv`,
`scripts/palette_revival.py`, laptop at 4 threads and idle priority). Lloyd-25 is Phase B's
Hamerly-25 on the same dumps (bit-identical to Lloyd). Checks: the v1 arm reproduces Phase B's
e-means-3 rows exactly (museum1 k 4,096 seed 1: same loss, same 1,164 revivals) and splatcore's
palettes and labels (`--check-production`); the images go through `splatconv pack
--palette-entries`, whose v1 pack is byte-identical to the production snapped pack (beetle k 4,096
seed 1).

**Loss and tail, at each scene's shipping size** (seed means; v1 → v2 change in %, seed spreads
within ±0.4 points for the loss and ±2.5 for p99.9; p99.9 in 8-bit levels, the RMS colour change
over all directions as in [e-means-vs-lloyd.md](e-means-vs-lloyd.md)):

| scene (k) | loss / Lloyd-25: v1 · v2 · off | loss v2 vs v1 | off vs v1 | p99.9 v2 vs v1 | p99.9 levels v1 → v2 | unused entries v1 · v2 · off |
|---|---|---|---|---|---|---|
| museum1 (16,384) | 0.984 · 0.911 · 0.968 | −7.4 % | −1.6 % | −40.9 % | 5.39 → 4.14 | 0 · 17 · 0 |
| hornedlizard (16,384) | 0.804 · 0.739 · 0.965 | −8.1 % | +20.0 % | −17.0 % | 5.28 → 4.81 | 881 · 12 · 3,363 |
| beetle (4,096) | 1.009 · 0.949 · 0.974 | −6.0 % | −3.5 % | −32.1 % | 10.44 → 8.60 | 0 · 0 · 7 |
| truck (4,096) | 1.006 · 0.957 · 0.976 | −4.8 % | −2.9 % | −29.5 % | 7.81 → 6.56 | 0 · 0 · 0 |
| giraffes_statue (4,096) | 0.990 · 0.945 · 0.979 | −4.6 % | −1.1 % | −20.6 % | 8.84 → 7.88 | 0 · 0 · 0 |
| stump (4,096) | 0.988 · 0.949 · 0.967 | −4.0 % | −2.1 % | −21.4 % | 7.16 → 6.34 | 0 · 0 · 0 |

At the other size the same holds: v2's loss is 3.9–9.5 % below v1's (largest at 16,384) and its
p99.9 17–42 % lower, on all 12 scene and size cells, every seed.

* **Far larger than in the paper's ablation.** There each of v2's two parts was worth 0.15–0.19 %
  of test loss (DEEP 1M, d = 96, k 16,384; §3.2), a different dataset and metric; here v2 beats
  v1 by 4–10 % of training loss, and e-means-3 with v2 ends below Lloyd-25 everywhere (0.74–0.96 of
  its loss). With 3 epochs and few points per entry the shipping trainer revives an entry every few
  batches, so how it revives matters.
* **v1's revival mostly hurts.** No revival beats v1 on 10 of 12 cells (by 1.0–3.8 %). Of the
  entries v1 revives, 7–80 % are ones v2 would call non-redundant at that check (removal cost above
  0.3 × the median): 68–80 % on beetle, truck, giraffes and stump at 4,096, 7–16 % on museum1 and
  hornedlizard, where many entries are still untouched at the first check. The exception is
  hornedlizard's SPZ lattice: without revival 3,363 of 16,384 entries stay empty and the loss rises
  20 %, so revival itself is needed there; v2 keeps that gain and leaves 12 entries empty where v1
  leaves 881 (plus 201 exact duplicates).
* **Near-duplicates are in the data, not in v1's split.** giraffes at 16,384: 983 entries closer to
  another than 0.1 × the median nearest-entry distance under v1 and 1,063 without revival, but 4
  under v2, whose low removal cost picks exactly such entries.
* **Work.** v2 moves many more entries (museum1 16,384: 34,800 against v1's 12,400 over a run).
  Laptop times are indicative only (shared machine): median v2 / v1 training time 1.04.

**On screen** (`palette-revival-home-1a6d043-2026-12-03.csv`: `palette_home_ab.py --tag v1 v2`, the
app's home view for the portrait frame, 5 swings × 2 distances, 864 × 1872, each palette pack
against direct SH 1; v1 = the production packs of Phase 10, v2 through the route above; the image
packs' palettes have exactly the losses of the matching table rows):

| scene (k) | PSNR mean v1 (seeds) | v2 (seeds) | v2 − v1 | worst pose, seed mean v1 → v2 |
|---|---|---|---|---|
| museum1 (16,384) | 48.59 (48.58–48.60) | 48.68 (48.66–48.69) | +0.09 dB | 48.19 → 48.29 |
| hornedlizard (16,384) | 48.55 (48.35–48.85) | 48.97 (48.68–49.23) | +0.42 dB | 47.60 → 48.09 |
| beetle (4,096) | 46.30 (46.26–46.33) | 46.20 (46.16–46.25) | −0.10 dB | 45.89 → 45.74 |
| giraffes_statue (4,096) | 46.03 (46.00–46.05) | 46.12 (46.08–46.17) | +0.09 dB | 45.44 → 45.51 |

The pixel tail (per pixel the largest channel difference against direct SH 1; seed means of the
pose means, maximum over all poses and seeds):

| scene (k) | pixels > 4 levels, v1 → v2 | pixels > 8 levels | p99.9 (levels) | largest pixel error |
|---|---|---|---|---|
| museum1 (16,384) | 0.053 → 0.038 % | 0.0000 → 0.0001 % | 4.0 → 4.0 | 11 → 14 |
| hornedlizard (16,384) | 0.469 → 0.394 % | 0.0014 → 0.0013 % | 5.4 → 5.2 | 15 → 16 |
| beetle (4,096) | 0.831 → 0.850 % | 0.0120 → 0.0095 % | 6.2 → 6.1 | 18 → 15 |
| giraffes_statue (4,096) | 1.620 → 1.408 % | 0.0122 → 0.0086 % | 7.0 → 6.7 | 16 → 17 |

v2 has 13–29 % fewer pixels off by more than 4 levels on three scenes (beetle +2 %), but those are
under 2 % of the frame, off by 4–8 levels; neither palette leaves isolated hot pixels (largest
errors 11–18 levels in both).

![v1 and v2 palettes against direct SH 1, hornedlizard k 16,384, home view](media/revival-hornedlizard-k16384-home.webp)

![The same for beetle k 4,096 (v2 0.10 dB worse over the 10 poses; at this pose 46.32 → 46.30 dB)](media/revival-beetle-k4096-home.webp)

The error maps of v1 and v2 look alike on all four scenes. The automatically chosen crops show
v2 ahead by 1.5–2.0 dB in one window and behind by 0.5–3.2 dB in another, but two seeds of v1
differ just as much (control, giraffes: +2.8 dB and −1.9 dB windows between seed 1 and seed 2):

![Control: two v1 seeds, giraffes_statue k 4,096](media/revival-control-giraffes_statue-k4096-home.webp)

**Why so little reaches the screen.** Mostly because the gain is small in dB to begin with: if the
image error fell in proportion to the loss, 4.6–8.1 % lower loss would be +0.20 to +0.37 dB. Against
that, hornedlizard gets all of it (+0.42), museum1 and giraffes about a third to a half (+0.09), and
beetle none (−0.10); beetle is the one real departure. It is not that v2's gain lands on splats that
do not show: weighted per splat by opacity × the area of its two largest axes (direct pack, splat
order checked against the dump; `scripts/palette_weight_diag.py`), v2's loss ratio is 0.88 on
beetle, 0.95 on hornedlizard and giraffes and 1.02 on museum1, and beetle has the largest weighted
gain. One side effect was checked and is too small to matter: v2 keeps more extreme entries, so its
packs' SH 1 quantization scale (`sh1_scale`, max-abs over used entries) is 7–17 % larger and the
snorm8 step coarser for every splat, about 0.002 RMS per coefficient against the palette's 0.016,
worth ~0.02 dB.

**Recommendation (S40; the decision is the owner's).** Do not adopt. The rule of §3.2 was "the
error tail or the error maps improve visibly". The tail of the SH 1 error does improve a lot
(p99.9 −17 to −42 %), and the pixel tail a little (13–29 % fewer pixels off by > 4 levels on
three of four scenes), but nothing improves visibly: the error maps look alike, the local
differences in the crops are as large between two v1 seeds, and PSNR moves −0.10 to +0.42 dB
(about 0.1 dB either way on three of four scenes; hornedlizard's +0.42 dB lies inside its own v1
seeds' 0.5 dB spread). Adoption would need the GPU assignment shader to return d2, phone timing
and an ADR-0017 amendment. The v2 trainer stays in palettebench for later palette studies. The
finding that v1's revival is often worse than none applies to the shipping trainer but is
measured in loss only (no image test of "off"), and hornedlizard shows revival is needed on SPZ
lattices.

## 7. Negative results

* **The e-means paper's v2 revival** (2026-12-03, S40, desktop): a much better palette fit (loss
  −3.9 to −9.5 %, p99.9 error −17 to −42 % against v1 on six scenes at two sizes) that does not
  reach the screen: −0.10 to +0.42 dB at the home view (about 0.1 dB either way on three of four
  scenes), with error maps that differ no more than two seeds of v1 do. Even in full, the loss gain
  would be worth only 0.2–0.4 dB. Recommended not to adopt (§6, Phase 13).

* **`dumpsys meminfo` as the palette's memory measure** (2026-11-23, S31): on the S25U `GL mtrack`
  read 170,976 KB for the palette, direct SH 1 and SH 0 packs of stump at 1 M, identical to the
  kilobyte, although SH 0 holds 12 MB less than direct SH 1; at 4.05 M TOTAL PSS differed by
  under 0.2 %. The renderer allocates with VMA's defaults, which sub-allocate the per-splat buffers
  from shared large blocks, and the driver accounts whole blocks. The saving is reported from the
  buffer sizes; a measured figure would need VMA's own statistics in the bench output.

* **Hamerly's bounds on SH1** (2026-11-19, S30): over 25 epochs at k 4,096 they skip only 6–30 % of
  the distance work (§6). Diagnosis on museum1
  at k 1,024, from a temporary instrumented build: the mean upper bound (distance to the own
  centroid) is 0.048 and the mean lower bound (to any other) 0.054. The second-nearest entry is only
  ~13 % farther than the nearest: SH1 vectors fill their space like noise, with little cluster
  structure. Each epoch the lower bound shrinks by the largest centroid drift, and that drift
  (0.02–0.13) is 5–10× the median (0.002–0.017), so it consumes the gap. Per epoch, 87–97 % of the
  points still needed a full scan. Elkan's or Yinyang's per-centroid or per-group bounds would follow
  the median drift instead, but Elkan needs n × k bounds, and e-means already does an eighth of
  Lloyd's work. Hamerly stays in the code: it reproduces Lloyd exactly, which makes it a free check.

* **An auto-vectorized assignment kernel under MSVC** (2026-11-19): one scoring loop over a
  512-centroid tile plus a lane-blocked minimum ran at 0.59 G pairs/s on one thread (~6.5 cycles
  per pair) and 3.2 G pairs/s on 12, although the vectorizer report confirmed both loops vectorized
  (SSE2). Explicit SSE2 runs at 0.77 and 3.6. Details are in the negative results log of
  `benchmarks/README.md`.
