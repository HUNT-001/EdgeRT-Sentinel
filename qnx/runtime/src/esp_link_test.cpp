// esp_link_test: no-press check of the serial link to the external deadman (hw/esp32_deadman), board LATCHED, nobody presses BOOT.
//   esp_link_test DEV [--send N] [--period-ms 20] [--listen] [--tail-ms 1000]
// Sends N valid keepalive frames (the real encoder) one per period; with --listen it also reads and prints the board's report lines.
// The board counts valid frames (ok), frames that failed magic/CRC (bad) and replays (stale) in its "ESP status" line. A latched board
// accepts any sequence and stays latched without a button press.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "esp_link.h"

using namespace edgert;

static void nap_ms(int ms) { timespec ts{ms / 1000, (ms % 1000) * 1000000L}; nanosleep(&ts, nullptr); }

int main(int argc, char** argv) {
    if (argc < 2) { fprintf(stderr, "usage: esp_link_test DEV [--send N] [--period-ms P] [--listen] [--tail-ms T]\n"); return 2; }
    int n = 0, period = 20, tail = 1000;
    bool listen = false;
    for (int i = 2; i < argc; ++i) {
        if (!strcmp(argv[i], "--send") && i + 1 < argc) n = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--period-ms") && i + 1 < argc) period = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--tail-ms") && i + 1 < argc) tail = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--listen")) listen = true;
        else { fprintf(stderr, "bad option %s\n", argv[i]); return 2; }
    }
    EspLink esp;
    if (!esp.open_port(argv[1], true)) { perror("esp_link_test: open"); return 1; }
    const uint64_t t0 = now_ns();
    for (int k = 0; k < n; ++k) {
        esp.keepalive(static_cast<uint32_t>((now_ns() - t0) / 1000000ULL));
        if (listen) esp.pump();
        nap_ms(period);
    }
    for (int t = 0; listen && t < tail; t += 10) { esp.pump(); nap_ms(10); }
    printf("esp_link_test: sent=%llu failed=%llu period_ms=%d\n", (unsigned long long)esp.sent(), (unsigned long long)esp.failed(), period);
    esp.close_port();
    return 0;
}
