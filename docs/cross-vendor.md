# Cross-vendor conformance (Phase 12)

PocketSplat was built and measured on two Adreno phones (750, 830) and one RTX laptop. The sort
was written for any GPU that runs Vulkan 1.3 with subgroups of 16 lanes or more, but nothing showed
it ran correctly anywhere else. This note describes the probe that checks it on other GPUs, how to
run it on a phone you can't reach with a shell (cloud device labs), and the matrix of results.

## What the probe checks

`splatrender::run_probe` (`render/include/splatrender/conformance.h`) runs on one device and returns
one JSON report. The same function runs in three hosts:

* `pocketsplat-probe`, a headless executable (desktop, or an arm64 binary over `adb shell`);
* the app's `ProbeActivity`, started by `adb shell am start -n com.pocketsplat.app/.ProbeActivity`;
* the same activity started by Firebase Test Lab's Game Loop (`com.google.intent.action.TEST_LOOP`),
  which gives no shell and no way to run a native binary.

| Check | What it catches | Verdict |
|---|---|---|
| Context | No Vulkan 1.3, or a 1.3 device without a required feature (the report lists every GPU found) | recorded; nothing else runs |
| Device report | Driver name and version, subgroup default/min/max, subgroup size control for compute, shared memory, storage-buffer range | informational |
| Subgroup probe | Whether local invocation index = SubgroupID × SubgroupSize + SubgroupInvocationID. The ballot-ranked sort is stable only if it holds, and Vulkan does not promise it (`sorting.md` §8) | informational: the sort checks decide |
| Sort, three variants | Exact order and stability against `std::stable_sort` at 1e5–4e6 keys (32-bit) and 1e5/1e6 (16-bit), in the renderer's values-only mode and with keys kept. Variants: ballot ranking + direct scatter (the renderer's), shared-memory mask ranking, ballot + staged scatter. A refusal at init (e.g. "minimum subgroup size of >= 16 lanes") is a result, not a crash | pass / fail / refused |
| Chiral gate | The S12 mirrored-covariance bug: a streak along world +x+y must run up-right on screen (`scripts/chiral_check.py`), measured on the device | pass when correlation ≤ −0.5 |
| Renders | A 200 K overlapping cloud (sort order, equal-key stability, blending, SH 1) and the bundled hornedlizard (786 K splats, MIT) at its home view, each with 32- and 16-bit keys | PSNR against a reference GPU, reported only |

The synthetic scenes are built in code (`splatcore/conformance_scenes.h`) with an integer RNG,
because the standard distributions differ between standard libraries. A unit test pins the bytes
of both packs, so MSVC, gcc and the NDK's clang must pack identical splats.

The images are compared off the device. `scripts/probe_matrix.py` reads a report, renders the
reference on this machine at exactly the poses the device reported (`pocketsplat-probe --pose`),
computes PSNR for each image and appends one row to `benchmarks/xvendor-matrix.csv`. Taking the
pose from the report means a home view estimated slightly differently on another CPU can't skew
the comparison. (So far the S24U computed the desktop's pose to every printed digit.)

The probe's renders were checked against the desktop host: the chiral image is bit-identical to
`pocketsplat-desktop --offscreen` at the same pose, and hornedlizard's home view scores 91 dB
against the host's `--home-view` screenshot.

## How to read the PSNR

There is no pass threshold for cross-GPU images yet, and one won't be set from three devices.
Two numbers frame the matrix:

* **Run-to-run noise on one GPU.** The RTX against a fresh run of itself scores 99 dB on the chiral
  and overlap images with 32-bit keys, but 66 dB on hornedlizard and 70 dB on the overlap cloud with
  16-bit keys. Splats with equal keys keep their order of appending in the preprocess, and that
  order is not deterministic, so ties blend in a different order each run.
* **Different hardware, same code.** Intel UHD and the Adreno 750 both land at 83 / 56 / 51 dB
  (chiral / overlap / hornedlizard) against the RTX: floating-point and rasterization differences
  between GPUs, far above the 16-bit key cost (60 dB on hornedlizard on every GPU).

A GPU well below that band (for example a sort that passes the exact checks but renders a wrong
blend order) would stand out against these rows.

## Running it

```
# desktop (any GPU: --gpu intel picks the iGPU)
build/render/Release/pocketsplat-probe --out <dir> --scene data/raw/hornedlizard.spz --validation

# a phone with adb (own phone, or Samsung Remote Test Lab through its rdb bridge)
adb install -r app-debug.apk
adb shell am start -n com.pocketsplat.app/.ProbeActivity        # ~10 s; logcat tag PocketSplat
adb pull /storage/emulated/0/Android/data/com.pocketsplat.app/files/probe/. <dir>

# Firebase Test Lab (no shell): the Game Loop starts ProbeActivity
gcloud firebase test android run --type game-loop --app app-debug.apk \
    --device model=<MODEL_ID>,version=<API> --timeout 5m \
    --directories-to-pull /sdcard/Android/data/com.pocketsplat.app/files/probe

# then, per report
python scripts/probe_matrix.py --report-dir <dir> --exe build/render/Release/pocketsplat-probe \
    --workdir <scratch> --source "<where it ran>"
```

Lab timings are indicative only (unknown clocks, thermal state and background load); the matrix
records correctness and image agreement, not speed.

## Results

`benchmarks/xvendor-matrix.csv`, one row per run; the reference GPU is the RTX 3060.

| GPU | Where | Subgroups (default, min-max, control) | Sort: renderer / mask / staged | Chiral | PSNR vs RTX: chiral / overlap / hornedlizard (32-bit keys) |
|---|---|---|---|---|---|
| RTX 3060 Laptop (NVIDIA 610.47) | desktop | 32, 32-32, yes | pass / pass / pass | −0.986 | 99 / 99 / 66 (run-to-run) |
| Intel UHD (Intel driver) | desktop | 32, 8-32, yes | pass / pass / pass | −0.986 | 83 / 56 / 51 |
| Adreno 750 (S24U, Android 17) | own phone | 64, 64-128, yes | pass / pass / pass | −0.986 | 83 / 56 / 51 |

Mali, Xclipse and PowerVR rows come from the labs.
