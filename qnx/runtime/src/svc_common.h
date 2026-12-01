// Small helpers shared by the services. Header-only on purpose.
#pragma once

#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#include "edgert_ipc.h"
#include "edgert_protocol.h"

namespace edgert {

static volatile sig_atomic_t g_stop = 0;

inline void install_stop_handlers() {
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = [](int) { g_stop = 1; };  // no SA_RESTART: blocking calls return EINTR so loops see g_stop
    sigaction(SIGTERM, &sa, nullptr);
    sigaction(SIGINT, &sa, nullptr);
}

inline uint64_t ms_of(uint64_t ns) { return ns / 1000000ULL; }

inline void sleep_ms(unsigned ms) {
    timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = static_cast<long>(ms % 1000) * 1000000L;
    nanosleep(&ts, nullptr);
}

// Services start in any order; clients wait for their peers.
inline Client* connect_retry(const char* name, int total_ms) {
    for (int waited = 0; waited <= total_ms && !g_stop; waited += 50) {
        if (Client* c = client_open(name)) return c;
        sleep_ms(50);
    }
    return nullptr;
}


// Deadline-bounded request/reply that survives a SIGSTOP'd server. On QNX a client blocked in REPLY state
// stays blocked until the server replies (name_attach() channels are created with _NTO_CHF_UNBLOCK, so a
// TimerTimeout only sends the server an unblock pulse), and a frozen server never replies. TimedCaller
// runs the blocking call on its own thread; call() waits for the result with a deadline and reports a
// missed deadline as failure (-1, errno ETIMEDOUT). While the worker is still stuck in an earlier call,
// further calls fail at once instead of piling up. One caller thread per instance; never destroyed
// (the worker may be blocked forever in the kernel), the process exit reaps it.
class TimedCaller {
public:
    TimedCaller(Client* c, int prio) : c_(c), prio_(prio) {
        pthread_mutexattr_t ma;
        pthread_mutexattr_init(&ma);
        pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_INHERIT);
        pthread_mutex_init(&mu_, &ma);
        pthread_condattr_t ca;
        pthread_condattr_init(&ca);
        pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
        pthread_cond_init(&req_cv_, &ca);
        pthread_cond_init(&done_cv_, &ca);
        pthread_attr_t ta;
        pthread_attr_init(&ta);
        pthread_attr_setdetachstate(&ta, PTHREAD_CREATE_DETACHED);
        pthread_t th;
        started_ = pthread_create(&th, &ta, &TimedCaller::run, this) == 0;
    }
    // Same contract as client_call(): reply length, or -1 (errno ETIMEDOUT when the deadline passed).
    int call(const void* req, size_t req_len, void* rep, size_t rep_cap, int timeout_ms) {
        if (!c_) { errno = ENOTCONN; return -1; }
        if (!started_) return client_call(c_, req, req_len, rep, rep_cap, timeout_ms);
        if (req_len > sizeof req_ || rep_cap > sizeof rep_) { errno = EMSGSIZE; return -1; }
        pthread_mutex_lock(&mu_);
        if (busy_) { pthread_mutex_unlock(&mu_); ++stuck_; errno = ETIMEDOUT; return -1; }  // worker still in an old call
        memcpy(req_, req, req_len);
        req_len_ = req_len;
        rep_cap_ = rep_cap;
        timeout_ms_ = timeout_ms;
        busy_ = true;
        done_ = false;
        pthread_cond_signal(&req_cv_);
        timespec dl;
        clock_gettime(CLOCK_MONOTONIC, &dl);
        const long long ns = static_cast<long long>(timeout_ms < 0 ? 0 : timeout_ms) * 1000000LL + dl.tv_nsec;
        dl.tv_sec += static_cast<time_t>(ns / 1000000000LL);
        dl.tv_nsec = static_cast<long>(ns % 1000000000LL);
        int rc = 0;
        while (!done_ && rc == 0) {
            rc = timeout_ms < 0 ? pthread_cond_wait(&done_cv_, &mu_) : pthread_cond_timedwait(&done_cv_, &mu_, &dl);
        }
        int n;
        bool expired = false;
        if (done_) {
            n = rn_;
            errno = rerr_;
            if (n > 0) memcpy(rep, rep_, static_cast<size_t>(n) < rep_cap ? static_cast<size_t>(n) : rep_cap);
        } else {
            n = -1;
            expired = true;
            ++timed_out_;
        }
        pthread_mutex_unlock(&mu_);
        if (expired) errno = ETIMEDOUT;
        return n;
    }
    uint64_t missed_deadlines() const { return timed_out_ + stuck_; }

private:
    static void* run(void* p) {
        TimedCaller* t = static_cast<TimedCaller*>(p);
        set_fifo_priority(t->prio_);
        pthread_mutex_lock(&t->mu_);
        for (;;) {
            while (!t->busy_ || t->done_) pthread_cond_wait(&t->req_cv_, &t->mu_);
            uint8_t rq[128];
            memcpy(rq, t->req_, t->req_len_);
            const size_t rl = t->req_len_, rc = t->rep_cap_;
            const int to = t->timeout_ms_;
            pthread_mutex_unlock(&t->mu_);
            uint8_t rp[128];
            const int n = client_call(t->c_, rq, rl, rp, rc, to);  // may block for as long as the server is frozen
            const int err = errno;
            pthread_mutex_lock(&t->mu_);
            if (n > 0) memcpy(t->rep_, rp, static_cast<size_t>(n) < rc ? static_cast<size_t>(n) : rc);
            t->rn_ = n;
            t->rerr_ = err;
            t->done_ = true;
            t->busy_ = false;  // a caller that already gave up simply finds the worker idle again
            pthread_cond_signal(&t->done_cv_);
        }
        return nullptr;
    }

    Client* c_;
    int prio_;
    pthread_mutex_t mu_;
    pthread_cond_t req_cv_, done_cv_;
    bool started_ = false, busy_ = false, done_ = false;
    uint8_t req_[128], rep_[128];
    size_t req_len_ = 0, rep_cap_ = 0;
    int timeout_ms_ = 0, rn_ = -1, rerr_ = 0;
    uint64_t timed_out_ = 0, stuck_ = 0;
};

constexpr const char* NAME_RISKD = "edgert_riskd";
constexpr const char* NAME_MOTIOND = "edgert_motiond";
constexpr const char* NAME_SAFETYD = "edgert_safetyd";
constexpr const char* NAME_ACTUATORD = "edgert_actuatord";
constexpr const char* NAME_DRIVE = "edgert_drive";  // drive_sim: software model of a hardware deadman

}  // namespace edgert
