#include "palette_nd.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <limits>
#include <mutex>
#include <numbers>
#include <numeric>
#include <queue>
#include <random>
#include <thread>
#include <unordered_set>
#include <utility>

#if defined(__AVX2__)
#include <immintrin.h>  // palettebench builds with AVX2 on x86-64 (tools/palettebench/CMakeLists.txt)
#define PALETTEBENCH_ND_AVX2 1
#endif

// No fused multiply-adds: the scores must round as splatcore's kernel rounds them (palette_nd.h).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

namespace palettebench {
namespace {

constexpr float kInf = std::numeric_limits<float>::infinity();

// splatcore::CentroidSoa with `dims` rows: row d of centroid j at c[d * stride + j], stride a
// multiple of 8, padding centroids zero with half norm +inf.
struct Soa {
    std::uint32_t k = 0;
    std::uint32_t dims = 0;
    std::uint32_t stride = 0;
    std::vector<float> c;
    std::vector<float> half_norm;
};

void fill_soa(Soa& soa, const float* aos, std::uint32_t k, std::uint32_t dims) {
    soa.k = k;
    soa.dims = dims;
    soa.stride = (k + 7u) & ~7u;
    soa.c.assign(static_cast<std::size_t>(dims) * soa.stride, 0.0f);
    soa.half_norm.assign(soa.stride, kInf);
    for (std::uint32_t j = 0; j < k; ++j) {
        float norm = 0.0f;
        for (std::uint32_t d = 0; d < dims; ++d) {
            const float v = aos[static_cast<std::size_t>(dims) * j + d];
            soa.c[static_cast<std::size_t>(d) * soa.stride + j] = v;
            norm += v * v;
        }
        soa.half_norm[j] = 0.5f * norm;
    }
}

float exact_sq_dist(const float* x, const float* aos, std::uint32_t label, std::uint32_t dims) {
    const float* c = aos + static_cast<std::size_t>(dims) * label;
    float d2 = 0.0f;
    for (std::uint32_t d = 0; d < dims; ++d) d2 += (x[d] - c[d]) * (x[d] - c[d]);
    return d2;
}

// The dot product's order of operations, for every kernel below: each full block of eight terms
// summed as ((t0 + t1) + (t2 + t3)) + ((t4 + t5) + (t6 + t7)) and added to the running sum, then
// the remaining terms one by one (below d = 8: all terms one by one). At d = 9 this is splatcore's
// ((t0 + t1) + (t2 + t3)) + ((t4 + t5) + (t6 + t7)) + t8.

#if defined(PALETTEBENCH_ND_AVX2)

// AVX2 kernel: eight centroids per vector, four points per pass over a tile of centroids (each
// centroid row loaded once for four points), tiles of 512 centroids (92 KB at d = 45: the tile
// stays in L2 while a chunk of 64 points runs over it). Per point, eight lanes keep their best
// score and index (strictly smaller wins), merged at the end by (score, index). The label is
// therefore the lowest index among the minimal scores, as in splatcore, whatever the blocking.
constexpr std::size_t kTile = 512;
constexpr std::size_t kChunk = 64;

struct alignas(32) LaneState {
    __m256 best;
    __m256i idx;
};

inline __m256 bmul(const float* x, __m256 c) {
    return _mm256_mul_ps(_mm256_broadcast_ss(x), c);
}

void scan_tile4(const float* const xs[4], LaneState* const st[4], const Soa& soa, std::size_t j0,
                std::size_t j1) {
    const std::size_t s = soa.stride;
    const float* c = soa.c.data();
    const float* hn = soa.half_norm.data();
    const std::uint32_t dims = soa.dims;
    const std::uint32_t blocks = dims >= 8 ? dims / 8 : 0;
    const std::uint32_t tail = dims >= 8 ? blocks * 8 : 1;
    const __m256i iota = _mm256_set_epi32(7, 6, 5, 4, 3, 2, 1, 0);
    for (std::size_t j = j0; j < j1; j += 8) {
        __m256 acc[4];
        if (blocks == 0) {
            const __m256 c0 = _mm256_loadu_ps(c + j);
            for (int p = 0; p < 4; ++p) acc[p] = bmul(xs[p], c0);
        }
        for (std::uint32_t b = 0; b < blocks; ++b) {
            const float* cb = c + static_cast<std::size_t>(8 * b) * s + j;
            const __m256 c0 = _mm256_loadu_ps(cb), c1 = _mm256_loadu_ps(cb + s);
            const __m256 c2 = _mm256_loadu_ps(cb + 2 * s), c3 = _mm256_loadu_ps(cb + 3 * s);
            const __m256 c4 = _mm256_loadu_ps(cb + 4 * s), c5 = _mm256_loadu_ps(cb + 5 * s);
            const __m256 c6 = _mm256_loadu_ps(cb + 6 * s), c7 = _mm256_loadu_ps(cb + 7 * s);
            for (int p = 0; p < 4; ++p) {
                const float* x = xs[p] + 8 * b;
                const __m256 a = _mm256_add_ps(bmul(x, c0), bmul(x + 1, c1));
                const __m256 bb = _mm256_add_ps(bmul(x + 2, c2), bmul(x + 3, c3));
                const __m256 e = _mm256_add_ps(bmul(x + 4, c4), bmul(x + 5, c5));
                const __m256 f = _mm256_add_ps(bmul(x + 6, c6), bmul(x + 7, c7));
                const __m256 tree = _mm256_add_ps(_mm256_add_ps(a, bb), _mm256_add_ps(e, f));
                acc[p] = b == 0 ? tree : _mm256_add_ps(acc[p], tree);
            }
        }
        for (std::uint32_t d = tail; d < dims; ++d) {
            const __m256 cd = _mm256_loadu_ps(c + static_cast<std::size_t>(d) * s + j);
            for (int p = 0; p < 4; ++p) acc[p] = _mm256_add_ps(acc[p], bmul(xs[p] + d, cd));
        }
        const __m256 h = _mm256_loadu_ps(hn + j);
        const __m256 idx =
            _mm256_castsi256_ps(_mm256_add_epi32(_mm256_set1_epi32(static_cast<int>(j)), iota));
        for (int p = 0; p < 4; ++p) {
            const __m256 score = _mm256_sub_ps(h, acc[p]);
            const __m256 better = _mm256_cmp_ps(score, st[p]->best, _CMP_LT_OQ);
            st[p]->best = _mm256_blendv_ps(st[p]->best, score, better);
            st[p]->idx = _mm256_castps_si256(_mm256_blendv_ps(_mm256_castsi256_ps(st[p]->idx), idx, better));
        }
    }
}

void assign_range(const float* points, std::size_t begin, std::size_t end, const Soa& soa, const float* aos,
                  std::uint16_t* labels, float* sq_dist) {
    const std::uint32_t dims = soa.dims;
    LaneState state[kChunk + 1];  // the last one takes the padding points of a partial group
    for (std::size_t i0 = begin; i0 < end; i0 += kChunk) {
        const std::size_t n = std::min(kChunk, end - i0);
        for (std::size_t p = 0; p <= kChunk; ++p) {
            state[p].best = _mm256_set1_ps(kInf);
            state[p].idx = _mm256_setzero_si256();
        }
        for (std::size_t t0 = 0; t0 < soa.stride; t0 += kTile) {
            const std::size_t t1 = std::min<std::size_t>(soa.stride, t0 + kTile);
            for (std::size_t p0 = 0; p0 < n; p0 += 4) {
                const float* xs[4];
                LaneState* st[4];
                for (std::size_t q = 0; q < 4; ++q) {
                    const bool real = p0 + q < n;
                    xs[q] = points + static_cast<std::size_t>(dims) * (i0 + (real ? p0 + q : p0));
                    st[q] = &state[real ? p0 + q : kChunk];
                }
                scan_tile4(xs, st, soa, t0, t1);
            }
        }
        for (std::size_t p = 0; p < n; ++p) {
            alignas(32) float lane_best[8];
            alignas(32) std::int32_t lane_idx[8];
            _mm256_store_ps(lane_best, state[p].best);
            _mm256_store_si256(reinterpret_cast<__m256i*>(lane_idx), state[p].idx);
            int pick = 0;
            for (int l = 1; l < 8; ++l) {
                if (lane_best[l] < lane_best[pick] ||
                    (lane_best[l] == lane_best[pick] && lane_idx[l] < lane_idx[pick])) {
                    pick = l;
                }
            }
            const auto label = static_cast<std::uint32_t>(lane_idx[pick]);
            const std::size_t i = i0 + p;
            labels[i - begin] = static_cast<std::uint16_t>(label);
            if (sq_dist != nullptr)
                sq_dist[i - begin] =
                    exact_sq_dist(points + static_cast<std::size_t>(dims) * i, aos, label, dims);
        }
    }
}

#else

// Portable kernel: the same scores in the same order, lowest index on ties.
void assign_range(const float* points, std::size_t begin, std::size_t end, const Soa& soa, const float* aos,
                  std::uint16_t* labels, float* sq_dist) {
    const std::size_t s = soa.stride;
    const float* c = soa.c.data();
    const std::uint32_t dims = soa.dims;
    const std::uint32_t blocks = dims >= 8 ? dims / 8 : 0;
    const std::uint32_t tail = dims >= 8 ? blocks * 8 : 1;
    for (std::size_t i = begin; i < end; ++i) {
        const float* x = points + static_cast<std::size_t>(dims) * i;
        float best = kInf;
        std::uint32_t best_j = 0;
        for (std::uint32_t j = 0; j < soa.k; ++j) {
            const auto t = [&](std::uint32_t d) { return x[d] * c[static_cast<std::size_t>(d) * s + j]; };
            float acc = blocks == 0 ? t(0) : 0.0f;
            for (std::uint32_t b = 0; b < blocks; ++b) {
                const std::uint32_t o = 8 * b;
                const float tree = ((t(o) + t(o + 1)) + (t(o + 2) + t(o + 3))) +
                                   ((t(o + 4) + t(o + 5)) + (t(o + 6) + t(o + 7)));
                acc = b == 0 ? tree : acc + tree;
            }
            for (std::uint32_t d = tail; d < dims; ++d) acc = acc + t(d);
            const float score = soa.half_norm[j] - acc;
            if (score < best) best = score, best_j = j;
        }
        labels[i - begin] = static_cast<std::uint16_t>(best_j);
        if (sq_dist != nullptr) sq_dist[i - begin] = exact_sq_dist(x, aos, best_j, dims);
    }
}

#endif

std::uint32_t resolve_threads(std::uint32_t requested, std::size_t n) {
    std::size_t t = requested != 0 ? requested : std::max(1u, std::thread::hardware_concurrency());
    t = std::min<std::size_t>(t, std::max<std::size_t>(1, n));
    return static_cast<std::uint32_t>(t);
}

// splatcore's WorkerPool (core/src/palette.cpp), unchanged: ranges() splits [0, n) into `threads`
// equal contiguous ranges (thread-order reductions), dynamic() hands out small ranges.
class WorkerPool {
public:
    explicit WorkerPool(std::uint32_t threads) : m_threads(std::max(1u, threads)) {
        for (std::uint32_t t = 1; t < m_threads; ++t) m_workers.emplace_back([this, t] { loop(t); });
    }
    ~WorkerPool() {
        {
            std::lock_guard<std::mutex> lock(m_mutex);
            m_stop = true;
            ++m_generation;
        }
        m_start.notify_all();
        for (std::thread& w : m_workers) w.join();
    }
    WorkerPool(const WorkerPool&) = delete;
    WorkerPool& operator=(const WorkerPool&) = delete;

    std::uint32_t threads() const { return m_threads; }

    template <typename Fn>
    void ranges(std::size_t n, Fn&& fn) {
        const std::size_t per = (n + m_threads - 1) / m_threads;
        const std::function<void(std::uint32_t)> job = [&fn, n, per](std::uint32_t t) {
            const std::size_t begin = std::min(n, per * t);
            const std::size_t end = std::min(n, begin + per);
            fn(t, begin, end);
        };
        run(job);
    }

    template <typename Fn>
    void dynamic(std::size_t n, Fn&& fn) {
        const std::size_t grain = std::max<std::size_t>(32, n / (16 * static_cast<std::size_t>(m_threads)));
        std::atomic<std::size_t> next{0};
        const std::function<void(std::uint32_t)> job = [&fn, &next, n, grain](std::uint32_t) {
            for (;;) {
                const std::size_t begin = next.fetch_add(grain, std::memory_order_relaxed);
                if (begin >= n) return;
                fn(begin, std::min(n, begin + grain));
            }
        };
        run(job);
    }

private:
    void run(const std::function<void(std::uint32_t)>& job) {
        if (m_threads == 1) {
            job(0);
            return;
        }
        {
            std::lock_guard<std::mutex> lock(m_mutex);
            m_job = &job;
            m_pending = m_threads - 1;
            ++m_generation;
        }
        m_start.notify_all();
        job(0);
        std::unique_lock<std::mutex> lock(m_mutex);
        m_done.wait(lock, [this] { return m_pending == 0; });
        m_job = nullptr;
    }

    void loop(std::uint32_t t) {
        std::uint64_t seen = 0;
        for (;;) {
            const std::function<void(std::uint32_t)>* job = nullptr;
            {
                std::unique_lock<std::mutex> lock(m_mutex);
                m_start.wait(lock, [&] { return m_generation != seen; });
                seen = m_generation;
                if (m_stop) return;
                job = m_job;
            }
            (*job)(t);
            {
                std::lock_guard<std::mutex> lock(m_mutex);
                if (--m_pending == 0) m_done.notify_one();
            }
        }
    }

    std::uint32_t m_threads;
    std::vector<std::thread> m_workers;
    std::mutex m_mutex;
    std::condition_variable m_start;
    std::condition_variable m_done;
    const std::function<void(std::uint32_t)>* m_job = nullptr;
    std::uint32_t m_pending = 0;
    std::uint64_t m_generation = 0;
    bool m_stop = false;
};

std::uint64_t bounded(std::mt19937_64& rng, std::uint64_t range) {
    const std::uint64_t limit =
        std::numeric_limits<std::uint64_t>::max() - std::numeric_limits<std::uint64_t>::max() % range;
    std::uint64_t r;
    do {
        r = rng();
    } while (r >= limit);
    return r % range;
}

double open_unit(std::mt19937_64& rng) {
    return (static_cast<double>(rng() >> 11) + 0.5) * 0x1.0p-53;
}

std::vector<std::uint32_t> sample_distinct(std::mt19937_64& rng, std::size_t n, std::size_t count) {
    std::vector<std::uint32_t> picked;
    picked.reserve(count);
    std::unordered_set<std::uint32_t> seen;
    seen.reserve(count * 2);
    for (std::size_t j = n - count; j < n; ++j) {
        auto t = static_cast<std::uint32_t>(bounded(rng, j + 1));
        if (!seen.insert(t).second) {
            t = static_cast<std::uint32_t>(j);
            seen.insert(t);
        }
        picked.push_back(t);
    }
    return picked;
}

struct Training {
    const float* train = nullptr;
    std::size_t m = 0;
    std::uint32_t k = 0;
    std::uint32_t dims = 0;
    std::uint32_t epochs = 0;
    float split_eps = 0.0f;
    WorkerPool* pool = nullptr;
    std::mt19937_64* rng = nullptr;
    std::vector<float>* centroids = nullptr;  // dims * k
    NdStats* stats = nullptr;
    const std::function<void(const NdTracePoint&)>* trace = nullptr;
    std::chrono::steady_clock::time_point start;

    const float* point(std::size_t i) const { return train + static_cast<std::size_t>(dims) * i; }
    float* centroid(std::uint32_t j) const { return centroids->data() + static_cast<std::size_t>(dims) * j; }
    std::size_t at(std::uint32_t j, std::uint32_t d) const { return static_cast<std::size_t>(dims) * j + d; }
};

double used_entropy(const std::vector<std::uint64_t>& used, std::size_t n, std::uint32_t& dead) {
    double h = 0.0;
    dead = 0;
    for (std::uint64_t u : used) {
        if (u == 0) {
            ++dead;
            continue;
        }
        const double p = static_cast<double>(u) / static_cast<double>(n);
        h -= p * std::log2(p);
    }
    return h;
}

class LloydUpdate {
public:
    LloydUpdate(std::uint32_t threads, std::uint32_t k, std::uint32_t dims)
        : m_sums(threads, std::vector<double>(static_cast<std::size_t>(dims) * k)),
          m_counts(threads, std::vector<std::uint32_t>(k)),
          m_total(static_cast<std::size_t>(dims) * k),
          m_total_count(k) {}

    void clear(std::uint32_t t) {
        std::fill(m_sums[t].begin(), m_sums[t].end(), 0.0);
        std::fill(m_counts[t].begin(), m_counts[t].end(), 0u);
    }
    void add(std::uint32_t t, std::uint16_t label, const float* x, std::uint32_t dims) {
        ++m_counts[t][label];
        double* s = m_sums[t].data() + static_cast<std::size_t>(dims) * label;
        for (std::uint32_t d = 0; d < dims; ++d) s[d] += x[d];
    }
    void histogram(std::vector<std::uint64_t>& used) const {
        std::fill(used.begin(), used.end(), 0u);
        for (const auto& counts : m_counts) {
            for (std::size_t j = 0; j < used.size(); ++j) used[j] += counts[j];
        }
    }

    bool apply(const Training& tr, bool allow_split) {
        const std::uint32_t k = tr.k;
        const std::uint32_t dims = tr.dims;
        std::fill(m_total.begin(), m_total.end(), 0.0);
        std::fill(m_total_count.begin(), m_total_count.end(), 0u);
        for (std::size_t t = 0; t < m_sums.size(); ++t) {
            for (std::size_t i = 0; i < m_total.size(); ++i) m_total[i] += m_sums[t][i];
            for (std::uint32_t j = 0; j < k; ++j) m_total_count[j] += m_counts[t][j];
        }
        for (std::uint32_t j = 0; j < k; ++j) {
            if (m_total_count[j] == 0) continue;
            float* c = tr.centroid(j);
            for (std::uint32_t d = 0; d < dims; ++d)
                c[d] = static_cast<float>(m_total[tr.at(j, d)] / static_cast<double>(m_total_count[j]));
        }
        using Donor = std::pair<std::uint64_t, std::uint32_t>;
        const auto later = [](const Donor& a, const Donor& b) {
            return a.first != b.first ? a.first < b.first : a.second > b.second;
        };
        std::priority_queue<Donor, std::vector<Donor>, decltype(later)> donors(later);
        if (allow_split && std::find(m_total_count.begin(), m_total_count.end(), 0u) != m_total_count.end()) {
            for (std::uint32_t j = 0; j < k; ++j) {
                if (m_total_count[j] >= 2) donors.emplace(m_total_count[j], j);
            }
        }
        bool split = false;
        for (std::uint32_t j = 0; j < k && !donors.empty(); ++j) {
            if (m_total_count[j] != 0) continue;
            const std::uint32_t donor = donors.top().second;
            donors.pop();
            float* cd = tr.centroid(donor);
            float* cj = tr.centroid(j);
            for (std::uint32_t d = 0; d < dims; ++d) {
                const float offset = (d % 2 == 0) ? tr.split_eps : -tr.split_eps;
                cj[d] = cd[d] + offset;
                cd[d] -= offset;
            }
            m_total_count[j] = m_total_count[donor] / 2;
            m_total_count[donor] -= m_total_count[j];
            if (m_total_count[donor] >= 2) donors.emplace(m_total_count[donor], donor);
            if (m_total_count[j] >= 2) donors.emplace(m_total_count[j], j);
            split = true;
        }
        return split;
    }

private:
    std::vector<std::vector<double>> m_sums;
    std::vector<std::vector<std::uint32_t>> m_counts;
    std::vector<double> m_total;
    std::vector<std::uint64_t> m_total_count;
};

double elapsed_ms(std::chrono::steady_clock::time_point start) {
    return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
}

// splatcore's train_lloyd with a loss trace: every assignment pass also sums the exact squared
// distances per thread range, reduced in thread order.
void train_lloyd(const Training& tr) {
    WorkerPool& pool = *tr.pool;
    LloydUpdate update(pool.threads(), tr.k, tr.dims);
    std::vector<std::uint16_t> labels(tr.m, 0);
    std::vector<std::size_t> changed(pool.threads());
    std::vector<double> err(pool.threads());
    std::vector<std::uint64_t> used(tr.k);
    const bool tracing = tr.trace != nullptr && *tr.trace;
    Soa soa;
    bool split_last = false;
    for (std::uint32_t epoch = 0; epoch < tr.epochs; ++epoch) {
        fill_soa(soa, tr.centroids->data(), tr.k, tr.dims);
        pool.ranges(tr.m, [&](std::uint32_t t, std::size_t begin, std::size_t end) {
            update.clear(t);
            std::size_t moved = 0;
            double e2 = 0.0;
            constexpr std::size_t kBatch = 1024;
            std::uint16_t fresh[kBatch];
            float dist[kBatch];
            for (std::size_t b = begin; b < end; b += kBatch) {
                const std::size_t e = std::min(end, b + kBatch);
                assign_range(tr.train, b, e, soa, tr.centroids->data(), fresh, tracing ? dist : nullptr);
                for (std::size_t i = b; i < e; ++i) {
                    const std::uint16_t label = fresh[i - b];
                    moved += label != labels[i] ? 1 : 0;
                    labels[i] = label;
                    update.add(t, label, tr.point(i), tr.dims);
                    if (tracing) e2 += dist[i - b];
                }
            }
            changed[t] = moved;
            err[t] = e2;
        });
        tr.stats->pairs += static_cast<std::uint64_t>(tr.m) * tr.k;
        if (tracing) {
            NdTracePoint p;
            p.epoch = epoch;
            double total = 0.0;
            for (double e : err) total += e;
            p.mse = total / static_cast<double>(tr.m);
            update.histogram(used);
            p.used_entropy = used_entropy(used, tr.m, p.dead);
            p.pairs = tr.stats->pairs;
            p.ms = elapsed_ms(tr.start);
            (*tr.trace)(p);
        }
        std::size_t moved = 0;
        for (std::size_t c : changed) moved += c;
        if (epoch > 0 && moved == 0 && !split_last) break;
        split_last = update.apply(tr, epoch + 1 < tr.epochs);
        tr.stats->epochs_run = epoch + 1;
    }
}

// splatcore's train_emeans (arXiv 2611.09501 v1, Algorithm 1), unchanged but for the length.
void train_emeans(const Training& tr, std::uint32_t batch, double alpha0) {
    constexpr double kFloor = 0.1;
    constexpr double kInitCount = 1e-10;
    constexpr double kDeadFraction = 0.1;
    constexpr std::uint32_t kRevivalPeriod = 5;
    constexpr float kDelta = 0x1.0p-7f;
    WorkerPool& pool = *tr.pool;
    std::mt19937_64& rng = *tr.rng;
    const std::uint32_t k = tr.k;
    const std::uint32_t dims = tr.dims;
    const std::size_t m = tr.m;
    const std::size_t per_epoch = (m + batch - 1) / batch;
    const double total_updates = static_cast<double>(per_epoch) * tr.epochs;

    std::vector<double> count(k, kInitCount), sum(static_cast<std::size_t>(dims) * k);
    for (std::uint32_t j = 0; j < k; ++j) {
        for (std::uint32_t d = 0; d < dims; ++d) sum[tr.at(j, d)] = kInitCount * tr.centroid(j)[d];
    }
    std::vector<double> last_sum(static_cast<std::size_t>(dims) * k, 0.0);
    std::vector<std::uint64_t> last_count(k, 0);
    std::vector<std::uint32_t> order(m);
    std::iota(order.begin(), order.end(), 0u);
    std::vector<float> points(static_cast<std::size_t>(dims) * batch);
    std::vector<std::uint16_t> labels(batch);
    std::vector<std::uint32_t> touched_at(k, 0);
    std::vector<std::uint32_t> touched;
    std::vector<std::uint32_t> dead;
    std::vector<std::pair<double, std::uint32_t>> keys;
    Soa soa;
    std::uint32_t t = 0;

    const auto set_centroid = [&](std::uint32_t j) {
        float* c = tr.centroid(j);
        for (std::uint32_t d = 0; d < dims; ++d) c[d] = static_cast<float>(sum[tr.at(j, d)] / count[j]);
    };
    const auto revive = [&]() {
        double total = 0.0;
        for (double n : count) total += n;
        const double tau = kDeadFraction * total / k;
        dead.clear();
        keys.clear();
        for (std::uint32_t j = 0; j < k; ++j) {
            if (count[j] < tau) {
                dead.push_back(j);
            } else if (count[j] > 0.0) {
                keys.emplace_back(std::log(open_unit(rng)) / count[j], j);
            }
        }
        if (dead.empty() || keys.empty()) return;
        const std::size_t splits = std::min(dead.size(), keys.size());
        std::partial_sort(keys.begin(), keys.begin() + static_cast<std::ptrdiff_t>(splits), keys.end(),
                          [](const auto& a, const auto& b) {
                              return a.first != b.first ? a.first > b.first : a.second < b.second;
                          });
        for (std::size_t s = 0; s < splits; ++s) {
            const std::uint32_t j = dead[s];
            const std::uint32_t donor = keys[s].second;
            float* cd = tr.centroid(donor);
            float* cj = tr.centroid(j);
            bool distinct = false;
            for (std::uint32_t d = 0; d < dims; ++d) {
                const float sign = (d % 2 == 0) ? 1.0f : -1.0f;
                cj[d] = cd[d] * (1.0f + sign * kDelta);
                cd[d] = cd[d] * (1.0f - sign * kDelta);
                distinct = distinct || cj[d] != cd[d];
            }
            if (!distinct) cj[0] += tr.split_eps, cd[0] -= tr.split_eps;
            const double half = 0.5 * count[donor];
            for (const std::uint32_t c : {j, donor}) {
                count[c] = half;
                for (std::uint32_t d = 0; d < dims; ++d) sum[tr.at(c, d)] = half * tr.centroid(c)[d];
            }
        }
        tr.stats->revived += static_cast<std::uint32_t>(splits);
    };

    for (std::uint32_t epoch = 0; epoch < tr.epochs; ++epoch) {
        for (std::size_t i = m; i > 1; --i) std::swap(order[i - 1], order[bounded(rng, i)]);
        const bool last_epoch = epoch + 1 == tr.epochs;
        for (std::size_t b0 = 0; b0 < m; b0 += batch) {
            const std::size_t bn = std::min<std::size_t>(batch, m - b0);
            for (std::size_t p = 0; p < bn; ++p)
                std::copy_n(tr.point(order[b0 + p]), dims,
                            points.data() + static_cast<std::size_t>(dims) * p);
            fill_soa(soa, tr.centroids->data(), k, dims);
            pool.dynamic(bn, [&](std::size_t begin, std::size_t end) {
                assign_range(points.data(), begin, end, soa, tr.centroids->data(), labels.data() + begin,
                             nullptr);
            });
            tr.stats->pairs += static_cast<std::uint64_t>(bn) * k;

            const double alpha =
                alpha0 *
                (kFloor + (1.0 - kFloor) * 0.5 * (1.0 + std::cos(std::numbers::pi * t / total_updates)));
            const double gamma = 1.0 - alpha;
            for (double& n : count) n *= gamma;
            for (double& s : sum) s *= gamma;
            touched.clear();
            for (std::size_t p = 0; p < bn; ++p) {
                const std::uint16_t a = labels[p];
                const float* x = points.data() + static_cast<std::size_t>(dims) * p;
                count[a] += alpha;
                double* s = sum.data() + static_cast<std::size_t>(dims) * a;
                for (std::uint32_t d = 0; d < dims; ++d) s[d] += alpha * x[d];
                if (last_epoch) {
                    ++last_count[a];
                    double* ls = last_sum.data() + static_cast<std::size_t>(dims) * a;
                    for (std::uint32_t d = 0; d < dims; ++d) ls[d] += x[d];
                }
                if (touched_at[a] != t + 1) touched_at[a] = t + 1, touched.push_back(a);
            }
            for (const std::uint32_t j : touched) set_centroid(j);
            ++t;
            if (t % kRevivalPeriod == 0) revive();
        }
    }
    for (std::uint32_t j = 0; j < k; ++j) {
        if (last_count[j] == 0) continue;
        float* c = tr.centroid(j);
        for (std::uint32_t d = 0; d < dims; ++d)
            c[d] = static_cast<float>(last_sum[tr.at(j, d)] / static_cast<double>(last_count[j]));
    }
    tr.stats->updates = t;
    tr.stats->epochs_run = tr.epochs;
}

double emeans_step(double n, double k, double batch, double epochs) {
    return std::min(1.0, 0.824 * std::pow(k, -0.46) * std::pow(batch, 0.90) * std::pow(n, -0.45) *
                             std::pow(epochs, -0.11));
}

}  // namespace

const char* nd_trainer_name(NdTrainer trainer) {
    return trainer == NdTrainer::kLloyd ? "lloyd" : "emeans";
}

const char* batch_law_name(BatchLaw law) {
    switch (law) {
        case BatchLaw::kAuto:
            return "auto";
        case BatchLaw::kKnee:
            return "knee";
        case BatchLaw::kKnee8:
            return "knee8";
    }
    return "?";
}

BatchLaw resolve_batch_law(BatchLaw law, std::uint32_t dims) {
    if (law != BatchLaw::kAuto) return law;
    return dims <= 16 ? BatchLaw::kKnee8 : BatchLaw::kKnee;
}

NdSchedule nd_schedule(std::size_t n, std::uint32_t k, std::uint32_t epochs, BatchLaw law) {
    NdSchedule schedule;
    if (n == 0 || k == 0) return schedule;
    const double nd = static_cast<double>(n), kd = k, td = std::max(1u, epochs);
    const double constant = law == BatchLaw::kKnee ? 0.035 : 0.0044;
    const double raw = constant * std::pow(kd, 0.13) * std::pow(nd, 0.88) * std::pow(td, 0.81);
    std::uint64_t batch = 1;
    if (raw > 1.0) {
        const auto lo = static_cast<std::uint64_t>(1) << static_cast<int>(std::floor(std::log2(raw)));
        batch = raw / static_cast<double>(lo) < static_cast<double>(2 * lo) / raw ? lo : 2 * lo;
    }
    batch = std::clamp<std::uint64_t>(batch, 1, n);
    schedule.batch =
        static_cast<std::uint32_t>(std::min<std::uint64_t>(batch, std::numeric_limits<std::uint32_t>::max()));
    schedule.alpha0 = emeans_step(nd, kd, schedule.batch, td);
    return schedule;
}

bool train_nd_palette(const float* x, std::size_t count, const NdParams& params, NdPalette& out,
                      std::string& error) {
    if (count == 0 || x == nullptr) {
        error = "no vectors";
        return false;
    }
    if (params.dims == 0) {
        error = "dims must be at least 1";
        return false;
    }
    if (params.k == 0 || params.k > 65536) {
        error = "palette size must be 1..65536";
        return false;
    }
    if (count > std::numeric_limits<std::uint32_t>::max()) {
        error = "too many vectors";
        return false;
    }
    const std::uint32_t dims = params.dims;
    const auto start = std::chrono::steady_clock::now();
    std::mt19937_64 rng(params.seed);
    const std::size_t m = count;
    const auto k = static_cast<std::uint32_t>(std::min<std::size_t>(params.k, m));

    out = NdPalette{};
    out.dims = dims;
    out.centroids.resize(static_cast<std::size_t>(dims) * k);
    {
        const std::vector<std::uint32_t> init = sample_distinct(rng, m, k);
        for (std::uint32_t j = 0; j < k; ++j) {
            std::copy_n(x + static_cast<std::size_t>(dims) * init[j], dims,
                        out.centroids.data() + static_cast<std::size_t>(dims) * j);
        }
    }
    double sum_sq = 0.0;
    for (std::size_t i = 0; i < static_cast<std::size_t>(dims) * m; ++i) sum_sq += double(x[i]) * x[i];

    WorkerPool pool(resolve_threads(params.threads, m));
    Training tr;
    tr.train = x;
    tr.m = m;
    tr.k = k;
    tr.dims = dims;
    tr.epochs = params.epochs;
    tr.split_eps = std::max(1e-7f, 1e-4f * static_cast<float>(std::sqrt(sum_sq / static_cast<double>(m))));
    tr.pool = &pool;
    tr.rng = &rng;
    tr.centroids = &out.centroids;
    tr.stats = &out.stats;
    tr.trace = &params.trace;
    tr.start = start;
    out.stats.law = resolve_batch_law(params.law, dims);
    if (params.trainer == NdTrainer::kLloyd) {
        train_lloyd(tr);
    } else if (params.epochs > 0) {
        const NdSchedule law = nd_schedule(m, k, params.epochs, out.stats.law);
        const std::uint32_t batch = params.batch != 0
                                        ? static_cast<std::uint32_t>(std::min<std::size_t>(params.batch, m))
                                        : law.batch;
        const double alpha0 =
            params.alpha0 > 0.0
                ? std::min(1.0, params.alpha0)
                : (params.batch != 0 ? emeans_step(double(m), k, batch, params.epochs) : law.alpha0);
        out.stats.batch = batch;
        out.stats.alpha0 = alpha0;
        train_emeans(tr, batch, alpha0);
    }
    out.stats.train_ms = elapsed_ms(start);

    out.labels.resize(count);
    std::vector<float> sq_dist(count);
    {
        Soa soa;
        fill_soa(soa, out.centroids.data(), k, dims);
        pool.dynamic(count, [&](std::size_t begin, std::size_t end) {
            assign_range(x, begin, end, soa, out.centroids.data(), out.labels.data() + begin,
                         sq_dist.data() + begin);
        });
    }
    double err = 0.0;
    std::vector<std::uint64_t> used(k, 0);
    for (std::size_t i = 0; i < count; ++i) {
        err += sq_dist[i];
        ++used[out.labels[i]];
    }
    out.stats.mse = err / static_cast<double>(count);
    out.stats.used_entropy = used_entropy(used, count, out.stats.dead);
    out.stats.wall_ms = elapsed_ms(start);
    return true;
}

void assign_nd(const float* points, std::size_t n, const float* centroids, std::uint32_t k,
               std::uint32_t dims, std::uint16_t* labels, std::uint32_t threads) {
    if (n == 0 || k == 0 || dims == 0) return;
    Soa soa;
    fill_soa(soa, centroids, k, dims);
    WorkerPool pool(resolve_threads(threads, n));
    pool.dynamic(n, [&](std::size_t begin, std::size_t end) {
        assign_range(points, begin, end, soa, centroids, labels + begin, nullptr);
    });
}

void vector_moments(const float* x, std::size_t count, std::uint32_t dims, double& energy, double& variance) {
    energy = variance = 0.0;
    if (count == 0 || dims == 0) return;
    std::vector<double> mean(dims, 0.0);
    double sq = 0.0;
    for (std::size_t i = 0; i < count; ++i) {
        for (std::uint32_t d = 0; d < dims; ++d) {
            const double v = x[static_cast<std::size_t>(dims) * i + d];
            mean[d] += v;
            sq += v * v;
        }
    }
    const double n = static_cast<double>(count);
    energy = sq / n;
    double mean_sq = 0.0;
    for (double& v : mean) {
        v /= n;
        mean_sq += v * v;
    }
    variance = energy - mean_sq;
}

}  // namespace palettebench
