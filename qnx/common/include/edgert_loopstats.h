// Per-process loop timing statistics (item 10). Observability only: nothing here feeds a decision.
// period = time between two consecutive activations (cycle start, request received, pulse sent); jitter = max |period - mean| and the
// standard deviation; exec = time from the start of an activation to its end (mean, max, median, p99; the percentiles come from a histogram with 1 us
// bins up to 10 ms and one overflow bin, no allocation). All in nanoseconds on CLOCK_MONOTONIC.
// Printed once per process at a graceful exit as a single line:
//   STATS proc=<name> what=<label> n=<activations> period_us min=<..> mean=<..> max=<..> sd=<..> jitter_max=<..> exec_us mean=<..> max=<..>
#pragma once

#include <math.h>
#include <stdint.h>
#include <stdio.h>

namespace edgert {

class LoopStats {
public:
    // Call at the start of every activation with the current time.
    void begin(uint64_t now_ns) {
        t0_ = now_ns;
        if (last_ != 0 && now_ns > last_) {
            const double p = static_cast<double>(now_ns - last_);
            ++np_;
            const double d = p - mean_;
            mean_ += d / static_cast<double>(np_);
            m2_ += d * (p - mean_);
            if (np_ == 1 || p < pmin_) pmin_ = p;
            if (p > pmax_) pmax_ = p;
        }
        last_ = now_ns;
    }
    // Call at the end of the activation that began with begin().
    void end(uint64_t now_ns) {
        if (t0_ == 0 || now_ns < t0_) return;
        const double e = static_cast<double>(now_ns - t0_);
        ++ne_;
        esum_ += e;
        if (e > emax_) emax_ = e;
        const uint64_t us = (now_ns - t0_) / 1000;
        ++hist_[us < BINS ? us : BINS];
    }
    uint64_t activations() const { return np_ + (last_ ? 1 : 0); }
    double period_mean_ns() const { return mean_; }
    double period_min_ns() const { return np_ ? pmin_ : 0; }
    double period_max_ns() const { return pmax_; }
    double period_sd_ns() const { return np_ > 1 ? sqrt(m2_ / static_cast<double>(np_ - 1)) : 0; }
    double jitter_max_ns() const { return np_ ? ((pmax_ - mean_) > (mean_ - pmin_) ? (pmax_ - mean_) : (mean_ - pmin_)) : 0; }
    double exec_mean_ns() const { return ne_ ? esum_ / static_cast<double>(ne_) : 0; }
    double exec_max_ns() const { return emax_; }
    // q in (0,1]: the smallest 1 us bin holding at least q of the activations (reported as the bin's lower edge, in us). An answer in
    // the overflow bin (>= 10 ms) is reported as BINS.
    uint32_t exec_quantile_us(double q) const {
        if (!ne_) return 0;
        const double need = q * static_cast<double>(ne_);
        uint64_t seen = 0;
        for (uint32_t i = 0; i <= BINS; ++i) { seen += hist_[i]; if (static_cast<double>(seen) >= need) return i; }
        return BINS;
    }
    static constexpr uint32_t BINS = 10000;
    void print(const char* proc, const char* what) const {
        printf("STATS proc=%s what=%s n=%llu period_us min=%.0f mean=%.0f max=%.0f sd=%.0f jitter_max=%.0f exec_us mean=%.0f max=%.0f median=%u p99=%u\n", proc, what,
               static_cast<unsigned long long>(activations()), period_min_ns() / 1e3, period_mean_ns() / 1e3, period_max_ns() / 1e3,
               period_sd_ns() / 1e3, jitter_max_ns() / 1e3, exec_mean_ns() / 1e3, exec_max_ns() / 1e3,
               static_cast<unsigned>(exec_quantile_us(0.5)), static_cast<unsigned>(exec_quantile_us(0.99)));
        fflush(stdout);
    }

private:
    uint32_t hist_[BINS + 1] = {};
    uint64_t t0_ = 0, last_ = 0, np_ = 0, ne_ = 0;
    double mean_ = 0, m2_ = 0, pmin_ = 0, pmax_ = 0, esum_ = 0, emax_ = 0;
};

}  // namespace edgert
