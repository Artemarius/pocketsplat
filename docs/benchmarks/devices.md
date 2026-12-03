# Device capability table

Recorded from `adb shell cmd gpu vkjson` and `dumpsys thermalservice`. Phase 0 deliverable; the
sort and renderer designs must hold within these limits (CLAUDE.md §2.5).

| Capability | Galaxy S24 Ultra (SM-S928B) | Galaxy S25 Ultra (SM-S938B) |
|---|---|---|
| Recorded | 2026-09-01, Android 16 (patch 2026-06-05) | 2026-09-01, Android 16 |
| SoC / GPU | Snapdragon 8 Gen 3 (SM8650) / Adreno 750 | Snapdragon 8 Elite (SM8750) / Adreno 830 |
| Vulkan API | **1.3.128** | **1.4.0** |
| Driver version (raw) | 0x802fa029 | 0x80320040 |
| Subgroup size | **64** default; min 64 / max 128 | **64** fixed (min = max = 64) |
| Subgroup size control | yes, compute stage (`requiredSubgroupSizeStages` = COMPUTE); `computeFullSubgroups` yes | yes, compute stage; `computeFullSubgroups` yes |
| Subgroup ops (compute+fragment) | BASIC, VOTE, **ARITHMETIC**, BALLOT, SHUFFLE, SHUFFLE_RELATIVE, QUAD — no CLUSTERED | BASIC, VOTE, **ARITHMETIC**, BALLOT, SHUFFLE, SHUFFLE_RELATIVE, QUAD, ROTATE — no CLUSTERED |
| maxComputeSharedMemorySize | **32 768 B** | **32 768 B** |
| maxComputeWorkGroupInvocations | 1024 (max WG size 1024³) | 1024 |
| maxComputeWorkgroupSubgroups | 16 | 16 |
| Timestamps | supported in compute+graphics, period **52.083 ns** | supported in compute+graphics, period **52.083 ns** (but see per-pass caveat in `phase3-android.md`) |
| maxStorageBufferRange | 128 MB | 2 GB (0x7FFFFFFF) |
| maxPushConstantsSize | 256 B | 256 B |
| maxComputeWorkGroupCount | not recorded | **65,535** × 3 (spec minimum; S34 `vkjson`) |
| Storage buffers per stage / maxBufferSize / maxMemoryAllocationSize | not recorded | 16,777,216 / 4 GB / 1 GiB (S34) |
| VK_EXT_memory_budget | not recorded | **no** (S34); buffer device address and dynamic indexing yes |
| maxBoundDescriptorSets | 7 | 7 |
| Timeline semaphore / sync2 / dynamic rendering | all present (1.3 core) | all present |
| Thermal API | ThermalHAL **AIDL 3**; `dumpsys thermalservice` exposes AP/SKIN/BAT/PA temps + status; status listeners available | ThermalHAL **AIDL 3**, same surface |

### Desktop GPUs (Windows hosts, 2026-11-01)

The development laptop exposes two Vulkan devices; `pocketsplat-desktop --list-gpus` prints them and
`--gpu <name>` picks one (default: the discrete GPU).

| Capability | NVIDIA GeForce RTX 3060 Laptop (GA106) | Intel UHD Graphics (Tiger Lake, 0x9A68) |
|---|---|---|
| Vulkan API / driver | 1.4.341 / 610.47 | **1.3.212** / 101.2079 |
| Subgroup size | 32 fixed | **8–32** (default 32); `requiredSubgroupSizeStages` = COMPUTE |
| maxComputeSharedMemorySize | 48 KB | 32 KB |
| maxStorageBufferRange | 4 GB | 1 GB (33.5 M splats of 32 B records) |
| Sort, 1 M keys, 32 / 16 bits (`sortbench`) | 2.09 / 0.55 ms | 15.2 / 7.35 ms (15.2 / 7.4 ns per key) |
| Goldens (museum1, sphere; gate 40 dB) | 63.6 / 64.1 dB | 55.6 / 58.3 dB |

* The Intel GPU's 8-lane minimum subgroup tripped the sort's ≥ 16-lane check. The downsweep now
  requires 16-lane, full subgroups on any GPU whose size can vary below 16 (1.3 core subgroup size
  control, mandatory in 1.3 and enabled on every device). Fixed-size GPUs (Adreno 64, NVIDIA 32)
  build exactly the pipelines they built before. `sortbench --gpu intel --validation` passes every
  size from 100 K to 4 M keys at 32 and 16 bits.

### Cross-vendor probe devices (2026-12-02/03, Phase 12)

As reported by `splatrender::describe_device` in each device's conformance report
([`../cross-vendor.md`](../cross-vendor.md), `xvendor-matrix.csv`). Lab phones: Firebase Test Lab (FTL)
and Samsung Remote Test Lab (RTL). Subgroups: default, min–max; "ctl" = subgroup size control for
compute. The subgroup probe found full, linear subgroups on every device (layout = lanes × subgroups
of a 256-wide workgroup). Every device in this table reports 32 KB of compute shared memory except
the RTX (48 KB).

| GPU | Device (where, Android) | Vulkan | Driver | Subgroups | Layout | maxStorageBufferRange | Timestamp period |
|---|---|---|---|---|---|---|---|
| RTX 3060 Laptop | desktop | 1.4.341 | NVIDIA 610.47 | 32, 32–32, ctl | 32 × 8 | 4 GB | 1 ns |
| Intel UHD | desktop | 1.3.212 | Intel | 32, 8–32, ctl | 32 × 8 | 1 GB | 52.083 ns |
| Adreno 750 | Galaxy S24 Ultra (own, 17) | 1.3.128 | Qualcomm bb11e2f361 | 64, 64–128, ctl | 64 × 4 | 128 MB | 52.083 ns |
| Mali-G715 | Pixel 8 (FTL, 16) | 1.4.305 | r54p1 | 16, 16–16, ctl | 16 × 16 | 2 GB | 40.69 ns |
| Mali-G715 | Pixel 8a (USB, 16) | 1.4.305 | r54p2 | 16, 16–16, ctl | 16 × 16 | 2 GB | 40.69 ns |
| Mali-G68 | Galaxy A35, Exynos 1380 (FTL, 16) | 1.3.219 | r38p1 | 16, 16–16, ctl | 16 × 16 | 256 MB | 38.462 ns |
| Xclipse 940 | Galaxy S24 SM-S921N, Exynos 2400 (FTL, 16) | 1.3.279 | Samsung 24.0.545 | 64, 32–64, ctl | 64 × 4 | 4 GB | 39.062 ns |
| Xclipse 530 | Galaxy A55, Exynos 1480 (FTL, 16) | 1.3.279 | Samsung 24.0.545 | 64, 32–64, ctl | 64 × 4 | 4 GB | 39.062 ns |
| Xclipse 950 | Galaxy Z Flip7, Exynos 2500 (RTL, 16) | 1.3.279 | Samsung 24.0.533 | 64, 32–64, ctl | 64 × 4 | 4 GB | 39.062 ns |
| Xclipse 920 | Galaxy S22 SM-S901B, Exynos 2200 (RTL, 15) | 1.3.279 | Samsung 24.3.9 | 64, 32–64, ctl | 64 × 4 | 4 GB | 39.062 ns |
| Xclipse 920 | Galaxy S22 SM-S901B (owner's, 16) | 1.3.279 | Samsung 24.0.545 | 64, 32–64, ctl | 64 × 4 | 4 GB | 39.062 ns |
| PowerVR DXT-48-1536 | Pixel 10 Pro, Tensor G5 (FTL, 16) | 1.3.288 | PowerVR 24.3@6660496 | 128, 4–128, ctl | 128 × 2 | 128 MB | 512 ns |
| Mali-G52 MC2 | Galaxy A06, Helio G85 (RTL, 14) | 1.1.177 | — | — | — | — | — |
| Mali-G68 MC4 | Galaxy A34, Dimensity 1080 (RTL, 14) | 1.1.177 | — | — | — | — | — |

Two limits matter for the renderer. The PowerVR's 128 MB `maxStorageBufferRange` equals the
Adreno 750's, so the same segment size applies (ADR-0018); and its 512 ns timestamp period is ten
times coarser than Adreno's, still fine for millisecond passes. The two Vulkan 1.1 phones cannot
create a PocketSplat device at all.

## Consequences for the sort/renderer design

* Subgroup 64 (not 32) with `subgroupExclusiveAdd` available — the reduce-then-scan sort can use
  subgroup arithmetic with the shared-memory fallback reserved for other vendors (Mali 16-wide).
* 32 KB workgroup memory comfortably holds the 256-bin histograms (1 KB) and rank scratch.
* GPU per-pass timing works on device (timestamps in compute), so `bench_android.py` can reuse the
  desktop GpuTimer approach.
* `maxStorageBufferRange` 128 MB caps any single SSBO: 11.18 M splats of 12-byte positions. Since
  ADR-0018 the per-splat arrays are split into segments that each fit one binding (and one
  dispatch of `maxComputeWorkGroupCount.x` workgroups, not recorded here yet), so memory limits
  a scene, not the binding.
