#pragma once

#include <volk.h>

#include <cstddef>
#include <cstdint>

#include "splatcore/palette.h"
#include "splatcore/result.h"
#include "splatrender/vk_buffer.h"
#include "splatrender/vk_context.h"
#include "splatrender/vk_descriptors.h"
#include "splatrender/vk_pipeline.h"

namespace splatrender {

// direct: centroids read from the storage buffer by every invocation (palette_assign.comp);
// tiled: the workgroup stages `tile` centroids in shared memory per step (palette_assign_tiled.comp;
// slower on the Adreno 750, docs/benchmarks); vec4: four centroids per load (palette_assign_vec4.comp;
// neutral on the 750); lanes: vec4 with four independent best-trackers (palette_assign_lanes.comp).
enum class PaletteKernel { direct, tiled, vec4, lanes };

// SH1 palette assignment on the GPU (Phase 10; shaders/palette_assign.comp): the nearest palette
// entry of each point, scored exactly as splatcore's CPU kernel scores it, so the labels - and a
// palette trained with them - can equal the CPU's bit for bit (checked by tools, not assumed).
// One blocking call per batch: upload points and centroids, dispatch, read the labels back. Calls
// above the per-call capacity (bounded by maxStorageBufferRange: 36 B per point) run in slices.
// Use as splatcore::PaletteParams::assigner through as_assigner(). Not thread-safe.
class PaletteAssigner {
public:
    PaletteAssigner() = default;
    ~PaletteAssigner() { destroy(); }
    PaletteAssigner(const PaletteAssigner&) = delete;
    PaletteAssigner& operator=(const PaletteAssigner&) = delete;

    // max_points: points per slice (clamped to the storage-buffer range); max_k: palette entries.
    splatcore::Status init(Context& context, std::size_t max_points, std::uint32_t max_k,
                           std::uint32_t workgroup_size = 64, PaletteKernel kernel = PaletteKernel::direct,
                           std::uint32_t tile = 256);
    void destroy();

    // Labels n points (kSh1Dims floats each) against soa (soa.k <= max_k). Blocks until done.
    splatcore::Status assign(const float* points, std::size_t n, const splatcore::CentroidSoa& soa,
                             std::uint16_t* labels);

    // The hook for splatcore::PaletteParams::assigner; a failed call falls back to the CPU kernel.
    splatcore::PaletteAssigner as_assigner();

    std::size_t slice_points() const { return m_slice_points; }
    std::uint32_t max_k() const { return m_max_k; }
    // Totals since init: GPU time inside the dispatches' command buffers (upload copies, dispatches,
    // label copy) and host wall time of assign() calls, both in ms; calls and slices submitted.
    double gpu_ms() const { return m_gpu_ms; }
    double wall_ms() const { return m_wall_ms; }
    std::uint64_t calls() const { return m_calls; }
    std::uint64_t submits() const { return m_submits; }

private:
    splatcore::Status run_slice(const float* points, std::size_t n, std::uint32_t k, std::uint32_t stride);

    Context* m_context = nullptr;
    std::size_t m_slice_points = 0;
    std::uint32_t m_max_k = 0;
    std::uint32_t m_workgroup = 64;
    Buffer m_points, m_points_staging;
    Buffer m_centroids, m_centroids_staging;
    Buffer m_labels, m_labels_readback;
    DescriptorSetLayout m_layout;
    DescriptorPool m_pool;
    VkDescriptorSet m_set = VK_NULL_HANDLE;
    Pipeline m_pipeline;
    VkCommandPool m_cmd_pool = VK_NULL_HANDLE;
    VkCommandBuffer m_cmd = VK_NULL_HANDLE;
    VkFence m_fence = VK_NULL_HANDLE;
    VkQueryPool m_queries = VK_NULL_HANDLE;
    double m_gpu_ms = 0.0;
    double m_wall_ms = 0.0;
    std::uint64_t m_calls = 0;
    std::uint64_t m_submits = 0;
    bool m_centroids_dirty = true;  // upload the centroids with the next slice
    std::size_t m_centroid_bytes = 0;
};

}  // namespace splatrender
