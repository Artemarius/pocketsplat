// palettebench - headless SH1 palette trainer bench (Phase 8 B, docs/sh1-palette-research.md §4).
//
// Trains palettes with every combination of the given trainers, sizes, epochs, seeds and caps
// over one scene's SH1 vectors and writes one CSV row per run: loss (MSE in SH1 space), dead
// entries, used-code entropy, distance pairs evaluated, and wall times. The same binary runs on
// the desktop (losses; wall times there are indicative only) and on the phones (wall times: pushed
// to /data/local/tmp like sortbench).
//
// Input: a scene (.ply, RDF -> RUB as splatconv does; .spz), truncated to SH 1 and put in Morton
// order exactly like `splatconv pack`, so the vectors are the ones an import trains on; or a raw
// .sh1 dump of those vectors (--write-sh1), which is what goes to the phone.
//
// .sh1 layout (little-endian): "PSH1", u32 version = 1, u32 count, u32 dims = 9, then count x 9
// float32, coefficient-major per splat (SplatCloud::sh at degree 1).
//
// Phase 11 (docs/e-means-vs-lloyd.md, "Across dimensions"; desktop only, CLAUDE.md §2.1 exception):
// --write-sh3 dumps a degree-3 scene's 45 SH coefficients per splat (bands 1-3, same preparation,
// no truncation) to a .sh3 file ("PSH3", same header with dims = 45). A .sh3 input runs the
// d-generic trainers of palette_nd.h on the bands chosen with --bands (1 -> d = 9, 2 -> 15,
// 3 -> 21, 123 -> 45), with their own CSV columns; Lloyd runs also write one 'trace' row per epoch.

#include <algorithm>
#include <cinttypes>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <random>
#include <string>
#include <thread>
#include <vector>

#include "palette_nd.h"
#include "splatcore/cleaning.h"
#include "splatcore/coords.h"
#include "splatcore/palette.h"
#include "splatcore/ply_io.h"
#include "splatcore/spz_io.h"

namespace {

namespace fs = std::filesystem;
using splatcore::PaletteTrainer;

constexpr char kMagic[4] = {'P', 'S', 'H', '1'};
constexpr std::uint32_t kVersion = 1;

void usage() {
    std::fprintf(
        stderr,
        "palettebench - SH1 palette trainer bench (Phase 8 B)\n"
        "\n"
        "  palettebench <scene.ply|scene.spz|vectors.sh1> [options]\n"
        "\n"
        "  --write-sh1 FILE      write the SH1 vectors (pack order) to FILE and exit\n"
        "  --trainer LIST        lloyd,hamerly,emeans (default emeans)\n"
        "  --k LIST              palette sizes (default 4096)\n"
        "  --epochs LIST         epochs per run (default 3)\n"
        "  --seed LIST           seeds (default 1)\n"
        "  --cap LIST            training cap in points per palette entry, 0 = all (default 0)\n"
        "  --threads N           training threads (default 0 = all hardware threads)\n"
        "  --batch B             e-means batch size (default 0 = scaling law)\n"
        "  --alpha0 A            e-means initial step (default 0 = scaling law)\n"
        "  --repeat R            run each configuration R times (default 1)\n"
        "  --csv FILE            append rows to FILE (header written if new); default stdout\n"
        "  --label TEXT          free text for the 'label' column (machine, build, ...)\n"
        "\n"
        "\n"
        "Phase 11, d-generic trainers (desktop study; docs/e-means-vs-lloyd.md):\n"
        "  palettebench <scene.ply|scene.spz> --write-sh3 FILE   bands 1-3 (45 floats per splat)\n"
        "  palettebench <vectors.sh3> [options above] [--bands LIST] [--batch-law LIST]\n"
        "  --bands LIST          1, 2, 3, 123, ... (default 1): SH bands that form the vector\n"
        "  --trainer LIST        lloyd,emeans here (lloyd also writes a 'trace' row per epoch)\n"
        "  --batch-law LIST      auto,knee,knee8 (default auto: knee / 8 up to d = 16, knee above)\n"
        "  --write-snapped FILE  one run only: write the input .sh3 with the bands' columns\n"
        "                        replaced by their palette entries (same order)\n"
        "  --write-palette FILE  one run only, band 1: the palette entries as a .sh1 file\n"
        "                        (splatconv pack --palette-entries)\n"
        "  --check-production    bands 1 only: also train with splatcore and require identical\n"
        "                        palettes and labels (exit 1 otherwise)\n"
        "  --revival LIST        v1,v2,off (default v1 = splatcore's): e-means dead-cluster revival\n"
        "                        (Phase 13, docs/sh1-palette-research.md 3.2); with a .sh1 input it\n"
        "                        selects the d-generic trainers (band 1)\n"
        "  palettebench --self-test    d-generic trainers against splatcore on synthetic data\n"
        "\n"
        "LIST is comma separated. The CSV row of each run is also printed to stderr.\n");
}

std::vector<std::string> split(const std::string& s) {
    std::vector<std::string> out;
    std::size_t start = 0;
    while (start <= s.size()) {
        const std::size_t comma = s.find(',', start);
        const std::size_t end = comma == std::string::npos ? s.size() : comma;
        if (end > start) out.push_back(s.substr(start, end - start));
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    return out;
}

bool parse_u64(const std::string& s, std::uint64_t& out) {
    char* end = nullptr;
    const unsigned long long v = std::strtoull(s.c_str(), &end, 10);
    if (s.empty() || end == nullptr || *end != '\0') return false;
    out = v;
    return true;
}

bool parse_list(const std::string& s, std::vector<std::uint64_t>& out) {
    out.clear();
    for (const std::string& item : split(s)) {
        std::uint64_t v = 0;
        if (!parse_u64(item, v)) return false;
        out.push_back(v);
    }
    return !out.empty();
}

bool has_ext(const std::string& path, const char* ext) {
    std::string e = fs::path(path).extension().string();
    std::transform(e.begin(), e.end(), e.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return e == ext;
}

// SH1 vectors of a scene in pack order (see the file comment).
bool load_scene_sh1(const std::string& path, std::vector<float>& sh1, std::string& error) {
    splatcore::Result<splatcore::SplatCloud> read =
        has_ext(path, ".ply")   ? splatcore::read_ply(fs::path(path))
        : has_ext(path, ".spz") ? splatcore::read_spz(fs::path(path))
                                : splatcore::Result<splatcore::SplatCloud>::failure(
                                      "unsupported input extension (.ply, .spz, .sh1)");
    if (!read) {
        error = read.error();
        return false;
    }
    splatcore::SplatCloud& cloud = read.value();
    if (has_ext(path, ".ply")) {
        splatcore::convert_coordinates(cloud, splatcore::CoordSystem::kRdf, splatcore::CoordSystem::kRub);
    }
    if (cloud.sh_degree < 1) {
        error = "scene has no SH1 coefficients (degree 0)";
        return false;
    }
    if (cloud.sh_degree > 1) splatcore::truncate_sh(cloud, 1);
    splatcore::reorder_morton(cloud, splatcore::robust_aabb(cloud));
    sh1 = std::move(cloud.sh);
    return true;
}

bool read_sh1(const std::string& path, std::vector<float>& sh1, std::string& error) {
    std::ifstream in(path, std::ios::binary);
    char magic[4] = {};
    std::uint32_t header[3] = {};
    in.read(magic, 4);
    in.read(reinterpret_cast<char*>(header), sizeof(header));
    if (!in || std::memcmp(magic, kMagic, 4) != 0 || header[0] != kVersion ||
        header[2] != splatcore::kSh1Dims) {
        error = "not a version-1 .sh1 file: " + path;
        return false;
    }
    sh1.resize(static_cast<std::size_t>(header[1]) * splatcore::kSh1Dims);
    in.read(reinterpret_cast<char*>(sh1.data()), static_cast<std::streamsize>(sh1.size() * sizeof(float)));
    if (!in) {
        error = "truncated .sh1 file: " + path;
        return false;
    }
    return true;
}

bool write_sh1(const std::string& path, const std::vector<float>& sh1) {
    std::ofstream out(path, std::ios::binary);
    const std::uint32_t header[3] = {kVersion, static_cast<std::uint32_t>(sh1.size() / splatcore::kSh1Dims),
                                     static_cast<std::uint32_t>(splatcore::kSh1Dims)};
    out.write(kMagic, 4);
    out.write(reinterpret_cast<const char*>(header), sizeof(header));
    out.write(reinterpret_cast<const char*>(sh1.data()),
              static_cast<std::streamsize>(sh1.size() * sizeof(float)));
    return static_cast<bool>(out.flush());
}

constexpr char kMagic3[4] = {'P', 'S', 'H', '3'};
constexpr std::uint32_t kSh3Dims = 45;  // 15 coefficients (bands 1-3) x 3 channels

// Bands 1-3 of a degree-3 scene in pack order (the .sh1 preparation without the truncation).
bool load_scene_sh3(const std::string& path, std::vector<float>& sh3, std::string& error) {
    splatcore::Result<splatcore::SplatCloud> read =
        has_ext(path, ".ply") ? splatcore::read_ply(fs::path(path))
        : has_ext(path, ".spz")
            ? splatcore::read_spz(fs::path(path))
            : splatcore::Result<splatcore::SplatCloud>::failure("unsupported input extension (.ply, .spz)");
    if (!read) {
        error = read.error();
        return false;
    }
    splatcore::SplatCloud& cloud = read.value();
    if (cloud.sh_degree != 3) {
        error = "--write-sh3 needs a scene at SH degree 3, got degree " + std::to_string(cloud.sh_degree);
        return false;
    }
    if (has_ext(path, ".ply")) {
        splatcore::convert_coordinates(cloud, splatcore::CoordSystem::kRdf, splatcore::CoordSystem::kRub);
    }
    splatcore::reorder_morton(cloud, splatcore::robust_aabb(cloud));
    sh3 = std::move(cloud.sh);
    return true;
}

bool read_vectors(const std::string& path, const char* magic, std::uint32_t dims, std::vector<float>& out,
                  std::string& error) {
    std::ifstream in(path, std::ios::binary);
    char got[4] = {};
    std::uint32_t header[3] = {};
    in.read(got, 4);
    in.read(reinterpret_cast<char*>(header), sizeof(header));
    if (!in || std::memcmp(got, magic, 4) != 0 || header[0] != kVersion || header[2] != dims) {
        error = "not a version-1 file of " + std::to_string(dims) + "-float vectors: " + path;
        return false;
    }
    out.resize(static_cast<std::size_t>(header[1]) * dims);
    in.read(reinterpret_cast<char*>(out.data()), static_cast<std::streamsize>(out.size() * sizeof(float)));
    if (!in) {
        error = "truncated file: " + path;
        return false;
    }
    return true;
}

bool write_vectors(const std::string& path, const char* magic, std::uint32_t dims,
                   const std::vector<float>& v) {
    std::ofstream out(path, std::ios::binary);
    const std::uint32_t header[3] = {kVersion, static_cast<std::uint32_t>(v.size() / dims), dims};
    out.write(magic, 4);
    out.write(reinterpret_cast<const char*>(header), sizeof(header));
    out.write(reinterpret_cast<const char*>(v.data()),
              static_cast<std::streamsize>(v.size() * sizeof(float)));
    return static_cast<bool>(out.flush());
}

// Floats of the .sh3 vector that a band list selects: band b holds coefficients b^2 - 1 .. b^2 + 2b - 1.
bool band_columns(const std::string& bands, std::vector<std::uint32_t>& columns) {
    columns.clear();
    int last = 0;
    for (const char ch : bands) {
        const int b = ch - '0';
        if (b < 1 || b > 3 || b <= last) return false;  // ascending, each band once
        last = b;
        for (int coeff = b * b - 1; coeff < (b + 1) * (b + 1) - 1; ++coeff) {
            for (int channel = 0; channel < 3; ++channel)
                columns.push_back(static_cast<std::uint32_t>(3 * coeff + channel));
        }
    }
    return !columns.empty();
}

std::vector<float> select_columns(const std::vector<float>& sh3, const std::vector<std::uint32_t>& columns,
                                  std::size_t stride = kSh3Dims) {
    const std::size_t count = sh3.size() / stride;
    const std::size_t dims = columns.size();
    std::vector<float> out(count * dims);
    for (std::size_t i = 0; i < count; ++i) {
        for (std::size_t d = 0; d < dims; ++d) out[i * dims + d] = sh3[i * stride + columns[d]];
    }
    return out;
}

// Bit-exact comparison of a d-generic palette with splatcore's for the same parameters (d = 9).
bool matches_production(const float* x, std::size_t count, const palettebench::NdParams& nd,
                        const palettebench::NdPalette& got, std::string& why) {
    splatcore::PaletteParams params;
    params.k = nd.k;
    params.epochs = nd.epochs;
    params.trainer =
        nd.trainer == palettebench::NdTrainer::kLloyd ? PaletteTrainer::kLloyd : PaletteTrainer::kEMeans;
    params.seed = nd.seed;
    params.threads = nd.threads;
    params.batch = nd.batch;
    params.alpha0 = nd.alpha0;
    const splatcore::Result<splatcore::Sh1Palette> want = splatcore::train_sh1_palette(x, count, params);
    if (!want) {
        why = want.error();
        return false;
    }
    const splatcore::Sh1Palette& w = want.value();
    if (w.centroids.size() != got.centroids.size() ||
        std::memcmp(w.centroids.data(), got.centroids.data(), w.centroids.size() * sizeof(float)) != 0) {
        why = "centroids differ";
        return false;
    }
    if (w.labels != got.labels) {
        why = "labels differ";
        return false;
    }
    if (w.stats.pairs != got.stats.pairs || w.stats.epochs_run != got.stats.epochs_run ||
        w.stats.revived != got.stats.revived || w.stats.batch != got.stats.batch ||
        w.stats.mse != got.stats.mse) {
        why = "statistics differ";
        return false;
    }
    return true;
}

// Synthetic clustered vectors: `centres` blobs, every 17th vector a duplicate of the one before
// (exact ties in the assignment).
std::vector<float> synthetic(std::size_t count, std::uint32_t dims, std::uint32_t centres,
                             std::uint64_t seed) {
    std::mt19937_64 rng(seed);
    const auto unit = [&rng] {
        return static_cast<float>(static_cast<double>(rng() >> 40) * 0x1.0p-24) * 2.0f - 1.0f;
    };
    std::vector<float> c(static_cast<std::size_t>(centres) * dims);
    for (float& v : c) v = unit();
    std::vector<float> x(count * dims);
    for (std::size_t i = 0; i < count; ++i) {
        if (i % 17 == 16) {
            std::copy_n(&x[(i - 1) * dims], dims, &x[i * dims]);
            continue;
        }
        const std::size_t a = static_cast<std::size_t>(rng() % centres);
        for (std::uint32_t d = 0; d < dims; ++d) x[i * dims + d] = c[a * dims + d] + 0.05f * unit();
    }
    return x;
}

// Scalar scores in the documented order (palette_nd.cpp), for the kernel check.
std::uint16_t brute_nearest(const float* x, const float* centroids, std::uint32_t k, std::uint32_t dims) {
    float best = INFINITY;
    std::uint32_t best_j = 0;
    for (std::uint32_t j = 0; j < k; ++j) {
        const float* c = centroids + static_cast<std::size_t>(dims) * j;
        float norm = 0.0f;
        for (std::uint32_t d = 0; d < dims; ++d) norm += c[d] * c[d];
        const auto t = [&](std::uint32_t d) { return x[d] * c[d]; };
        const std::uint32_t blocks = dims >= 8 ? dims / 8 : 0;
        float acc = blocks == 0 ? t(0) : 0.0f;
        for (std::uint32_t b = 0; b < blocks; ++b) {
            const std::uint32_t o = 8 * b;
            const float tree =
                ((t(o) + t(o + 1)) + (t(o + 2) + t(o + 3))) + ((t(o + 4) + t(o + 5)) + (t(o + 6) + t(o + 7)));
            acc = b == 0 ? tree : acc + tree;
        }
        for (std::uint32_t d = blocks == 0 ? 1 : 8 * blocks; d < dims; ++d) acc = acc + t(d);
        const float score = 0.5f * norm - acc;
        if (score < best) best = score, best_j = j;
    }
    return static_cast<std::uint16_t>(best_j);
}

int self_test() {
    int failures = 0;
    const auto check = [&failures](bool ok, const std::string& what) {
        std::fprintf(stderr, "%s %s\n", ok ? "ok  " : "FAIL", what.c_str());
        failures += ok ? 0 : 1;
    };
    // 1. d = 9: the d-generic trainers reproduce splatcore bit for bit (k within one and across
    //    several kernel tiles, a count that leaves a partial group of four, 1 and 3 threads).
    constexpr std::size_t kCount = 6001;
    for (const std::uint32_t k : {64u, 600u}) {
        for (const std::uint32_t threads : {1u, 3u}) {
            const std::vector<float> x = synthetic(kCount, 9, 80, 7 + k);
            for (const auto trainer : {palettebench::NdTrainer::kLloyd, palettebench::NdTrainer::kEMeans}) {
                palettebench::NdParams nd;
                nd.dims = 9;
                nd.k = k;
                nd.epochs = trainer == palettebench::NdTrainer::kLloyd ? 6 : 3;
                nd.trainer = trainer;
                nd.seed = 3;
                nd.threads = threads;
                palettebench::NdPalette got;
                std::string error, why;
                const bool trained = palettebench::train_nd_palette(x.data(), kCount, nd, got, error);
                const bool same = trained && matches_production(x.data(), kCount, nd, got, why);
                check(same, std::string("d=9 ") + palettebench::nd_trainer_name(trainer) +
                                " k=" + std::to_string(k) + " threads=" + std::to_string(threads) +
                                (same ? "" : ": " + (trained ? why : error)));
            }
        }
    }
    // 2. The knee / 8 law is splatcore's schedule.
    bool same_law = true;
    for (const std::size_t n : {std::size_t{300000}, std::size_t{1700000}, std::size_t{4050000}}) {
        for (const std::uint32_t k : {1024u, 4096u, 16384u}) {
            for (const std::uint32_t e : {1u, 3u, 5u}) {
                const palettebench::NdSchedule a =
                    palettebench::nd_schedule(n, k, e, palettebench::BatchLaw::kKnee8);
                const splatcore::EMeansSchedule b = splatcore::emeans_schedule(n, k, e);
                same_law = same_law && a.batch == b.batch && a.alpha0 == b.alpha0;
            }
        }
    }
    check(same_law, "knee/8 law = splatcore::emeans_schedule");
    // 3. The kernel against scalar scores at the study's lengths and a short one.
    for (const std::uint32_t dims : {3u, 9u, 15u, 21u, 45u}) {
        constexpr std::size_t n = 1003;
        constexpr std::uint32_t k = 1100;
        const std::vector<float> x = synthetic(n, dims, 50, dims);
        const std::vector<float> c = synthetic(k, dims, 50, dims + 100);
        std::vector<std::uint16_t> labels(n);
        palettebench::assign_nd(x.data(), n, c.data(), k, dims, labels.data(), 3);
        std::size_t wrong = 0;
        for (std::size_t i = 0; i < n; ++i)
            wrong += labels[i] != brute_nearest(&x[i * dims], c.data(), k, dims);
        check(wrong == 0, "kernel d=" + std::to_string(dims) + " k=" + std::to_string(k) + ": " +
                              std::to_string(wrong) + " labels differ from scalar scores");
    }
    // 4. The second-best gap (v2's removal cost) against exact d2 - d1, with an exact duplicate
    //    centroid (its points must get a zero gap). Scores cancel for near-ties: absolute tolerance
    //    relative to the vectors' squared norms.
    for (const std::uint32_t dims : {3u, 9u, 45u}) {
        constexpr std::size_t n = 1003;
        constexpr std::uint32_t k = 1100;
        const std::vector<float> x = synthetic(n, dims, 50, dims + 7);
        std::vector<float> c = synthetic(k, dims, 50, dims + 107);
        std::copy_n(c.begin(), dims, c.begin() + dims);  // entry 1 = entry 0
        std::vector<std::uint16_t> labels(n), plain(n);
        std::vector<float> gaps(n);
        palettebench::assign_nd_gap(x.data(), n, c.data(), k, dims, labels.data(), gaps.data(), 3);
        palettebench::assign_nd(x.data(), n, c.data(), k, dims, plain.data(), 3);
        double max_norm = 0.0;
        for (std::uint32_t j = 0; j < k; ++j) {
            double s = 0.0;
            for (std::uint32_t d = 0; d < dims; ++d) s += double(c[j * dims + d]) * c[j * dims + d];
            max_norm = std::max(max_norm, s);
        }
        std::size_t bad = 0, dup_points = 0, dup_nonzero = 0;
        for (std::size_t i = 0; i < n; ++i) {
            double d1 = std::numeric_limits<double>::infinity(), d2 = d1, xx = 0.0;
            for (std::uint32_t j = 0; j < k; ++j) {
                double s = 0.0;
                for (std::uint32_t d = 0; d < dims; ++d) {
                    const double v = double(x[i * dims + d]) - c[j * dims + d];
                    s += v * v;
                }
                if (s < d1)
                    d2 = d1, d1 = s;
                else if (s < d2)
                    d2 = s;
            }
            for (std::uint32_t d = 0; d < dims; ++d) xx += double(x[i * dims + d]) * x[i * dims + d];
            const double tol = 1e-5 * (xx + max_norm);
            bad += (labels[i] != plain[i] || std::abs(double(gaps[i]) - (d2 - d1)) > tol) ? 1 : 0;
            if (labels[i] == 0) {
                ++dup_points;
                dup_nonzero += gaps[i] != 0.0f ? 1 : 0;
            }
        }
        check(bad == 0 && dup_nonzero == 0,
              "gap kernel d=" + std::to_string(dims) + ": " + std::to_string(bad) + " labels/gaps off, " +
                  std::to_string(dup_nonzero) + " of " + std::to_string(dup_points) +
                  " points of a duplicated entry with a nonzero gap");
    }
    // 5. Revival arms (Phase 13): off revives nothing, v2 is deterministic and its counts add up.
    {
        const std::vector<float> x = synthetic(kCount, 9, 80, 11);
        const auto run = [&](palettebench::Revival revival, palettebench::NdPalette& p) {
            palettebench::NdParams nd;
            nd.dims = 9;
            nd.k = 600;
            nd.epochs = 3;
            nd.trainer = palettebench::NdTrainer::kEMeans;
            nd.seed = 5;
            nd.threads = 3;
            nd.revival = revival;
            std::string error;
            return palettebench::train_nd_palette(x.data(), kCount, nd, p, error);
        };
        palettebench::NdPalette off, v1, a, b;
        const bool ok = run(palettebench::Revival::kOff, off) && run(palettebench::Revival::kV1, v1) &&
                        run(palettebench::Revival::kV2, a) && run(palettebench::Revival::kV2, b);
        std::uint32_t total = a.stats.revived_first;
        for (std::uint32_t r : a.stats.revived_by_epoch) total += r;
        check(ok && off.stats.revived == 0, "revival off: no revivals");
        check(ok && a.centroids == b.centroids && a.labels == b.labels, "revival v2: deterministic");
        check(ok && total == a.stats.revived && std::isfinite(a.stats.mse) && a.stats.mse > 0.0,
              "revival v2: " + std::to_string(a.stats.revived) + " revivals (" +
                  std::to_string(a.stats.revived_first) +
                  " at the first check), mse v2 / v1 / off = " + std::to_string(a.stats.mse) + " / " +
                  std::to_string(v1.stats.mse) + " / " + std::to_string(off.stats.mse));
    }
    std::fprintf(stderr, "%s\n",
                 failures == 0 ? "palettebench self-test passed" : "palettebench self-test FAILED");
    return failures == 0 ? 0 : 1;
}

const char* kNdCsvHeader =
    "label,input,count,bands,dims,trainer,batch_law,k,epochs,seed,threads,batch,alpha0,updates,revived,"
    "source,"
    "epochs_run,pairs,mse,dead,used_entropy_bits,energy,variance,train_ms,wall_ms,"
    "revival,revived_first,revived_by_epoch,v1_revived_nonredundant,err_p99,err_p999,err_max,nn_p01,nn_p10,"
    "nn_median,near_dup_10,near_dup_25,exact_dup\n";

const char* kCsvHeader =
    "label,input,count,trainer,k,epochs,seed,cap_per_entry,train_count,threads,batch,alpha0,updates,revived,"
    "epochs_run,pairs,mse,dead,used_entropy_bits,train_ms,wall_ms\n";

struct NdOptions {
    std::vector<std::string> bands = {"1"};
    std::vector<palettebench::NdTrainer> trainers;
    std::vector<palettebench::BatchLaw> laws = {palettebench::BatchLaw::kAuto};
    std::vector<palettebench::Revival> revivals = {palettebench::Revival::kV1};
    std::vector<std::uint64_t> ks, epochs, seeds;
    std::uint64_t threads = 0, batch = 0;
    double alpha0 = 0.0;
    bool check_production = false;
    std::string csv_path, label;
    std::string write_snapped;  // one run only: the input with the bands' columns snapped to the palette
    std::string write_palette;  // one run only, band 1: the palette entries as a PSH1 file
};

// The d-generic runs over a .sh3 file, or a .sh1 file (band 1 only): every band list x k x law x
// trainer x revival x epochs x seed.
int run_nd(const std::string& input, const NdOptions& o) {
    std::vector<float> sh3;
    std::string error;
    const bool is_sh1 = has_ext(input, ".sh1");
    const std::size_t stride = is_sh1 ? splatcore::kSh1Dims : kSh3Dims;
    if (is_sh1 && (o.bands.size() != 1 || o.bands[0] != "1")) {
        std::fprintf(stderr, "palettebench: a .sh1 input holds band 1 only\n");
        return 1;
    }
    if (is_sh1 ? !read_sh1(input, sh3, error) : !read_vectors(input, kMagic3, kSh3Dims, sh3, error)) {
        std::fprintf(stderr, "palettebench: %s\n", error.c_str());
        return 1;
    }
    std::ofstream csv_file;
    if (!o.csv_path.empty()) {
        const bool fresh = !fs::exists(o.csv_path) || fs::file_size(o.csv_path) == 0;
        csv_file.open(o.csv_path, std::ios::binary | std::ios::app);
        if (!csv_file) {
            std::fprintf(stderr, "palettebench: cannot open %s\n", o.csv_path.c_str());
            return 1;
        }
        if (fresh) csv_file << kNdCsvHeader << std::flush;
    } else {
        std::fputs(kNdCsvHeader, stdout);
    }
    const auto emit = [&csv_file](const char* row) {
        if (csv_file.is_open()) {
            csv_file << row << std::flush;
            std::fputs(row, stderr);
        } else {
            std::fputs(row, stdout);
            std::fflush(stdout);
        }
    };
    const std::string input_name = fs::path(input).filename().string();
    const unsigned hw = std::max(1u, std::thread::hardware_concurrency());
    const unsigned threads = o.threads != 0 ? static_cast<unsigned>(o.threads) : hw;
    int status = 0;
    if ((!o.write_snapped.empty() || !o.write_palette.empty()) &&
        o.bands.size() * o.ks.size() * o.laws.size() * o.trainers.size() * o.revivals.size() *
                o.epochs.size() * o.seeds.size() !=
            1) {
        std::fprintf(stderr, "palettebench: --write-snapped and --write-palette take exactly one run\n");
        return 1;
    }
    for (const std::string& bands : o.bands) {
        std::vector<std::uint32_t> columns;
        if (!band_columns(bands, columns)) {
            std::fprintf(stderr, "palettebench: bad band list %s\n", bands.c_str());
            return 1;
        }
        const std::vector<float> x = select_columns(sh3, columns, stride);
        const auto dims = static_cast<std::uint32_t>(columns.size());
        const std::size_t count = x.size() / dims;
        double energy = 0.0, variance = 0.0;
        palettebench::vector_moments(x.data(), count, dims, energy, variance);
        for (const std::uint64_t k : o.ks) {
            for (const palettebench::BatchLaw law : o.laws) {
                for (const palettebench::NdTrainer trainer : o.trainers) {
                    // Lloyd ignores the batch law and the revival: run it once, with the first of each.
                    if (trainer == palettebench::NdTrainer::kLloyd && law != o.laws.front()) continue;
                    for (const palettebench::Revival revival : o.revivals) {
                        if (trainer == palettebench::NdTrainer::kLloyd && revival != o.revivals.front())
                            continue;
                        const char* revival_name = trainer == palettebench::NdTrainer::kLloyd
                                                       ? "-"
                                                       : palettebench::revival_name(revival);
                        for (const std::uint64_t e : o.epochs) {
                            for (const std::uint64_t seed : o.seeds) {
                                palettebench::NdParams params;
                                params.dims = dims;
                                params.k = static_cast<std::uint32_t>(k);
                                params.epochs = static_cast<std::uint32_t>(e);
                                params.trainer = trainer;
                                params.seed = seed;
                                params.threads = static_cast<std::uint32_t>(o.threads);
                                params.batch = static_cast<std::uint32_t>(o.batch);
                                params.alpha0 = o.alpha0;
                                params.law = law;
                                params.revival = revival;
                                const char* law_name = trainer == palettebench::NdTrainer::kLloyd
                                                           ? "-"
                                                           : palettebench::batch_law_name(
                                                                 palettebench::resolve_batch_law(law, dims));
                                char prefix[512];
                                std::snprintf(prefix, sizeof(prefix),
                                              "%s,%s,%zu,%s,%u,%s,%s,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%u",
                                              o.label.c_str(), input_name.c_str(), count, bands.c_str(), dims,
                                              palettebench::nd_trainer_name(trainer), law_name, k, e, seed,
                                              threads);
                                params.trace = [&](const palettebench::NdTracePoint& t) {
                                    char row[1024];
                                    std::snprintf(row, sizeof(row),
                                                  "%s,0,0,0,0,trace,%u,%" PRIu64
                                                  ",%.9g,%u,%.6g,%.9g,%.9g,%.1f,%.1f,,,,,,,,,,,,,\n",
                                                  prefix, t.epoch, t.pairs, t.mse, t.dead, t.used_entropy,
                                                  energy, variance, t.ms, t.ms);
                                    emit(row);
                                };
                                palettebench::NdPalette p;
                                if (!palettebench::train_nd_palette(x.data(), count, params, p, error)) {
                                    std::fprintf(stderr, "palettebench: %s\n", error.c_str());
                                    status = 1;
                                    continue;
                                }
                                const palettebench::NdStats& st = p.stats;
                                std::string by_epoch;
                                for (std::size_t i = 0; i < st.revived_by_epoch.size(); ++i)
                                    by_epoch += (i ? "|" : "") + std::to_string(st.revived_by_epoch[i]);
                                char row[2048];
                                std::snprintf(row, sizeof(row),
                                              "%s,%u,%.6g,%u,%u,run,%u,%" PRIu64
                                              ",%.9g,%u,%.6g,%.9g,%.9g,%.1f,%.1f,%s,%u,%s,%u,%.9g,%.9g,%.9g,%"
                                              ".9g,%.9g,%.9g,%u,%u,%u\n",
                                              prefix, st.batch, st.alpha0, st.updates, st.revived,
                                              st.epochs_run, st.pairs, st.mse, st.dead, st.used_entropy,
                                              energy, variance, st.train_ms, st.wall_ms, revival_name,
                                              st.revived_first, by_epoch.c_str(), st.v1_revived_nonredundant,
                                              st.err_p99, st.err_p999, st.err_max, st.nn_p01, st.nn_p10,
                                              st.nn_median, st.near_dup_10, st.near_dup_25, st.exact_dup);
                                emit(row);
                                if (!o.write_palette.empty()) {
                                    if (dims != splatcore::kSh1Dims ||
                                        !write_sh1(o.write_palette, p.centroids)) {
                                        std::fprintf(stderr, "palettebench: cannot write %s (band 1 only)\n",
                                                     o.write_palette.c_str());
                                        return 1;
                                    }
                                }
                                if (!o.write_snapped.empty()) {
                                    std::vector<float> snapped = sh3;
                                    for (std::size_t i = 0; i < count; ++i) {
                                        const float* c =
                                            p.centroids.data() + static_cast<std::size_t>(dims) * p.labels[i];
                                        for (std::size_t d = 0; d < dims; ++d)
                                            snapped[i * stride + columns[d]] = c[d];
                                    }
                                    if (is_sh1
                                            ? !write_sh1(o.write_snapped, snapped)
                                            : !write_vectors(o.write_snapped, kMagic3, kSh3Dims, snapped)) {
                                        std::fprintf(stderr, "palettebench: cannot write %s\n",
                                                     o.write_snapped.c_str());
                                        return 1;
                                    }
                                }
                                if (o.check_production) {
                                    std::string why;
                                    const bool same = dims == splatcore::kSh1Dims &&
                                                      matches_production(x.data(), count, params, p, why);
                                    std::fprintf(
                                        stderr, "palettebench: production check %s%s%s\n",
                                        same ? "IDENTICAL" : "FAILED", same ? "" : ": ",
                                        same ? "" : (dims == splatcore::kSh1Dims ? why.c_str() : "d != 9"));
                                    status = same ? status : 1;
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    return status;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2 || std::strcmp(argv[1], "--help") == 0 || std::strcmp(argv[1], "-h") == 0) {
        usage();
        return argc < 2 ? 1 : 0;
    }
    if (std::strcmp(argv[1], "--self-test") == 0) return self_test();
    const std::string input = argv[1];
    std::string write_path, write_sh3_path, csv_path, label;
    std::vector<PaletteTrainer> trainers = {PaletteTrainer::kEMeans};
    std::vector<std::string> trainer_names = {"emeans"};
    NdOptions nd;
    bool nd_requested = false;  // --revival: the d-generic trainers, also for a .sh1 input
    std::vector<std::uint64_t> ks = {4096}, epochs = {3}, seeds = {1}, caps = {0};
    std::uint64_t threads = 0, batch = 0, repeat = 1;
    double alpha0 = 0.0;
    for (int i = 2; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--check-production") {
            nd.check_production = true;
            continue;
        }
        if (i + 1 >= argc) {
            std::fprintf(stderr, "palettebench: %s needs a value\n", arg.c_str());
            return 1;
        }
        const std::string value = argv[++i];
        bool ok = true;
        if (arg == "--write-sh1") {
            write_path = value;
        } else if (arg == "--write-snapped") {
            nd.write_snapped = value;
        } else if (arg == "--write-palette") {
            nd.write_palette = value;
        } else if (arg == "--write-sh3") {
            write_sh3_path = value;
        } else if (arg == "--bands") {
            nd.bands = split(value);
            ok = !nd.bands.empty();
        } else if (arg == "--batch-law") {
            nd.laws.clear();
            for (const std::string& l : split(value)) {
                if (l == "auto")
                    nd.laws.push_back(palettebench::BatchLaw::kAuto);
                else if (l == "knee")
                    nd.laws.push_back(palettebench::BatchLaw::kKnee);
                else if (l == "knee8")
                    nd.laws.push_back(palettebench::BatchLaw::kKnee8);
                else
                    ok = false;
            }
            ok = ok && !nd.laws.empty();
        } else if (arg == "--revival") {
            nd.revivals.clear();
            for (const std::string& r : split(value)) {
                if (r == "v1")
                    nd.revivals.push_back(palettebench::Revival::kV1);
                else if (r == "v2")
                    nd.revivals.push_back(palettebench::Revival::kV2);
                else if (r == "off")
                    nd.revivals.push_back(palettebench::Revival::kOff);
                else
                    ok = false;
            }
            ok = ok && !nd.revivals.empty();
            nd_requested = true;
        } else if (arg == "--csv") {
            csv_path = value;
        } else if (arg == "--label") {
            label = value;
        } else if (arg == "--trainer") {
            trainers.clear();
            trainer_names = split(value);
            for (const std::string& t : trainer_names) {
                if (t == "lloyd")
                    trainers.push_back(PaletteTrainer::kLloyd);
                else if (t == "hamerly")
                    trainers.push_back(PaletteTrainer::kHamerly);
                else if (t == "emeans")
                    trainers.push_back(PaletteTrainer::kEMeans);
                else
                    ok = false;
            }
            ok = ok && !trainers.empty();
        } else if (arg == "--k") {
            ok = parse_list(value, ks);
            for (std::uint64_t k : ks) ok = ok && k >= 1 && k <= splatcore::kMaxPaletteSize;
        } else if (arg == "--epochs") {
            ok = parse_list(value, epochs);
        } else if (arg == "--seed") {
            ok = parse_list(value, seeds);
        } else if (arg == "--cap") {
            ok = parse_list(value, caps);
        } else if (arg == "--threads") {
            ok = parse_u64(value, threads);
        } else if (arg == "--batch") {
            ok = parse_u64(value, batch);
        } else if (arg == "--repeat") {
            ok = parse_u64(value, repeat) && repeat >= 1;
        } else if (arg == "--alpha0") {
            char* end = nullptr;
            alpha0 = std::strtod(value.c_str(), &end);
            ok = end != nullptr && *end == '\0' && alpha0 >= 0.0;
        } else {
            std::fprintf(stderr, "palettebench: unknown option %s\n", arg.c_str());
            return 1;
        }
        if (!ok) {
            std::fprintf(stderr, "palettebench: bad value for %s: %s\n", arg.c_str(), value.c_str());
            return 1;
        }
    }

    if (!write_sh3_path.empty()) {
        std::vector<float> sh3;
        std::string error;
        if (!load_scene_sh3(input, sh3, error)) {
            std::fprintf(stderr, "palettebench: %s\n", error.c_str());
            return 1;
        }
        if (!write_vectors(write_sh3_path, kMagic3, kSh3Dims, sh3)) {
            std::fprintf(stderr, "palettebench: cannot write %s\n", write_sh3_path.c_str());
            return 1;
        }
        std::fprintf(stderr, "palettebench: wrote %zu SH 1-3 vectors to %s\n", sh3.size() / kSh3Dims,
                     write_sh3_path.c_str());
        return 0;
    }
    if (has_ext(input, ".sh3") || (nd_requested && has_ext(input, ".sh1"))) {
        for (const std::string& t : trainer_names) {
            if (t == "lloyd") {
                nd.trainers.push_back(palettebench::NdTrainer::kLloyd);
            } else if (t == "emeans") {
                nd.trainers.push_back(palettebench::NdTrainer::kEMeans);
            } else {
                std::fprintf(stderr, "palettebench: trainer %s has no d-generic version\n", t.c_str());
                return 1;
            }
        }
        if (caps.size() != 1 || caps[0] != 0) {
            std::fprintf(stderr, "palettebench: no training cap with .sh3 input\n");
            return 1;
        }
        nd.ks = ks;
        nd.epochs = epochs;
        nd.seeds = seeds;
        nd.threads = threads;
        nd.batch = batch;
        nd.alpha0 = alpha0;
        nd.csv_path = csv_path;
        nd.label = label;
        return run_nd(input, nd);
    }

    std::vector<float> sh1;
    std::string error;
    const bool loaded =
        has_ext(input, ".sh1") ? read_sh1(input, sh1, error) : load_scene_sh1(input, sh1, error);
    if (!loaded) {
        std::fprintf(stderr, "palettebench: %s\n", error.c_str());
        return 1;
    }
    const std::size_t count = sh1.size() / splatcore::kSh1Dims;
    if (!write_path.empty()) {
        if (!write_sh1(write_path, sh1)) {
            std::fprintf(stderr, "palettebench: cannot write %s\n", write_path.c_str());
            return 1;
        }
        std::fprintf(stderr, "palettebench: wrote %zu SH1 vectors to %s\n", count, write_path.c_str());
        return 0;
    }

    std::ofstream csv_file;
    if (!csv_path.empty()) {
        const bool fresh = !fs::exists(csv_path) || fs::file_size(csv_path) == 0;
        csv_file.open(csv_path, std::ios::binary | std::ios::app);
        if (!csv_file) {
            std::fprintf(stderr, "palettebench: cannot open %s\n", csv_path.c_str());
            return 1;
        }
        if (fresh) csv_file << kCsvHeader << std::flush;
    } else {
        std::fputs(kCsvHeader, stdout);
    }
    const std::string input_name = fs::path(input).filename().string();
    const unsigned hw = std::max(1u, std::thread::hardware_concurrency());
    int status = 0;
    for (const std::uint64_t k : ks) {
        for (const std::uint64_t cap : caps) {
            for (const PaletteTrainer trainer : trainers) {
                for (const std::uint64_t e : epochs) {
                    for (const std::uint64_t seed : seeds) {
                        for (std::uint64_t r = 0; r < repeat; ++r) {
                            splatcore::PaletteParams params;
                            params.k = static_cast<std::uint32_t>(k);
                            params.epochs = static_cast<std::uint32_t>(e);
                            params.trainer = trainer;
                            params.seed = seed;
                            params.threads = static_cast<std::uint32_t>(threads);
                            params.batch = static_cast<std::uint32_t>(batch);
                            params.alpha0 = alpha0;
                            const std::uint64_t cap_points = cap * k;
                            params.train_cap =
                                cap == 0 || cap_points >= count ? 0u : static_cast<std::uint32_t>(cap_points);
                            const splatcore::Result<splatcore::Sh1Palette> p =
                                splatcore::train_sh1_palette(sh1.data(), count, params);
                            if (!p) {
                                std::fprintf(stderr, "palettebench: %s\n", p.error().c_str());
                                status = 1;
                                continue;
                            }
                            const splatcore::PaletteStats& s = p.value().stats;
                            char row[1024];
                            std::snprintf(row, sizeof(row),
                                          "%s,%s,%zu,%s,%u,%u,%" PRIu64 ",%" PRIu64
                                          ",%zu,%u,%u,%.6g,%u,%u,%u,%" PRIu64 ",%.9g,%u,%.6g,%.1f,%.1f\n",
                                          label.c_str(), input_name.c_str(), count,
                                          splatcore::palette_trainer_name(trainer), p.value().size(),
                                          params.epochs, seed, cap,
                                          params.train_cap != 0 ? std::size_t{params.train_cap} : count,
                                          params.threads != 0 ? params.threads : hw, s.batch, s.alpha0,
                                          s.updates, s.revived, s.epochs_run, s.pairs, s.mse, s.dead,
                                          s.used_entropy, s.train_ms, s.wall_ms);
                            if (csv_file.is_open()) {
                                csv_file << row << std::flush;
                                std::fputs(row, stderr);
                            } else {
                                std::fputs(row, stdout);
                                std::fflush(stdout);
                            }
                        }
                    }
                }
            }
        }
    }
    return status;
}
