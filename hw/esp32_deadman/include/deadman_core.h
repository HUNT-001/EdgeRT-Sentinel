// External deadman logic, free of hardware calls so that the host tests can run it (tests/unit/test_esp32_deadman.cpp).
// Rules:
//   - starts LATCHED (enable off);
//   - ARMED -> LATCHED when no valid keepalive has arrived for more than timeout_us (a late frame does not rescue it);
//   - a valid keepalive is a well-formed frame (magic, version, CRC); while ARMED its sequence must also be higher than the last one accepted
//     (while LATCHED any sequence is taken, so that a restarted sender can begin again at 1);
//   - LATCHED -> ARMED only after a button press followed by arm_frames consecutive keepalives (sequence +1 each, spaced
//     at most timeout_us apart), all within button_window_us of the press. Nothing else re-arms it.
#pragma once

#include <stdint.h>
#include <string.h>

#include "edgert_ka.h"

namespace deadman {

struct Config {
    uint64_t timeout_us = 100000;
    uint64_t gap_report_us = 40000;       // armed gaps longer than this are reported (two keepalive periods)
    uint32_t arm_frames = 10;
    uint64_t button_window_us = 5000000;
};

enum Event { NONE = 0, ARMED, TRIP, GAP };

struct Stats {
    uint32_t frames_ok = 0, bad_frames = 0, stale_seq = 0, trips = 0, gaps = 0;
    uint64_t max_gap_us = 0;              // longest gap between accepted keepalives while armed
    uint64_t trip_us = 0, trip_gap_us = 0;
    uint32_t trip_seq = 0, trip_sender_ms = 0;   // the last keepalive accepted before the last trip
    uint64_t last_gap_us = 0;
};

class Deadman {
public:
    explicit Deadman(const Config& c = Config()) : c_(c) {}
    bool armed() const { return armed_; }
    bool stream_alive(uint64_t now) const { return have_ && now - last_us_ <= c_.timeout_us; }
    uint32_t fresh() const { return fresh_; }
    uint32_t last_seq() const { return seq_; }
    uint64_t last_us() const { return last_us_; }
    const Stats& stats() const { return s_; }

    // Call often (every loop turn) and before using armed().
    Event poll(uint64_t now) {
        if (armed_ && now - last_us_ > c_.timeout_us) {
            armed_ = false;
            pressed_ = false;
            fresh_ = 0;
            ++s_.trips;
            s_.trip_us = now;
            s_.trip_gap_us = now - last_us_;
            s_.trip_seq = seq_;
            s_.trip_sender_ms = sender_ms_;
            return TRIP;
        }
        return NONE;
    }

    // A debounced falling edge of the button.
    void button_press(uint64_t now) {
        if (armed_) return;
        pressed_ = true;
        pressed_us_ = now;
        fresh_ = 0;
    }

    Event on_byte(uint8_t b, uint64_t now) {
        const Event t = poll(now);        // judged on the time of the previous keepalive, before this byte counts
        buf_[len_++] = b;
        Event e = NONE;
        for (;;) {
            if (len_ >= 1 && buf_[0] != edgert_ka::MAGIC0) { drop(1); continue; }
            if (len_ >= 2 && buf_[1] != edgert_ka::MAGIC1) { drop(1); continue; }
            if (len_ < edgert_ka::FRAME_LEN) break;
            uint32_t seq = 0, ms = 0;
            if (edgert_ka::decode(buf_, &seq, &ms)) { e = accept(seq, ms, now); len_ = 0; }
            else { ++s_.bad_frames; drop(1); continue; }
            break;
        }
        return t != NONE ? t : e;
    }

private:
    void drop(size_t n) { len_ -= n; memmove(buf_, buf_ + n, len_); }

    Event accept(uint32_t seq, uint32_t ms, uint64_t now) {
        if (armed_) {
            if (seq <= seq_) { ++s_.stale_seq; return NONE; }   // replayed or reordered: does not refresh
            const uint64_t gap = now - last_us_;
            if (gap > s_.max_gap_us) s_.max_gap_us = gap;
            take(seq, ms, now);
            if (gap > c_.gap_report_us) { ++s_.gaps; s_.last_gap_us = gap; return GAP; }
            return NONE;
        }
        const bool consecutive = have_ && seq == seq_ + 1 && now - last_us_ <= c_.timeout_us;
        take(seq, ms, now);
        if (!pressed_) return NONE;
        if (now - pressed_us_ > c_.button_window_us) { pressed_ = false; fresh_ = 0; return NONE; }
        fresh_ = (fresh_ > 0 && consecutive) ? fresh_ + 1 : 1;
        if (fresh_ >= c_.arm_frames) { armed_ = true; pressed_ = false; s_.max_gap_us = 0; return ARMED; }
        return NONE;
    }

    void take(uint32_t seq, uint32_t ms, uint64_t now) {
        have_ = true;
        seq_ = seq;
        sender_ms_ = ms;
        last_us_ = now;
        ++s_.frames_ok;
    }

    Config c_;
    Stats s_;
    uint8_t buf_[edgert_ka::FRAME_LEN];
    size_t len_ = 0;
    bool armed_ = false, pressed_ = false, have_ = false;
    uint32_t seq_ = 0, sender_ms_ = 0, fresh_ = 0;
    uint64_t last_us_ = 0, pressed_us_ = 0;
};

}  // namespace deadman
