// REHEARSAL ONLY: a software stand-in for the ESP32 deadman board. It runs the same logic (deadman_core.h) behind a
// pseudo-terminal that QEMU can use as the guest's second serial port, so the guest-side link, the run script and the
// runner can be tried without hardware. Nothing measured with it is evidence about the board.
// Build: g++ -std=gnu++11 -O2 -Wall -Wextra -I../include -I../../../qnx/common/include -o esp32_sim esp32_sim.cpp
// Usage: esp32_sim LINK_PATH   (creates a symlink to the pty). It "presses BOOT" by itself once for each new sender run (the
// sequence starts over); a stream that resumes after a pause gets no press. The real board needs a person.
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include "deadman_core.h"

static uint64_t now_us() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return static_cast<uint64_t>(t.tv_sec) * 1000000ULL + static_cast<uint64_t>(t.tv_nsec) / 1000ULL;
}

int main(int argc, char** argv) {
    if (argc != 2) { fprintf(stderr, "usage: esp32_sim LINK_PATH\n"); return 2; }
    const int m = posix_openpt(O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (m < 0 || grantpt(m) || unlockpt(m)) { perror("pty"); return 1; }
    const int s = open(ptsname(m), O_RDWR | O_NOCTTY);   // keep the slave open so the master never reports hangup
    termios t;
    if (s >= 0 && tcgetattr(s, &t) == 0) { cfmakeraw(&t); tcsetattr(s, TCSANOW, &t); }
    unlink(argv[1]);
    if (symlink(ptsname(m), argv[1])) { perror("symlink"); return 1; }
    const uint64_t t0 = now_us();
    deadman::Deadman dm;
    uint64_t status_us = 0, stream_since = 0, press_done = 0;
    uint32_t seen_seq = 0;
    char out[320];
    auto say = [&](int n) { if (n > 0 && write(m, out, n) < 0) {} };
    auto report = [&](deadman::Event e, uint64_t now) {
        const deadman::Stats& st = dm.stats();
        if (e == deadman::TRIP)
            say(snprintf(out, sizeof out, "ESP trip t_us=%llu gap_us=%llu last_seq=%lu last_sender_ms=%lu trips=%lu sim=1\n", (unsigned long long)(st.trip_us - t0),
                         (unsigned long long)st.trip_gap_us, (unsigned long)st.trip_seq, (unsigned long)st.trip_sender_ms, (unsigned long)st.trips));
        else if (e == deadman::ARMED)
            say(snprintf(out, sizeof out, "ESP armed t_us=%llu seq=%lu sim=1\n", (unsigned long long)(now - t0), (unsigned long)dm.last_seq()));
        else if (e == deadman::GAP)
            say(snprintf(out, sizeof out, "ESP gap t_us=%llu gap_us=%llu seq=%lu sim=1\n", (unsigned long long)(now - t0), (unsigned long long)st.last_gap_us,
                         (unsigned long)dm.last_seq()));
    };
    for (;;) {
        pollfd p = {m, POLLIN, 0};
        poll(&p, 1, 1);
        uint64_t now = now_us();
        report(dm.poll(now), now);
        uint8_t in[256];
        const ssize_t n = read(m, in, sizeof in);
        for (ssize_t i = 0; i < n; ++i) { now = now_us(); report(dm.on_byte(in[i], now), now); }
        // stand-in for the person: one press per keepalive stream (a stream ends when keepalives stop for 1 s)
        if (dm.last_seq() < seen_seq) { stream_since = 0; press_done = 0; }   // the sender restarted: a new run
        seen_seq = dm.last_seq();
        if (!stream_since && dm.stream_alive(now)) stream_since = now;
        if (!dm.armed() && stream_since && !press_done && now - stream_since > 500000) {
            dm.button_press(now);
            press_done = 1;
            say(snprintf(out, sizeof out, "ESP button t_us=%llu sim=1\n", (unsigned long long)(now - t0)));
        }
        if (now - status_us >= 500000) {
            status_us = now;
            const deadman::Stats& st = dm.stats();
            say(snprintf(out, sizeof out, "ESP status t_us=%llu state=%s ok=%lu bad=%lu stale=%lu trips=%lu gaps=%lu max_gap_us=%llu trip_us=%llu trip_gap_us=%llu "
                         "trip_seq=%lu trip_sender_ms=%lu sim=1\n", (unsigned long long)(now - t0), dm.armed() ? "ARMED" : "LATCHED", (unsigned long)st.frames_ok,
                         (unsigned long)st.bad_frames, (unsigned long)st.stale_seq, (unsigned long)st.trips, (unsigned long)st.gaps, (unsigned long long)st.max_gap_us,
                         (unsigned long long)(st.trip_us ? st.trip_us - t0 : 0), (unsigned long long)st.trip_gap_us, (unsigned long)st.trip_seq, (unsigned long)st.trip_sender_ms));
        }
    }
}
