#pragma once

// d-generic palette trainers for the Phase 11 desktop study (docs/e-means-vs-lloyd.md, "Across
// dimensions"): Lloyd and e-means over vectors of any length, so the same comparison as Phase 8 B
// runs on SH band 2 (d = 15), band 3 (d = 21) and bands 1-3 together (d = 45). Research code: it
// lives in palettebench, not in splatcore, and the shipping 9-D trainer (splatcore/palette.h) is
// untouched. CLAUDE.md §2.1 exception: nothing here enters the renderer, the pack or the app.
//
// The trainers are core/src/palette.cpp's Lloyd and e-means ported line for line with the vector
// length as a run-time value: the same initialisation, random draw order, update steps, empty-
// cluster splits, revival, finalisation and thread-order reductions. A score is computed in the
// same order of operations too (blocks of eight terms summed as the production tree, the rest added
// in sequence), so at d = 9 these trainers return the production palettes bit for bit
// (palettebench --self-test, ctest palettebench_nd_matches_production).

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace palettebench {

enum class NdTrainer { kLloyd, kEMeans };

// e-means batch law (arXiv 2611.09501 v1, Table 2; constants as printed there):
//   kKnee   "knee" law     B = 0.035  k^0.13 n^0.88 T^0.81 (the paper's default for n <= 2 M)
//   kKnee8  "knee / 8" law B = 0.0044 k^0.13 n^0.88 T^0.81 (the paper's law above 2 M; splatcore's)
//   kAuto   the reference code's choice by dimension (Faiss contrib/e_means: d <= 16 -> knee / 8,
//           above -> knee). At d = 9 this is the law splatcore uses.
enum class BatchLaw { kAuto, kKnee, kKnee8 };

const char* nd_trainer_name(NdTrainer trainer);  // "lloyd", "emeans"
const char* batch_law_name(BatchLaw law);        // "auto", "knee", "knee8"
BatchLaw resolve_batch_law(BatchLaw law, std::uint32_t dims);

struct NdSchedule {
    std::uint32_t batch = 0;
    double alpha0 = 0.0;
};
// Batch rounded to the nearest power of two (by ratio, ties up), clamped to [1, n]; alpha0 from
// Eq. 6 with Table 2's constants on that batch. kKnee8 equals splatcore::emeans_schedule.
NdSchedule nd_schedule(std::size_t n, std::uint32_t k, std::uint32_t epochs, BatchLaw law);

// One point of a Lloyd run, after `epoch` update steps: the loss, unused entries and work of the
// assignment pass that the next step starts with (epoch 0 = the initial centroids). See
// train_nd_palette for how it differs from a run stopped at that epoch.
struct NdTracePoint {
    std::uint32_t epoch = 0;
    double mse = 0.0;
    std::uint32_t dead = 0;
    double used_entropy = 0.0;
    std::uint64_t pairs = 0;  // training pairs up to and including this pass
    double ms = 0.0;          // since the start of the run
};

struct NdParams {
    std::uint32_t dims = 0;
    std::uint32_t k = 4096;
    std::uint32_t epochs = 25;
    NdTrainer trainer = NdTrainer::kLloyd;
    std::uint64_t seed = 1;
    std::uint32_t threads = 0;  // 0 = hardware
    std::uint32_t batch = 0;    // e-means; 0 = the law
    double alpha0 = 0.0;        // e-means; 0 = Eq. 6
    BatchLaw law = BatchLaw::kAuto;
    // Lloyd only: called after every assignment pass with that pass's loss over the training set
    // (every point: this study uses no training cap).
    std::function<void(const NdTracePoint&)> trace;
};

struct NdStats {
    double mse = 0.0;
    std::uint32_t dead = 0;
    double used_entropy = 0.0;
    std::uint32_t epochs_run = 0;
    std::uint64_t pairs = 0;
    std::uint32_t batch = 0;
    double alpha0 = 0.0;
    BatchLaw law = BatchLaw::kAuto;  // the law actually used (never kAuto for e-means)
    std::uint32_t updates = 0;
    std::uint32_t revived = 0;
    double train_ms = 0.0;
    double wall_ms = 0.0;
};

struct NdPalette {
    std::uint32_t dims = 0;
    std::vector<float> centroids;  // dims * k
    std::vector<std::uint16_t> labels;
    NdStats stats;
    std::uint32_t size() const { return dims == 0 ? 0 : static_cast<std::uint32_t>(centroids.size() / dims); }
};

// Trains over `count` vectors of params.dims floats each. Deterministic for a fixed seed and
// thread count. Returns false with `error` set for bad parameters.
//
// Lloyd's trace: the pass after `epoch` steps scores the centroids after that step and its
// empty-cluster splits. A run stopped at that epoch does not split after its last step, so the two
// differ only when that step left entries empty; at the last epoch they are the same palette.
bool train_nd_palette(const float* x, std::size_t count, const NdParams& params, NdPalette& out,
                      std::string& error);

// The trainers' assignment kernel on its own: nearest of k centroids (dims * k floats, AoS) for each
// of n points, lowest index on ties.
void assign_nd(const float* points, std::size_t n, const float* centroids, std::uint32_t k,
               std::uint32_t dims, std::uint16_t* labels, std::uint32_t threads);

// Mean of |x|^2 and mean of |x - mean|^2 (the loss of a one-entry palette) over the vectors.
void vector_moments(const float* x, std::size_t count, std::uint32_t dims, double& energy, double& variance);

}  // namespace palettebench
