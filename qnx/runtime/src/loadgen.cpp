// loadgen: background load for the stress variants of the fault cases (item 6). Test harness only, not part of the safety runtime.
//   loadgen burn  [--prio P]   busy loop (CPU burner); run it BELOW every stack process (default prio 10)
//   loadgen flood [--prio P]   telemetry overload: send TelemetryEvents to telemetryd as fast as it answers (source 6, which no
//                              stack process uses, so the per-source gap detection of the real sources is not disturbed)
// Prints "loadgen: stopped mode=<m> iterations=<n> ..." when it ends.
//   --seconds S (burn only, 1..30)  stop by itself after S seconds, timed inside the loop. Hard fallback, set up before the priority is raised:
//                              alarm(S + 1) with the default action, so the kernel kills the process even if the loop never sees its timer.
//                              Required from priority 50 up: such a burner can starve the shell that would otherwise stop it.
//   --test-ignore-timer        test only: the loop ignores its own timer, to show that the fallback ends it
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <unistd.h>

#include "svc_common.h"
#include "tele_tx.h"

using namespace edgert;

int main(int argc, char** argv) {
    const char* mode = argc > 1 ? argv[1] : "";
    int prio = 10, seconds = 0;
    bool ignore_timer = false;
    for (int i = 2; i < argc; ++i) {
        if (!strcmp(argv[i], "--prio") && i + 1 < argc) prio = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--seconds") && i + 1 < argc) { seconds = atoi(argv[++i]); if (seconds < 1 || seconds > 30) { mode = ""; break; } }
        else if (!strcmp(argv[i], "--test-ignore-timer")) ignore_timer = true;
        else { mode = ""; break; }
    }
    bool burn = !strcmp(mode, "burn"), flood = !strcmp(mode, "flood");
    if ((!burn && !flood) || (seconds && !burn)) { fprintf(stderr, "usage: loadgen burn|flood [--prio P] [--seconds 1..30 (burn)]\n"); return 2; }
    if (prio >= 50 && !seconds) { fprintf(stderr, "loadgen: priority %d needs --seconds\n", prio); return 2; }
    install_stop_handlers();
    if (seconds) {   // armed before the priority goes up
        signal(SIGALRM, SIG_DFL);
        alarm(static_cast<unsigned>(seconds) + 1);
    }
    if (set_fifo_priority(prio) != 0) { perror("loadgen: set priority"); return 1; }
    const uint64_t start_ns = now_ns();
    const uint64_t end_ns = start_ns + static_cast<uint64_t>(seconds) * 1000000000ULL;
    if (seconds) {
        int policy = 0;
        sched_param sp;
        memset(&sp, 0, sizeof sp);
        pthread_getschedparam(pthread_self(), &policy, &sp);   // what the system says, not what was asked for
        printf("loadgen: start t_ms=%llu prio=%d policy=%s seconds=%d fallback_alarm_s=%d\n", (unsigned long long)ms_of(start_ns),
               sp.sched_priority, policy == SCHED_FIFO ? "FIFO" : "other", seconds, seconds + 1);
        fflush(stdout);
    }
    bool timed_out = false;
    uint64_t it = 0;
    if (burn) {
        volatile uint64_t x = 1;
        while (!g_stop) {
            for (int i = 0; i < 100000; ++i) x = x * 6364136223846793005ULL + 1442695040888963407ULL;
            ++it;
            if (seconds && !ignore_timer && now_ns() >= end_ns) { timed_out = true; break; }
        }
    } else {
        Client* c = connect_retry(NAME_TELEMETRYD, 3000);
        if (!c) { fprintf(stderr, "loadgen: telemetryd not found\n"); return 1; }
        uint32_t seq = 0;
        while (!g_stop) {
            TelemetryEvent e;
            memset(&e, 0, sizeof e);
            e.header = make_header(MsgType::TELEMETRY_EVENT);
            e.source = static_cast<uint16_t>(ServiceId::TELEMETRY);
            e.event = static_cast<uint16_t>(EventCode::SERVICE_START);
            e.monotonic_timestamp_ns = now_ns();
            e.sequence = ++seq;
            Ack a;
            client_call(c, &e, sizeof e, &a, sizeof a, 5);
            ++it;
        }
        client_close(c);
    }
    const uint64_t stop_ns = now_ns();
    printf("loadgen: stopped mode=%s iterations=%llu t_ms=%llu ran_ms=%llu reason=%s\n", mode, (unsigned long long)it,
           (unsigned long long)ms_of(stop_ns), (unsigned long long)ms_of(stop_ns - start_ns), timed_out ? "timer" : "signal");
    return 0;
}
