#include "splatcore/conformance_scenes.h"

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <vector>

namespace splatcore {
namespace {

// FNV-1a 64 over the serialized pack: every byte the GPU would see.
std::uint64_t pack_bytes_hash(const GpuPack& pack) {
    std::uint64_t h = 0xCBF29CE484222325ull;
    for (const std::uint8_t byte : pack.serialize()) {
        h ^= byte;
        h *= 0x100000001B3ull;
    }
    return h;
}

TEST(ConformanceScenes, ChiralSceneMatchesTheScriptScene) {
    const SplatCloud cloud = make_chiral_scene();
    ASSERT_TRUE(cloud.valid_sizes());
    ASSERT_EQ(cloud.count, 5u);
    EXPECT_EQ(cloud.sh_degree, 0);
    // Central streak: log(0.25) major axis, quaternion rotating +x onto +x+y.
    EXPECT_NEAR(cloud.log_scales[0], std::log(0.25f), 1e-6f);
    EXPECT_NEAR(cloud.rotations[0] * cloud.rotations[0] - cloud.rotations[3] * cloud.rotations[3],
                std::cos(0.7853982f), 1e-6f);
    Result<GpuPack> pack = pack_synthetic(cloud);
    ASSERT_TRUE(pack);
    EXPECT_EQ(pack.value().header.count, 5u);
}

TEST(ConformanceScenes, OverlapSceneIsInsideTheCubeAndDeterministic) {
    const SplatCloud a = make_overlap_scene(4096, 1);
    const SplatCloud b = make_overlap_scene(4096, 1);
    const SplatCloud c = make_overlap_scene(4096, 2);
    ASSERT_TRUE(a.valid_sizes());
    EXPECT_EQ(a.sh_degree, 1);
    EXPECT_EQ(a.positions, b.positions);
    EXPECT_EQ(a.sh, b.sh);
    EXPECT_NE(a.positions, c.positions);
    for (const float p : a.positions) {
        EXPECT_GE(p, -1.0f);
        EXPECT_LT(p, 1.0f);
    }
    for (std::size_t i = 0; i < a.count; ++i) {
        const float* q = &a.rotations[4 * i];
        EXPECT_NEAR(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3], 1.0f, 1e-5f);
    }
}

// The probe compares images across GPUs, so every platform must pack the same splats: pinned
// hashes of the probe's scenes catch a compiler or standard library that rounds differently
// (MSVC, gcc in CI, the NDK's clang on the phone).
TEST(ConformanceScenes, PackedBytesArePinned) {
    Result<GpuPack> chiral = pack_synthetic(make_chiral_scene());
    Result<GpuPack> overlap = pack_synthetic(make_overlap_scene(200'000, 1));
    ASSERT_TRUE(chiral);
    ASSERT_TRUE(overlap);
    EXPECT_EQ(pack_bytes_hash(chiral.value()), 6346143744869238289ull);
    EXPECT_EQ(pack_bytes_hash(overlap.value()), 17551251064648025178ull);
}

}  // namespace
}  // namespace splatcore
