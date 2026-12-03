# ADR-0019 — On-device splat building from posed captures: a parked direction

**Status**: accepted as a direction, **parked** (2026-12-03, S41, owner). No code follows from it
yet. It is unparked when a companion visual-inertial odometry app can export full-resolution colour
photos with their poses (below, "Prerequisite"). Until then CLAUDE.md §1 and §9 stand: no training
code in this repository.

**Context**: PocketSplat views and cleans scenes that were trained elsewhere. The owner wants the
phone to build a small scene itself from a capture it guided: about 10–20 photos of a room, posed by
a VIO app of the same author on the same phone (an MSCKF filter, then a two-pass batch solve: metric,
gravity-aligned poses and a sparse point cloud), then viewed here. The research behind this ADR is in
[`../on-device-training-research.md`](../on-device-training-research.md): what exists (Scaniverse's
1–2 minute on-device training, PocketGS on an iPhone 15, Cross3DGS in Vulkan on an Adreno 740), the
Adreno 750's limits for a trainer (no float atomics, 128 MB bindings), the VIO app's outputs and gaps,
few-view and online methods, and nine design ideas with estimated costs.

**Decision** (direction, not design):

1. **The future version builds a small scene on the phone with a short training run.** First a
   dense, metric splat cloud is built without gradients (per-photo depth aligned to the VIO points,
   back-projected and merged, coloured from the photos), then a short GPU refinement on a compute tile
   rasterizer that matches the viewer: colour and opacity first, all parameters later. Which of those
   variants ships first is decided when the work is unparked, since it depends on what the VIO side
   delivers.
2. **Monocular depth runs on the phone's NPU through Qualcomm's runtime.** A task like this cannot
   avoid the NPU, so the proprietary Qualcomm QNN / QAIRT runtime libraries are allowed for it,
   unmodified and never committed (an exception to CLAUDE.md constraint 2 that covers this runtime
   only; the inference library around it and every model's weights must still be permissively
   licensed). The intended stack is ONNX Runtime (MIT) with its QNN execution provider on the HTP;
   candidate models are Depth Anything V2 Small and Depth Anything 3 Small / Base (Apache-2.0 weights,
   to be verified when chosen).
3. **The two code bases hand off by files.** The VIO app writes an export (photos undistorted to
   pinhole, camera-to-world poses, intrinsics, the sparse points with colour, metadata) that this
   repository reads; it never links the VIO code (whose dependencies include an MPL-2.0 library,
   which constraint 2 excludes here).
4. **Where the builder lives is open**: a tool in this repository, `splatcore`, the VIO app, or its own
   repository. Decided when unparked.

**Prerequisite (VIO side, owner)**: full-resolution colour stills tied to poses, intrinsics at that
size, undistortion, exposure and white balance locked across a capture, and the export above. The VIO
app currently keeps grey 640×480 keyframes only; nothing can be built from those.

**Consequences**:
* When unparked, CLAUDE.md §1/§9 get a dated exception like the SH 2/3 study's, and the design gets
  its own ADR (rasterizer, gradient summation without float atomics, memory, the quality gate on a real
  posed room capture with held-out photos).
* A live preview while walking (splats added per keyframe from depth, no gradients) is a later step on
  the same pieces, not part of the first version.
* Nothing changes in the viewer, the pack format or the import until then.

**Alternatives considered**: desktop training of phone captures with an existing permissive trainer
(Brush, gsplat; both Apache-2.0) — the best quality today, kept as the quality reference, but it is
not on the phone; feed-forward networks — few views at low resolution, unclear training-data terms,
too large for a phone; full-quality training on the phone — hours per scene; hardware-raster
gradients — need extensions outside Vulkan 1.3 core (constraint 5).
