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
| Sort, forced subgroup sizes | The renderer's variant again with the downsweep required to run at the smallest and at the largest subgroup size the device can require (≥ 16; e.g. 64 and 128 on the Adreno 750). A driver may choose any size in that range, so the default size passing proves nothing about the others | pass / fail / refused |
| Chiral gate | The S12 mirrored-covariance bug: a streak along world +x+y must run up-right on screen (`scripts/chiral_check.py`), measured on the device | pass when correlation ≤ −0.5 |
| Renders | A 200 K overlapping cloud (sort order, equal-key stability, blending, SH 1) and the bundled hornedlizard (786 K splats, MIT) at its home view, each with 32- and 16-bit keys | PSNR against a reference GPU, reported only |

The synthetic scenes are built in code (`splatcore/conformance_scenes.h`) with an integer RNG,
because the standard distributions differ between standard libraries, and with IEEE-exact
arithmetic only (+ − × ÷ √). A unit test pins the generated splats bit for bit; it passes on MSVC
and on the S24U (arm64 build with the NDK's clang).

The packs themselves are not bit-identical across platforms, and can't be without changing the
pack builder. `build_pack` computes alpha (sigmoid) and the chunk cull bounds (3·exp of the largest
log-scale) with `std::exp`, and SPZ decoding computes opacity logits with `log`. C libraries round
these differently in the last bit. The probe therefore reports one hash per pack array, and the
matrix names the arrays that differ from the reference. On every phone, every array the GPU reads
matched the desktop's except the overlap cloud's chunk cull bounds, which differ by float ulps and
can only change which 256-splat chunk is culled at the frustum's edge. For hornedlizard only the
header's hash of the decoded source differed.

The images are compared off the device. `scripts/probe_matrix.py` reads a report, renders the
reference on this machine at exactly the poses the device reported (`pocketsplat-probe --pose`),
computes PSNR for each image and appends one row to `benchmarks/xvendor-matrix.csv`. Taking the
pose from the report means a home view estimated slightly differently on another CPU can't skew
the comparison. (In practice all eleven runs that rendered, on x86 and four phone chip families,
computed the same home-view pose to all nine printed digits.) Poses are
written with 9 significant digits, which round-trips a float exactly. The first version wrote 6,
and the slightly different reference view cost the RTX's comparison with itself 24 dB on
hornedlizard (66 instead of 90), which looked like run-to-run noise until a same-pose comparison
showed otherwise.

The probe's renders were checked against the desktop host: the chiral image is bit-identical to
`pocketsplat-desktop --offscreen` at the same pose, and hornedlizard's home view scores 91 dB
against the host's `--home-view` screenshot.

## How to read the PSNR

There is no pass threshold for cross-GPU images. Setting one would be a decision for an ADR
(CLAUDE.md §9); the rows below give the band it would be set from. Two numbers frame the matrix:

* **Run-to-run noise on one GPU.** With 32-bit keys the RTX against a fresh run of itself scores
  99 dB on the chiral and overlap images and 90–91 dB on hornedlizard. With 16-bit keys it drops
  to ~62 dB on hornedlizard and ~70 dB on the overlap cloud. Many splats then share a key, they
  keep their order of appending in the preprocess (an atomic counter, not deterministic), and ties
  blend in a different order each run.
* **Different hardware, same code.** Every phone and the Intel iGPU land in one of two bands
  against the RTX (chiral / overlap / hornedlizard, 32-bit keys): 83–84 / 56 / 51 dB or
  77 / 51 / 46 dB (Results). These are floating-point and rasterization differences between GPUs,
  larger than the 16-bit key cost on any one GPU (~60 dB on hornedlizard) and far from anything
  visible: no pixel is off by more than 8 levels of 255.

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

# Firebase Test Lab (no shell): the Game Loop starts ProbeActivity. On Windows run it from
# PowerShell: Git Bash rewrites /sdcard/... into a Windows path, and gcloud rejects it.
gcloud firebase test android run --type game-loop --app app-debug.apk \
    --device model=<MODEL_ID>,version=<API> --timeout 5m \
    --directories-to-pull /sdcard/Android/data/com.pocketsplat.app/files/probe

# then, per report
python scripts/probe_matrix.py --report-dir <dir> --exe build/render/Release/pocketsplat-probe \
    --workdir <scratch> --source "<where it ran>"
```

Samsung Remote Test Lab, learned the hard way (2026-12-03): the lab's `rdb` bridge (an unsigned
Node.js program from the lab's page) registers the phone with adb itself, so a second
`adb connect` broke the link; `svc power` commands dropped it at once; and a session that
expires drops it too. A foldable is handed out folded: the main display sleeps, the probe goes
to the background and Android's app freezer stops it (thread in `__refrigerator`), so unfold the
phone in the browser before starting. `scripts/probe_adb.py --no-logcat` runs the whole cycle;
`--collect-only` picks up a probe that already ran.

Lab timings are indicative only (unknown clocks, thermal state and background load); the matrix
records correctness and image agreement, not speed.

The Game Loop path was checked on the S24U before any lab run: started with the TEST_LOOP action,
the `application/javascript` type and a result-file URI as Firebase does it, the activity wrote the
report into that file and closed itself. The report is also logged in 3,000-character chunks
(`conformance-json i/n`), which reassemble byte for byte into the pulled `report.json`, a fallback
if a lab's file pull fails.

## Results

`benchmarks/xvendor-matrix.csv`, one row per run, 2026-12-02/03; the reference GPU is the
RTX 3060. Ten GPUs that run PocketSplat, from six GPU vendors, plus two phones whose drivers offer
only Vulkan 1.1. On the ten, every sort check is exact (7 sizes per variant), the chiral
correlation is −0.986, and validation reported nothing on the desktop GPUs.

Where the rows came from:

* **Firebase Test Lab** (Game Loop, Android 16, debug APK of 296b213): Pixel 8, Galaxy A35,
  Galaxy S24 (Exynos), Galaxy A55, Pixel 10 Pro. Five runs, the free daily quota; each passed
  every check on its first run.
* **Samsung Remote Test Lab** (adb through the lab's bridge): Galaxy Z Flip7 (296b213, Android 16),
  Galaxy S22 Exynos (Android 15), Galaxy A06 and Galaxy A34 (Android 14), the last three with the
  APK of 1cf5fdc, which only adds keeping the screen on. The Flip7's first two sessions produced
  no result (a folded phone froze the probe; a session expired); the third passed. Its three
  numbers equal Firebase's Xclipse 940 and 530 to the decibel: a second lab, the same result.
* **Own phones** over adb: the Galaxy S24 Ultra (debuggable release of 8edb263, Android 17) and
  the owner's Galaxy S22 Exynos (1cf5fdc, Android 16).
* **A Pixel 8a over USB** (adb, APK of 1cf5fdc, Android 16), the same Mali-G715 as the Pixel 8 on a
  newer driver (r54p2 against r54p1); added later on 2026-12-03, during a 10-minute window.

| GPU | Device | Subgroups (default, min-max, control) | Sort: renderer / mask / staged | Forced sizes | PSNR vs RTX, 32-bit keys: chiral / overlap / hornedlizard |
|---|---|---|---|---|---|
| RTX 3060 Laptop (NVIDIA 610.47) | desktop | 32, 32-32, yes | pass / pass / pass | 32 pass | 99 / 99 / 91 (run-to-run) |
| Intel UHD (Intel driver) | desktop | 32, 8-32, yes | pass / pass / pass | 16, 32 pass | 83 / 56 / 51 |
| Adreno 750 (driver 1784885457) | Galaxy S24 Ultra, own phone | 64, 64-128, yes | pass / pass / pass | 64, 128 pass | 83 / 56 / 51 |
| Xclipse 940 (Samsung 24.0.545) | Galaxy S24, Exynos 2400 | 64, 32-64, yes | pass / pass / pass | 32, 64 pass | 84 / 56 / 51 |
| Xclipse 530 (Samsung 24.0.545) | Galaxy A55, Exynos 1480 | 64, 32-64, yes | pass / pass / pass | 32, 64 pass | 84 / 56 / 51 |
| Xclipse 950 (Samsung 24.0.533) | Galaxy Z Flip7, Exynos 2500 (Samsung Remote Test Lab) | 64, 32-64, yes | pass / pass / pass | 32, 64 pass | 84 / 56 / 51 |
| Xclipse 920 (Samsung 24.3.9) | Galaxy S22, Exynos 2200 (Samsung Remote Test Lab, Android 15) | 64, 32-64, yes | pass / pass / pass | 32, 64 pass | 77 / 51 / 46 |
| Xclipse 920 (Samsung 24.0.545) | Galaxy S22, Exynos 2200 (owner's phone, Android 16) | 64, 32-64, yes | pass / pass / pass | 32, 64 pass | 77 / 51 / 46 |
| Mali-G715 (r54p1) | Pixel 8, Tensor G3 | 16, 16-16, yes | pass / pass / pass | 16 pass | 77 / 51 / 46 |
| Mali-G715 (r54p2) | Pixel 8a, Tensor G3 (USB) | 16, 16-16, yes | pass / pass / pass | 16 pass | 77 / 51 / 46 |
| Mali-G68 (r38p1) | Galaxy A35, Exynos 1380 | 16, 16-16, yes | pass / pass / pass | 16 pass | 77 / 51 / 46 |
| PowerVR DXT-48-1536 (24.3) | Pixel 10 Pro, Tensor G5 | 128, 4-128, yes | pass / pass / pass | 16, 128 pass | 77 / 51 / 46 |
| Mali-G52 MC2 (Vulkan 1.1.177) | Galaxy A06, Helio G85 (Samsung Remote Test Lab) | — | not run: no Vulkan 1.3 device | — | — |
| Mali-G68 MC4 (Vulkan 1.1.177) | Galaxy A34, Dimensity 1080 (Samsung Remote Test Lab) | — | not run: no Vulkan 1.3 device | — | — |

What the rows show:

* **The sort is exact on every subgroup layout it met:** fixed 16 (Mali), fixed 32 (NVIDIA),
  64 within 32–64 (Xclipse), 64 within 64–128 (Adreno), 32 within 8–32 (Intel) and 128 within
  4–128 (PowerVR). On PowerVR and Intel, whose smallest size is below the sort's 16-lane floor,
  the renderer requires 16 lanes for the downsweep through subgroup size control: the path
  written for Intel, now confirmed on a phone GPU. Every device mapped invocations to subgroups
  linearly, which the ballot ranking's stability relies on.
* **Two numerical families, split by GPU rather than vendor.** Intel, Adreno and the Xclipse 940,
  530 and 950 render within 0.4 levels of the RTX on average (51 dB on hornedlizard). Both Malis,
  PowerVR and the Xclipse 920 are at 0.9 levels (46 dB), with a wider error spread: about 20 % of
  channel values off by 2 or more levels, against about 4 % for the first family. No pixel on any
  GPU is off by more than 8 levels of 255, and the error maps have no structure: no misplaced,
  missing or reordered splats, only an even grain. The Xclipse 940 and 530 agree with each other to
  92–105 dB; the Xclipse 920, the first Xclipse generation, is closer to the Pixel 8's Mali (59 dB)
  than to those Xclipses (47 dB). The split is not the driver version: two Galaxy S22s, on Samsung
  driver 24.3.9 (Android 15) and on 24.0.545 (Android 16, the version the Xclipse 940 and 530 ran),
  give the same 46.24 dB, and the Pixel 8a's Mali-G715 on driver r54p2 gives the Pixel 8's
  figures on r54p1: the same chiral, overlap and hornedlizard PSNR at 32-bit keys, within 0.04 dB at
  16-bit keys. It stays with the GPU, so it is the GPU's arithmetic in the fragment or
  blend path (for example reduced-precision blending), not our code; the exact cause is not
  confirmed.
* **16-bit keys cost the same everywhere:** 59.8–60.3 dB against the same GPU's 32-bit image on
  hornedlizard, on every GPU that runs.

![Error maps of hornedlizard on six phone GPUs against the RTX 3060: an even grain of 0.4 levels on Adreno 750 and Xclipse 940, 0.9 levels on Xclipse 920, both Malis and PowerVR](media/xvendor-hornedlizard-errmap.webp)

*hornedlizard at its home view (540×975, 32-bit keys): the RTX 3060's image, then each phone GPU's
max channel error per pixel against it, on a fixed 0–8 scale (made by
`scripts/make_xvendor_media.py`).*

The Galaxy A06 (Mali-G52, Bifrost, Android 14) shows the refusal path: its driver offers Vulkan
1.1 only, so PocketSplat cannot run there, and the probe reports that with the GPU it found
instead of crashing.

The Galaxy A34 shows that the GPU model alone does not decide it: its Mali-G68 with MediaTek's
driver build (Dimensity 1080, Android 14) offers Vulkan 1.1 only, while the same GPU with
Samsung's Exynos build in the Galaxy A35 (r38p1, Android 16) offers 1.3 and passes every check.
Which phones can run PocketSplat depends on the chip maker's driver, not only on the GPU.

Not covered: a Bifrost Mali with Vulkan 1.3 (its 4- or 8-lane subgroups would need subgroup size
control for the sort's 16-lane floor) and Adreno 6xx.
