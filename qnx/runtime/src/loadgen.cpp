// loadgen: background load for the stress variants of the fault cases (item 6). Test harness only, not part of the safety runtime.
//   loadgen burn  [--prio P]   busy loop (CPU burner); run it BELOW every stack process (default prio 10)
//   loadgen flood [--prio P]   telemetry overload: send TelemetryEvents to telemetryd as fast as it answers (source 6, which no
//                              stack process uses, so the per-source gap detection of the real sources is not disturbed)
// Prints "loadgen: stopped mode=<m> iterations=<n>" on SIGTERM.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "svc_common.h"
#include "tele_tx.h"

using namespace edgert;

int main(int argc, char** argv) {
    const char* mode = argc > 1 ? argv[1] : "";
    int prio = 10;
    for (int i = 2; i < argc; ++i) {
        if (!strcmp(argv[i], "--prio") && i + 1 < argc) prio = atoi(argv[++i]);
        else { mode = ""; break; }
    }
    bool burn = !strcmp(mode, "burn"), flood = !strcmp(mode, "flood");
    if (!burn && !flood) { fprintf(stderr, "usage: loadgen burn|flood [--prio P]\n"); return 2; }
    install_stop_handlers();
    if (set_fifo_priority(prio) != 0) { perror("loadgen: set priority"); return 1; }
    uint64_t it = 0;
    if (burn) {
        volatile uint64_t x = 1;
        while (!g_stop) { for (int i = 0; i < 100000; ++i) x = x * 6364136223846793005ULL + 1442695040888963407ULL; ++it; }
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
    printf("loadgen: stopped mode=%s iterations=%llu\n", mode, (unsigned long long)it);
    return 0;
}
