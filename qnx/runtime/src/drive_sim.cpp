// drive_sim: SOFTWARE MODEL of a hardware deadman at the drive (emulated; not hardware). It owns the motor output and
// forces it to 0 unless actuatord refreshes it within --timeout-ms (default 100): actuatord sends PULSE_DRIVE_REFRESH
// (value = applied speed, mm/s) about every 20 ms. A killed or frozen actuatord therefore stops the drive without any
// command from actuatord. Logic: DriveDeadman in edgert_control.h.
// With --esp32 DEV it also sends one keepalive per 20 ms to an external deadman board on that serial port
// (hw/esp32_deadman), ONLY while its own deadman is healthy, and copies the board's report lines into this log.
// --esp32 DEV --listen-ms N: only read and print the board's reports for N ms (used after drive_sim was killed).
// Log (absolute CLOCK_MONOTONIC ms, comparable with the ACT lines):
//   DRIVE t_ms=<ms> output=<mm/s> src=<init|actuatord|deadman>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "edgert_control.h"
#include "edgert_protocol.h"
#include "esp_link.h"
#include "svc_common.h"

using namespace edgert;

int main(int argc, char** argv) {
    int prio = 0;
    DriveDeadmanConfig cfg;
    const char* esp_dev = nullptr;
    int listen_ms = 0;
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--prio") && i + 1 < argc) prio = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--timeout-ms") && i + 1 < argc) cfg.timeout_ms = static_cast<uint32_t>(atoi(argv[++i]));
        else if (!strcmp(argv[i], "--esp32") && i + 1 < argc) esp_dev = argv[++i];
        else if (!strcmp(argv[i], "--listen-ms") && i + 1 < argc) listen_ms = atoi(argv[++i]);
        else { fprintf(stderr, "usage: drive_sim [--prio P] [--timeout-ms N] [--esp32 DEV [--listen-ms N]]\n"); return 2; }
    }
    install_stop_handlers();
    EspLink esp;
    if (esp_dev && !esp.open_port(esp_dev, listen_ms == 0)) { perror("drive_sim: external deadman port"); return 1; }
    if (listen_ms > 0) {
        if (!esp.is_open()) { fprintf(stderr, "drive_sim: --listen-ms needs --esp32\n"); return 2; }
        for (int t = 0; t < listen_ms && !g_stop; t += 10) { esp.pump(); sleep_ms(10); }
        return 0;
    }
    if (set_fifo_priority(prio) != 0) { perror("drive_sim: set priority"); return 1; }
    Server* s = server_open(NAME_DRIVE);
    if (!s) { perror("drive_sim: server_open"); return 1; }
    server_set_exit_when_idle(s, false);

    DriveDeadman dm(cfg);
    int32_t out = 0;
    uint64_t refreshes = 0, lapses = 0;
    bool lapsed = true;  // nothing refreshed yet: output is 0
    auto set_out = [&](int32_t v, const char* why) {
        if (v != out) {
            out = v;
            printf("DRIVE t_ms=%llu output=%d src=%s\n", (unsigned long long)ms_of(now_ns()), v, why);
            fflush(stdout);
        }
    };
    printf("DRIVE t_ms=%llu output=0 src=init\n", (unsigned long long)ms_of(now_ns()));
    fflush(stdout);

    uint64_t last_ka_ns = 0;

    while (!g_stop) {
        uint8_t buf[64];
        size_t n = 0;
        int h = server_receive(s, buf, sizeof buf, &n, 10);
        const uint64_t now = now_ns();
        if (h == RX_PULSE) {
            int8_t code;
            uint32_t val;
            server_last_pulse(s, &code, &val);
            if (code == PULSE_DRIVE_REFRESH) {
                ++refreshes;
                dm.refresh(now, static_cast<int32_t>(val));
                lapsed = false;
            }
        } else if (h >= 0) {
            Ack a;
            memset(&a, 0, sizeof a);
            a.header = make_header(MsgType::GENERIC_ACK);
            server_reply(s, h, &a, sizeof a);  // never leave a sender blocked
        }
        if (dm.expired(now)) {
            if (!lapsed) { lapsed = true; ++lapses; }
            set_out(0, "deadman");
        } else {
            set_out(dm.output(now), "actuatord");
        }
        if (esp.is_open()) {
            if (!lapsed && !dm.expired(now) && now - last_ka_ns >= 20ULL * 1000000ULL) {
                esp.keepalive(static_cast<uint32_t>(ms_of(now)));
                last_ka_ns = now;
            }
            esp.pump();
        }
    }
    printf("drive_sim: stopped refreshes=%llu deadman_lapses=%llu\n", (unsigned long long)refreshes, (unsigned long long)lapses);
    if (esp.is_open()) printf("drive_sim: keepalives sent=%llu failed=%llu\n", (unsigned long long)esp.sent(), (unsigned long long)esp.failed());
    server_close(s);
    return 0;
}
