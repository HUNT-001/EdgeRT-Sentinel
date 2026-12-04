// External deadman logic (hw/esp32_deadman/include/deadman_core.h) with a simulated clock. The firmware itself and the
// board are NOT exercised here.
#include <stdio.h>

#include "deadman_core.h"

using deadman::Deadman;

static int failures = 0, checks = 0;
#define CHECK(c) do { ++checks; if (!(c)) { printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, #c); ++failures; } } while (0)

static const uint64_t MS = 1000;   // clock in microseconds

static deadman::Event feed(Deadman& d, uint32_t seq, uint64_t t, int corrupt = -1) {
    uint8_t f[edgert_ka::FRAME_LEN];
    edgert_ka::encode(f, seq, static_cast<uint32_t>(t / MS));
    if (corrupt >= 0) f[corrupt] ^= 0x01;
    deadman::Event ev = deadman::NONE;
    for (size_t i = 0; i < sizeof f; ++i) {
        const deadman::Event e = d.on_byte(f[i], t);
        if (e != deadman::NONE) ev = e;
    }
    return ev;
}

// press, then n keepalives 20 ms apart starting at seq/t; returns the time of the last one
static uint64_t arm(Deadman& d, uint32_t seq, uint64_t t, int n = 10) {
    d.button_press(t);
    for (int i = 0; i < n; ++i) feed(d, seq + i, t + 20 * MS * (i + 1));
    return t + 20 * MS * n;
}

int main() {
    {   // starts latched; keepalives alone never arm it
        Deadman d;
        for (uint32_t i = 1; i <= 100; ++i) feed(d, i, 20 * MS * i);
        CHECK(!d.armed() && d.stats().frames_ok == 100 && d.stats().trips == 0);
    }
    {   // a press alone does not arm it; exactly 10 consecutive frames after the press do
        Deadman d;
        d.button_press(0);
        CHECK(!d.armed());
        for (uint32_t i = 1; i <= 9; ++i) CHECK(feed(d, i, 20 * MS * i) == deadman::NONE);
        CHECK(!d.armed());
        CHECK(feed(d, 10, 200 * MS) == deadman::ARMED);
        CHECK(d.armed());
    }
    {   // frames before the press do not count
        Deadman d;
        for (uint32_t i = 1; i <= 20; ++i) feed(d, i, 20 * MS * i);
        d.button_press(400 * MS);
        for (uint32_t i = 21; i <= 29; ++i) feed(d, i, 20 * MS * i);
        CHECK(!d.armed());
        feed(d, 30, 600 * MS);
        CHECK(d.armed());
    }
    {   // a sequence break or a too long pause restarts the count
        Deadman d;
        d.button_press(0);
        for (uint32_t i = 1; i <= 9; ++i) feed(d, i, 20 * MS * i);
        feed(d, 11, 200 * MS);
        CHECK(!d.armed() && d.fresh() == 1);
        for (uint32_t i = 12; i <= 19; ++i) feed(d, i, 200 * MS + 20 * MS * (i - 11));
        feed(d, 20, 600 * MS);   // 240 ms after the previous one
        CHECK(!d.armed() && d.fresh() == 1);
    }
    {   // the press expires
        Deadman d;
        d.button_press(0);
        for (uint32_t i = 1; i <= 20; ++i) feed(d, i, 6000 * MS + 20 * MS * i);
        CHECK(!d.armed());
    }
    {   // timeout: still armed at exactly 100 ms, trips just after, and stays latched when keepalives return
        Deadman d;
        const uint64_t t = arm(d, 1, 0);
        CHECK(d.armed());
        CHECK(d.poll(t + 100 * MS) == deadman::NONE && d.armed());
        CHECK(d.poll(t + 100 * MS + 1) == deadman::TRIP && !d.armed());
        CHECK(d.stats().trips == 1 && d.stats().trip_gap_us == 100 * MS + 1 && d.stats().trip_seq == 10);
        CHECK(d.stats().trip_sender_ms == t / MS);
        for (uint32_t i = 11; i <= 60; ++i) feed(d, i, t + 200 * MS + 20 * MS * i);
        CHECK(!d.armed());
        arm(d, 61, t + 2000 * MS);
        CHECK(d.armed() && d.stats().trips == 1);
    }
    {   // a late frame does not rescue: it trips even if no poll ran in between
        Deadman d;
        const uint64_t t = arm(d, 1, 0);
        CHECK(feed(d, 11, t + 150 * MS) == deadman::TRIP && !d.armed());
    }
    {   // bad CRC, bad magic and replayed or older sequence numbers do not refresh
        Deadman d;
        const uint64_t t = arm(d, 1, 0);
        feed(d, 11, t + 30 * MS, 9);    // payload bit flipped
        feed(d, 11, t + 50 * MS, 0);    // magic
        feed(d, 10, t + 70 * MS);       // replay
        feed(d, 3, t + 90 * MS);        // older
        CHECK(d.stats().bad_frames >= 1 && d.stats().stale_seq == 2);
        CHECK(d.poll(t + 101 * MS) == deadman::TRIP);
    }
    {   // resynchronises after garbage, reports a long gap while armed
        Deadman d;
        const uint64_t t = arm(d, 1, 0);
        const uint8_t junk[] = {0x00, 0xA5, 0x00, 0xA5, 0x5A, 0xFF, 0x12};
        for (size_t i = 0; i < sizeof junk; ++i) d.on_byte(junk[i], t + 5 * MS);
        feed(d, 11, t + 20 * MS);
        feed(d, 12, t + 40 * MS);
        CHECK(d.armed() && d.last_seq() >= 11);
        CHECK(feed(d, 13, t + 100 * MS) == deadman::GAP);
        CHECK(d.armed() && d.stats().gaps == 1 && d.stats().last_gap_us == 60 * MS);
    }
    printf("ESP32 DEADMAN CORE TEST: %s (%d checks)\n", failures ? "FAIL" : "PASS", checks);
    return failures ? 1 : 0;
}
