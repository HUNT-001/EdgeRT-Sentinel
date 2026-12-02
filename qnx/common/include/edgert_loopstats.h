// Per-process loop timing statistics (item 10). Observability only: nothing here feeds a decision.
// period = time between two consecutive activations (cycle start, request received, pulse sent); jitter = max |period - mean| and the
// standard deviation; exec = time from the start of an activation to its end (max and mean). All in nanoseconds on CLOCK_MONOTONIC.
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
    }
    uint64_t activations() const { return np_ + (last_ ? 1 : 0); }
    double period_mean_ns() const { return mean_; }
    double period_min_ns() const { return np_ ? pmin_ : 0; }
    double period_max_ns() const { return pmax_; }
    double period_sd_ns() const { return np_ > 1 ? sqrt(m2_ / static_cast<double>(np_ - 1)) : 0; }
    double jitter_max_ns() const { return np_ ? ((pmax_ - mean_) > (mean_ - pmin_) ? (pmax_ - mean_) : (mean_ - pmin_)) : 0; }
    double exec_mean_ns() const { return ne_ ? esum_ / static_cast<double>(ne_) : 0; }
    double exec_max_ns() const { return emax_; }
    void print(const char* proc, const char* what) const {
        printf("STATS proc=%s what=%s n=%llu period_us min=%.0f mean=%.0f max=%.0f sd=%.0f jitter_max=%.0f exec_us mean=%.0f max=%.0f\n", proc, what,
               static_cast<unsigned long long>(activations()), period_min_ns() / 1e3, period_mean_ns() / 1e3, period_max_ns() / 1e3,
               period_sd_ns() / 1e3, jitter_max_ns() / 1e3, exec_mean_ns() / 1e3, exec_max_ns() / 1e3);
        fflush(stdout);
    }

private:
    uint64_t t0_ = 0, last_ = 0, np_ = 0, ne_ = 0;
    double mean_ = 0, m2_ = 0, pmin_ = 0, pmax_ = 0, esum_ = 0, emax_ = 0;
};

}  // namespace edgert
