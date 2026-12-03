# Cleaning pipeline (high priority — Phase 1 in `splatconv`, Phase 4 on device)

Goal: turn raw trainer output (any SH degree, floaters, near-invisible and degenerate splats, often
2–6 M primitives) into a compact, honest mobile payload at SH 0–1 — **without retraining**. Every
operation is a pure function `SplatCloud → SplatCloud` that also emits a `CleanStats` record (removed
count, bytes before/after, parameters), so a run produces an auditable report.

## Operations (default order)

| # | Op | Rule | Default | Rationale |
|---|---|---|---|---|
| 1 | `drop_invalid` | NaN/Inf in any field; zero-norm quaternion; scale ≤ 0 after exp | always | Cheap; protects everything downstream |
| 2 | `prune_opacity` | `sigmoid(opacity) < τ_α` | τ_α = 0.02 | Trainers leave many near-transparent splats; invisible, but they cost sort/draw time |
| 3 | `prune_scale` | `max(s) > f · diag(scene AABB)` (optionally `min(s) < ε`) | f = 0.05, ε = 0 (off, ADR-0007) | Huge translucent blobs are the classic floater/background artifact. The thin-axis test is off: trained scenes are mostly flat surface disks, and ε = 1e-6 · diag removed 8–69 % of real scenes (giraffes 5–10 dB PSNR vs raw) |
| 3b | `clamp_needle_scales` | Clamp the largest axis to `max(g · diag, r · s_mid)` where `s_mid` is the second-largest axis; removes nothing | g = 0.01, r = 6 | Reconstruction-noise needles (one axis far longer than the other two, aspect up to 10⁴:1 in real captures) render as rays crossing silhouettes in every faithful viewer (S10 streak investigation, `docs/benchmarks/README.md`). The aspect term spares disks/walls, whose second axis is comparable; the length floor spares ordinary fur-scale needles |
| 4 | `remove_floaters_sor` | Statistical outlier removal on centers: mean distance to *k* nearest neighbours `d_i`; remove if `d_i > μ + m·σ` | k = 16, m = 2.0 | Point-cloud SOR (PCL-style) works well because floaters are spatially isolated. Optionally weight by opacity so dense low-α clusters near cameras are also caught |
| 5 | `truncate_sh` | Keep bands ≤ target degree; drop the rest | target = 1 (or 0) | DC is the mean color already; truncation is what every mobile pipeline does, quality loss is small (published distillation results lose < 0.2 dB PSNR at degree 1) |
| 6 | `prune_budget` | Keep the top-*N* splats by importance `I = α · (s_x s_y + s_y s_z + s_z s_x)` (opacity × mean projected area proxy), ranked by `select_budget`: the world rule ranks by `I` alone; the core rule (ADR-0020, proposed) by `I / max(d, r)²`, `d` = distance from the per-axis median position, `r` = the q-quantile of `d` | N = 1 000 000; world rule (core rule q = 0.05 proposed) | Deterministic way to hit the mobile budget; the partial open of an oversized pack (ADR-0018) makes the same choice. `I` itself is also the per-chunk `importance_max` (op 7) |
| 7 | `reorder_morton` | Sort by 30-bit Morton code of position quantized within the scene AABB; compute 256-splat chunk AABBs and `importance_max` | always | Spatial locality for chunk culling and cache behaviour; deterministic layout |

Scene AABB for thresholds is computed **after** ops 1–3 (robust to a few far-away outliers: use the
1st–99th percentile box, not the raw min/max).

## Reporting

`splatconv clean --report report.json` writes, per op: input count, removed count, removed %,
parameters; plus overall: bytes as PLY / as SPZ / as GPU pack, SH degree in/out, final count. A
Markdown table is generated into `docs/benchmarks/cleaning-<scene>.md` by `scripts/clean_all.py` for
the test set — this becomes the README evidence.

Quality check (Phase 2, once the renderer exists): render the raw and cleaned scenes from 8 fixed
cameras on the desktop host; report PSNR/SSIM between them. Cleaning is "free" if PSNR ≥ 35 dB
against the raw scene at the same SH degree; op-by-op ablation once per test scene.

## Checks of the defaults at the start view (S41, 2026-12-03)

Both checks below use `scripts/opacity_prune_ab.py`. Raw scenes are cleaned with the import's
pipeline (no SOR, as the app's default import; SH 1; every other op at its default). Each variant is
compared with the variant that keeps everything (`--alpha 0`), at the same camera: the app's start
view (ADR-0014) of that reference, swung ±12.5° and ±25° about its up axis and pulled to 0.6 of its
distance (10 poses), 864×1872. Each variant is rendered twice, with exact 32-bit keys and no cull, and
with the phone's settings (16-bit keys, contribution cull 0.1). The phone-settings rows carry a floor:
the reference against itself, run to run. Data: `benchmarks/opacity-prune-cc2980f-2026-12-03.csv`.

**1. The opacity prune (op 2, α < 0.02): no difference we could see.** The splats it removes barely
change the picture: worst pose 42.6 dB (bicycle), 47.7–54.6 dB elsewhere. Fewer than 0.07 % of pixels move by
more than 8 of 255 levels, and the 99.9th percentile moves 4.7–7.5 levels. Where it is largest
(bicycle, close to the frame), the error is a broad shift of 3–8 levels in a dark region behind the
bike, where many faint splats together had added a little light; side by side, the crops look the
same. Keeping these splats would cost 23–54 % more splats in memory and import time and 1–5.5 %
more sorted keys per frame with the phone settings (the cull already drops most of them at run time).
Under the default 1 M budget, the prune helps: it removes faint splats that would otherwise take budget
slots from visible ones (truck +1.9 dB, room +3.0 dB, beetle +0.4 dB at the worst pose). Curated
scenes (museum1, hornedlizard) have almost nothing to prune.

| Scene | Raw splats | Pruned | Exact: PSNR min / mean | > 8 levels | p99.9 (levels) | Phone settings: min / mean (floor min) | Sorted keys |
|---|---|---|---|---|---|---|---|
| beetle | 2.07 M | 18.6 % | 51.6 / 53.1 dB | 0.019 % | 4.7 | 46.3 / 48.5 (51.3) | −2.1 % |
| truck | 2.54 M | 34.9 % | 47.7 / 50.0 dB | 0.061 % | 7.5 | 46.8 / 49.1 (55.2) | −5.5 % |
| room | 1.59 M | 27.5 % | 53.4 / 55.8 dB | 0.048 % | 5.7 | 52.0 / 53.6 (60.8) | −5.4 % |
| stump | 4.96 M | 18.4 % | 54.6 / 56.2 dB | 0.042 % | 6.3 | 53.0 / 54.6 (58.4) | −1.0 % |
| bicycle | 6.13 M | 26.9 % | 42.6 / 47.2 dB | 0.069 % | 7.4 | 42.4 / 46.6 (55.7) | −4.1 % |
| museum1 | 0.32 M | 2.2 % | 64.1 / 65.2 dB | 0.000 % | 2.0 | 60.1 / 60.8 (61.5) | −0.5 % |
| hornedlizard | 0.79 M | 0.0 % | 82.8 / 91.6 dB | 0.000 % | 0.0 | 60.5 / 62.4 (61.1) | 0.0 % |

Lower thresholds (0.005, 0.01) are in the CSV, should a scene ever need them. **Recommendation: keep
τ_α = 0.02** (owner decision pending).

**2. Found on the way: the 1 M budget (op 6) destroys the close-up subject of large unbounded
captures.** The budget keeps the splats with the largest α × area. In a 360° outdoor capture the
largest splats are the far background, so a 5–6 M scene cut to 1 M keeps the trees around the
clearing and drops the fine splats that make up the subject. At the full scene's start view, stump at
1 M scores 16.7 dB and draws 20 k of 475 k splats; bicycle 14.6 dB, 15 k of 485 k. The start view
then moves too: on the 1 M stump import it looks at background trees 67 scene units away instead of
the stump 3 units away. Smaller scenes lose less: beetle (2.1 M) keeps the car but loses the thin
foreground grass (19.7 dB), truck (2.5 M) softens (30.8 dB), room (1.6 M) is close (46.5 dB). This was
reproduced through the app's own import path (`splatconv import --budget 1000000`, stump: the same far
start view and a blurred stump at the close view). It is the app's default import budget, so a user who
imports a raw INRIA-style capture at the defaults sees this. The README's phone numbers use the full
count or 4 M. Earlier image checks of 1 M imports (`palette-size-home-1m-*.csv`) looked at the
1 M pack's own start view, the background trees, so the loss did not show there. Not changed here: a better importance (for instance area relative
to the distance from the capture's centre, or screen area from the capture cameras) is a
follow-up, and changing it needs an ADR.

**Follow-up (S42, 2026-12-03): ADR-0020, proposed.** The budget cut can rank by importance relative to
the scene's core, `I / max(d, r)²` (`d` = distance from the per-axis median position, `r` = its 5 %
quantile), shared by the import and the partial open (`splatcore::select_budget`). On 13 scenes
at 1 M it lifts the start view by 6–11 dB wherever the capture has a subject (stump 16.7 → 24.4 dB)
and keeps the cut scene's own start view on it. Walk-through interiors are about neutral, and far
views of the background lose fine detail. The default stays today's rule until the owner accepts
the ADR (`kBudgetDefaultRule`); `splatconv clean|import --budget-core Q` selects either rule.
Data: `benchmarks/budget-rules-90e9acb-2026-12-03.csv`.

## On-device (Phase 4)

* Compute-shader versions of `prune_opacity`, `prune_scale`, `truncate_sh (1→0)` and `prune_budget`
  (they're per-splat predicates + compaction, shared with the crop tool's compaction path).
* `remove_floaters_sor` and `reorder_morton` run through `splatcore` on a background thread (CPU, kNN
  via a uniform grid hash — no dependency needed; nanoflann (BSD-2) is the fallback if the grid is
  slow), with a progress bar; 1 M splats should be a few seconds on the S24U's CPU.
* Every op is undoable once (swap buffers) and visible as a before/after count in the UI.

## Non-goals
Rendering-based pruning (contribution scores from training views), SH distillation by re-fitting, mesh
extraction, densification. Those need the trainer and belong to the companion project.
