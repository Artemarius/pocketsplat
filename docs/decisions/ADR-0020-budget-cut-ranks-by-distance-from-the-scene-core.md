# ADR-0020 — The budget cut ranks splats by their importance relative to the scene's core

**Status**: accepted (2026-12-03, S42, owner, after looking at the error maps). The import, the
partial open and `splatconv` use the core rule with q = 0.05 (`kBudgetDefaultRule`); the world rule
stays selectable. The Windows viewer's import cache is bumped to version 2, so a cached cut is
re-imported. An S24U check follows with the release APK (Consequences).

**Context**: the import keeps at most 1 M splats by default (`ImportOptions::max_splats`, op 6
in `docs/cleaning.md`). It keeps the splats with the largest importance
`I = α · (s_x s_y + s_y s_z + s_z s_x)`, an area in world units. In a 360° outdoor capture the
largest splats are the far background, so a 4–6 M scene cut to 1 M keeps the trees around the
clearing and drops the fine splats that make up the subject. The S41 check of the defaults found
this (`docs/cleaning.md`, "Checks of the defaults", finding 2). At the full scene's start view
(ADR-0014), stump cut to 1 M scores 16.7 dB, and the 1 M pack's own start view moves to background
trees 67 units away instead of the stump 3 units away. A user who imports a typical capture at
the app's defaults sees this. The partial open of a pack that does not fit in memory (ADR-0018)
makes the same choice through `subset_pack`.

**Options**:
1. **Keep the world rule.** Fine for scenes within or near the budget (room, 1.16 M → 1 M), and
   wrong for every large unbounded capture we measured.
2. **Raise the default budget.** That moves the problem without fixing it: frame time and memory
   grow with the count, and a 6 M capture still has to be cut on the phone.
3. **Rank by importance relative to the scene's core (chosen).** Divide `I` by `max(d, r)²`. Here
   `d` is the splat's distance from the scene's robust centre (the per-axis median position), and
   `r` is the q-quantile of `d`. Inside the core (`d < r`) the order is the world rule's. Outside
   it a splat counts by about how large it looks from the core, so the background competes on the
   size it covers on screen, not on its size in the world. It needs no camera files and two
   linear passes. It has one parameter, which turned out not to matter (below).
4. **Rank by screen area from the capture cameras** (as the coverage sidecar reads them, ADR-0015).
   This would be closer to the truth for walk-throughs, but most imported files carry no cameras,
   so a fallback rule would still be needed, and option 3 is that rule. Not studied.
5. **Spatial quotas** (a share of the budget per voxel of the scene). Not studied: option 3 already
   keeps the far background where it matters on screen, and quotas add a grid size to tune.

**Decision**: option 3 with q = 0.05, used by both the import's budget prune and the
partial open (`splatcore::select_budget`, shared by `prune_budget` and `subset_pack`). The world rule
stays reachable: `--budget-core 1` in `splatconv clean` / `import`, or
`ImportOptions::budget_core_quantile = kBudgetWorldRule`. The per-chunk `importance_max` in the pack
(op 7) keeps `I` as it is: only the choice of which splats survive the cut changes.

Degenerate inputs: the median is the lower order statistic of each axis and the quantile an order
statistic of `d` (no interpolation). If the core radius is not positive (more than q of the splats
at the centre itself), the cut falls back to the world rule.

**Evidence** at 1 M (`docs/benchmarks/budget-rules-90e9acb-2026-12-03.csv`, `scripts/budget_ab.py`,
desktop RTX 3060, 864×1872, exact render with 32-bit keys and no cull). Each scene is cleaned as the
app's import would (no SOR, SH 1), then cut to 1 M by each rule, and each cut is compared with the
uncut cleaned scene at three sets of cameras:
* **start view** — the uncut scene's start view swung ±12.5° and ±25° and pulled to 0.6× (10 poses);
* **far** — the same direction pulled back to 2×, 4× and 8× the start distance (9 poses);
* **own start view** — the start view the app computes for the cut scene, i.e. what the user sees
  after that import (10 poses, compared with the uncut scene at the same cameras).

The arms were made by the C++ code (`splatconv clean --budget-core Q`). They choose the same
splats as the numpy prototype (0–1 of 1 M differ per arm) and reproduce the prototype's numbers.
Scenes 1–6 are the ones the prototype was designed on; scenes 7–13 were run only after the rule
and q were fixed.

| Scene | Splats in | Start view min / mean (dB), world → core | Far mean (dB) | Own start view min (dB) | Own start view moved (× start distance) | Visible at own start view |
|---|---|---|---|---|---|---|
| stump | 4.05 M | 16.7 / 17.1 → **24.4 / 25.4** | 21.5 → 30.9 | 28.6 → 26.2 | 5.12 → 0.23 | 439 k → 188 k |
| bicycle | 4.48 M | 12.6 / 16.4 → **22.8 / 24.1** | 26.3 → 27.1 | 25.3 → 26.2 | 2.06 → 0.28 | 162 k → 213 k |
| garden | 4.41 M | 19.0 / 21.2 → **29.6 / 31.9** | 32.3 → 29.7 | 21.9 → 30.3 | 0.32 → 0.04 | 244 k → 332 k |
| truck | 1.65 M | 36.4 / 41.9 → **47.4 / 50.0** | 63.1 → 53.4 | 32.3 → 47.3 | 0.03 → 0.05 | 246 k → 365 k |
| room | 1.16 M | 39.1 / 42.6 → 38.9 / 42.6 | 53.6 → 53.7 | 46.2 → 47.2 | 0.16 → 0.20 | 125 k → 128 k |
| beetle | 1.68 M | 20.1 / 24.3 → **30.7 / 33.2** | 50.1 → 40.1 | 25.8 → 33.3 | 0.08 → 0.06 | 293 k → 393 k |
| treehill | 3.08 M | 16.5 / 17.4 → **22.7 / 24.9** | 30.5 → 32.7 | 24.4 → 26.6 | 1.58 → 0.27 | 300 k → 197 k |
| flowers | 2.83 M | 17.7 / 18.0 → **23.7 / 26.6** | 34.2 → 34.0 | 22.8 → 24.2 | 0.84 → 0.05 | 196 k → 229 k |
| kitchen | 1.58 M | 26.5 / 27.7 → **33.3 / 34.2** | 42.1 → 43.3 | 34.5 → 36.0 | 0.32 → 0.05 | 449 k → 325 k |
| giraffes_statue | 2.88 M | 16.2 / 18.1 → **22.4 / 23.2** | 32.7 → 31.9 | 18.3 → 24.8 | 0.20 → 0.09 | 269 k → 389 k |
| bluefors_dilfridge | 4.26 M | 21.0 / 23.6 → **32.1 / 32.9** | 39.8 → 38.3 | 36.3 → 33.6 | 0.23 → 0.16 | 621 k → 214 k |
| drjohnson | 2.67 M | 22.9 / 23.4 → 22.5 / 23.3 | 55.9 → 49.0 | 25.6 → 29.5 | 3.03 → 2.31 | 118 k → 226 k |
| playroom | 2.06 M | 33.6 / 38.4 → 32.5 / 38.1 | 64.5 → 63.7 | 37.5 → 41.7 | 0.88 → 0.80 | 146 k → 235 k |

* **Scenes with a subject** (11 of 13: outdoor 360° captures, objects, the kitchen counter): +6 to
  +11 dB at the start view, and the cut scene's own start view stays on the subject (it moved by at
  most 0.28 of the start distance; under the world rule up to 5.1). The own-start-view score drops on
  stump (28.6 → 26.2 dB) and bluefors (36.3 → 33.6 dB) because the world-rule cut is scored at its own
  view, which moved to the background it kept: stump's looks at trees 67 units away, so it compares
  well against the uncut scene there and shows nothing of the stump. Figure
  (beetle, CC-BY-4.0, loopce/gaussiansplats): `../media/budget-beetle-home.webp`. The world-rule cut blurs
  the plants in front of the car and the car's edges, and the core rule keeps them.
* **Walk-through interiors** (drjohnson, playroom: houses captured from inside, no single subject):
  about neutral, and not fixed. The cut scene's own start view still moves away from the uncut
  scene's (drjohnson 2.31 of the start distance, playroom 0.80; world rule 3.03 and 0.88), because the
  start view is chosen from the cut splats and a house has no single centre for the rule to keep. The worst start-view pose loses 0.5 dB (drjohnson, 24.4 → 23.9 dB) and 1.3 dB (playroom, 33.8 →
  32.5 dB). In the playroom error map the two cuts lose detail in the same book covers, and the
  crops look the same. The cut scene's own start view is better (+3.9 and +4.3 dB). drjohnson is
  poor at 1 M under either rule (23 dB): it needs a larger budget, not a different ranking (at
  2 M both rules give 35–36 dB, below).
* **What the core rule gives up: far views of the background.** Pulled back to 4–8× the start
  distance (cameras outside the captured region, a view the app's navigation can reach but rarely
  shows), the core rule loses fine texture of far trees and buildings. Far mean truck 63.1 → 53.4,
  beetle 50.1 → 40.1, drjohnson 55.9 → 49.0, garden 32.3 → 29.7 dB. The worst pose is beetle at 8×,
  61.7 → 38.8 dB. There the far trees' foliage is speckled in the error map, and the rendered
  crops look the same at ×3. At 2× the core rule gains 2.6–10.5 dB (mean over the three poses) on 9 of the
  13 scenes; room and truck are even (+0.4, −0.5 dB), playroom −0.8 dB, and drjohnson loses 6.5 dB (53.4 → 46.9, still far above
  what its start view shows at 1 M).
* **Other budgets** (`docs/benchmarks/budget-rules-f2388b1-2026-12-03.csv`, start view min, world →
  core): stump at 500 K 15.8 → 21.1 dB and at 2 M 18.0 → 33.3 dB (the world rule still loses the stump
  at 2 M, and its own start view still moves off it: 0.8 of the start distance, 4× as far away); beetle at 500 K 14.5 → 20.0 dB;
  drjohnson at 500 K 20.1 → 20.2 dB and at 2 M 35.9 → 35.3 dB. The rule behaves at 0.5–2 M as at
  1 M. Five scene–budget pairs only: the partial open's limits beyond that range are not measured.
* **q does not matter**: q = 0.02, 0.05 and 0.1 differ by at most 0.9 dB at the start view on
  every scene. 0.05 is the prototype's value, kept without tuning.
* **Render cost**: the cut always holds 1 M splats, so the worst case is unchanged. What is on
  screen changes. Counts below are with the desktop's defaults (32-bit keys, no cull: every splat in
  the frustum). With the phone's settings (16-bit keys, cull 0.1 px) they are 0–9 % lower and
  compare the same way (`docs/benchmarks/budget-visible-f2388b1-2026-12-03.csv`; truck at the uncut
  start view 333 k → 422 k, stump at its own start view 439 k → 188 k). Visible splats at each cut's own start view total 3.61 M under the world rule and
  3.43 M under the core rule over the 13 scenes, and per scene it goes either way (stump 439 k →
  188 k, giraffes 269 k → 389 k). At the uncut scene's start view the core rule shows more
  (stump 22 k → 186 k, the uncut scene 576 k), because it keeps what that view looks at.
* **Import time**: two linear passes and four selections more (three medians and the quantile).
  `prune_budget` on stump (4.05 M splats) took 0.21–0.30 s with the world rule and 0.43–0.50 s with
  the core rule (desktop, indicative only, the laptop is shared). A 1 M import on the S24U takes
  about 12 s (ADR-0017, since the GPU palette assignment); the added cut time there is an estimate,
  not a measurement: under a second, if the phone's CPU is within 3× of the laptop's.
* **Memory**: the selection holds 8 B per source splat besides the 4 B importances (12 B; 9 B
  before), and the 1 B keep mask after the scratch is freed. It matters on the partial open, which
  runs when the pack already exceeds the memory budget.

**Consequences**:
* The app's default import (1 M) and the partial open keep the subject of large captures. A scene
  imported before the switch keeps its pack. A re-import gives a different pack.
* Bench continuity: `scripts/prepare_bench_scenes.py` makes its `-1m`/`-2m`/`-4m` variants through
  `splatconv clean --budget`. They move to the core rule (owner, 2026-12-03): the script follows the
  library default, and the local variants were regenerated. Phone and competitor CSVs recorded
  before this date name world-rule variants; `prepare_bench_scenes.py --budget-core 1` rebuilds
  those. `scripts/opacity_prune_ab.py`'s 1 M arms model the app's default and follow it.
* Far views of the background lose fine detail at 4–8× the start distance (above).
* The fix holds through the app's own import path: `splatconv import` of the raw stump at 1 M opens
  3.5 units from the stump with the core rule, against 67 units, at background trees, with the world rule.
* S24U check (2026-12-03, release commit 31ed5c6 against the 0.6.0 build as the control; stump
  4.05 M SH 1 PLY, scripted imports at the 1 M default with the palette on, then 60 s swinging
  about the imported pack's own start view at 16-bit keys and cull 0.1, 864×1872, thermal status 0
  throughout; `docs/benchmarks/budget-import-s24u-31ed5c6-2026-12-03.csv`,
  `frame-s24u-*-stump-1m-{world,core}-16bit-c0.1-triangle-home-*.csv`):
  * import: the `clean` stage, which includes the cut, 322–350 ms → 355–359 ms; total 13.5–14.9 s →
    11.5–12.5 s (the palette time varies with the splats it trains on, not with the rule);
  * frame: GPU 4.65 → 4.71 ms (+1.3 %) at 180 fps either way. The core rule's start view shows
    189 k splats instead of 431 k (the desktop predicted 188 k and 439 k), but they are the stump
    close up: draw 2.00 → 3.31 ms, preprocess 1.42 → 0.70 ms, sort 1.15 → 0.61 ms.
  The cut costs the phone nothing it would notice.

**What would reopen it**: a scene class where the median centre is not where the user looks
(several subjects far apart, a long corridor). Option 4 would then be the next step, for imports
that carry cameras.
