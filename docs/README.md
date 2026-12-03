# docs/ — documentation map and update contract

This file is the contract for where information lives and which document changes when something
happens. It exists so the docs stay trustworthy without anyone having to remember the rules.
If a change doesn't fit any row of the contract table, that is a smell — discuss before inventing
a new document.

## Document map

| Document | Contains | Audience |
|---|---|---|
| `../README.md` | Public pitch, hero media, headline numbers, try-it, pipeline, measured results (figures), engineering notes, known limitations, build instructions, scene credits | Public |
| `../CLAUDE.md` | Hard constraints, toolchain, conventions, build/test commands, workflow rules | Contributors / AI sessions |
| `../THIRD_PARTY.md` | Every dependency: pinned tag, license, verified LICENSE first line | Contributors |
| `../PROJECT.md` *(gitignored)* | Private roadmap: strategy, phase plan with gates, risk register, decision log, session log | Owner only — never committed |
| `writeup.md` | Long-form technical write-up (first person): the question, the frame, the sort, correctness, measurement, heat, negative results, limits. Narrative over the ADRs and benchmarks; every number links to its source | Public |
| `formats.md` | PLY/SPZ/GPU-pack layouts, encodings, coordinate systems | Contributors |
| `cleaning.md` | Cleaning ops, defaults, ordering, reporting rules | Contributors |
| `sorting.md` | Why the mobile sort is hard, our sort design, rejected alternatives | Contributors |
| `coverage-mask-research.md` | Per-splat observed-direction mask: prototype from the capture cameras, hole policies, why the hole is inherent; S27: what the splats alone say about the capture (probes, virtual cameras, camera-file formats) | Contributors |
| `sh1-palette-research.md` | SH 1 palette (Phase 8): a 16-bit index per splat into a trained palette of SH1 vectors; design, trainers, protocol, gates, results and negative results; Phase 10 palette size and GPU assignment | Contributors |
| `e-means-vs-lloyd.md` | Showcase of the palette trainers: e-means against Lloyd on loss, work, phone time, dead entries and image quality, with figures; a summary of `sh1-palette-research.md` §6; across dimensions (Phase 11 item 2, desktop study): the same at SH bands 2 / 3 / 1-3 and how well a palette holds them | Public |
| `emeans-v2-revival.md` | Phase 13: the e-means paper's v2 dead-cluster revival against our v1 (and none) on six scenes: fit, error tail, home-view images, pixel tail, error maps with a seed control, why the better fit does not show; decision: not adopted, the import keeps v1 (ADR-0017 S40 note) | Public |
| `palette-size.md` | Phase 10: SH 1 palette of 16,384 entries against 4,096 at the home view and the gate A poses, training time and render cost on the phones, error-map figures; decision: 16,384 entries up to 1 M splats, 4,096 above (ADR-0017 amendment) | Contributors |
| `sh23-feasibility.md` | Phase 11 item 1 (desktop-only study, constraint #1 exception): energy of SH bands 2 and 3 in trained scenes, over the whole sphere and at the captured directions, what truncation to SH 1 removes and what a DC + band 1 refit would recover; exact SH 3 images with our renderer (baked per pose) against SH 1 / palette / SH 0 at the home view, error maps, side-by-side swing animations, refit at import (negative), SH 3 cost; decision: stay at SH 1 | Public |
| `cross-vendor.md` | Phase 12: the conformance probe (device report, subgroup probe, exact sort checks per variant, chiral gate, renders compared by PSNR against a reference GPU), how to run it on desktop, over adb and in cloud device labs, and the device matrix | Public |
| `on-device-training-research.md` | Building splats on the phone from posed captures (parked direction, ADR-0019): what exists, the Adreno 750's limits for a trainer, inputs from a VIO app, few-view and online methods, nine design ideas with estimated costs, a first version and its test plan | Owner / contributors |
| `phase0-webgpu-baseline.md` | Phase 0 measurement protocol (WebGPU baseline on the S24U) | Contributors |
| `decisions/ADR-NNNN-*.md` | One accepted architectural decision each: context, options, decision, consequences | Contributors |
| `benchmarks/README.md` | Benchmark file index, CSV column schema, measurement protocol, **negative results log** | Contributors + public evidence |
| `benchmarks/*.csv`, `benchmarks/*.md` | Curated measurements (device, build hash, scene, per-pass timings, thermal) and cleaning reports | Public evidence |
| `figures/*-light.svg`, `figures/*-dark.svg` | README figures and `emeans-*` figures, regenerated from the committed CSVs by `scripts/plot_readme.py` and `scripts/plot_emeans.py` (never edited by hand) | Public evidence |
| `media/*` | README media (turntables of open-licence scenes), made by `scripts/make_turntable.py`; palette comparisons (`palette-*`) by `scripts/make_palette_media.py`, palette error maps (`palette-size-*`) and budget-cut error maps (`budget-*`, ADR-0020) by `scripts/make_palette_error_media.py`; SH 3 against SH 1 error maps (`sh23-*-home`) by `scripts/make_sh23_media.py`; cross-vendor error maps (`xvendor-*`) by `scripts/make_xvendor_media.py` and swing animations (`sh23-*-swing`) from `scripts/make_sh23_split.py`; phone screen recordings | Public |
| `../data/README.md` + `../data/manifest.json` | Test-set sources and licenses; the data itself is never committed | Contributors |

## Update contract — when X happens, update Y

| When you... | Then update |
|---|---|
| Make or change an architectural decision | New ADR in `decisions/` (next number). ADRs are immutable once accepted: supersede with a new ADR that links back, never edit history |
| Add, bump or drop a dependency | `THIRD_PARTY.md` row (tag + license + LICENSE first line), and the license check per ADR-0005 |
| Measure anything (fps, ms, sizes, quality) | CSV or table under `benchmarks/` with device, build hash, scene, methodology; a summary sentence in `benchmarks/README.md`. Numbers are never quoted from memory |
| Try something that turns out slower or worse | Row in the negative results log in `benchmarks/README.md`: what, measurement, diagnosis. Negative results are first-class output |
| Change a format, layout or encoding | `formats.md`, plus an ADR if it reverses a recorded decision, plus the golden-image/byte-exact tests that gate it |
| Change cleaning defaults or thresholds | `cleaning.md` + an ADR or documented benchmark justifying it (never silently) |
| Add a test scene | `../data/manifest.json` entry with source, license, sha256 |
| Finish a work session | `PROJECT.md` session log row (private): date, phase, what landed, what's next |
| Pass a phase gate | `PROJECT.md` phase status; when results become public-worthy, move numbers into `../README.md` |
| Learn a hard-won environment/toolchain fact | `../CLAUDE.md` (so no future session rediscovers it) |

## Rules

* **No CHANGELOG file** — history is git log plus the private session log.
* **Public docs carry evidence, not promises**: the public `README.md` gets performance numbers only
  once they exist as committed CSVs under `benchmarks/`.
* **One topic, one home**: formats live in `formats.md`, not scattered in code comments; the code
  comment points at the doc section, not the other way round.
* **ADR numbering** is monotonic (`ADR-0021` is next); status is `proposed` (design written and
  measured, not yet implemented or reviewed — may still change), `accepted`, or `superseded by
  ADR-NNNN`. Small reversible choices don't need an ADR — anything that would surprise a
  contributor six months later does.
* Never store absolute local paths, device serials, or anything personal in committed docs.
