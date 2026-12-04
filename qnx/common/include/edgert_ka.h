// Keepalive frame from drive_sim to the external deadman (ESP32-S3, hw/esp32_deadman). Plain C++11, no dependencies: the
// same header is compiled for QNX, the host tests and the firmware. 14 bytes, little-endian:
//   [0]=0xA5 [1]=0x5A [2]=version [3]=type [4..7]=sequence [8..11]=sender clock in ms [12..13]=CRC-16/CCITT-FALSE of [2..11]
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace edgert_ka {

static const uint8_t MAGIC0 = 0xA5, MAGIC1 = 0x5A, VERSION = 1, TYPE_KEEPALIVE = 1;
static const size_t FRAME_LEN = 14;

inline uint16_t crc16(const uint8_t* p, size_t n) {
    uint16_t c = 0xFFFF;
    for (size_t i = 0; i < n; ++i) {
        c = static_cast<uint16_t>(c ^ (static_cast<uint16_t>(p[i]) << 8));
        for (int b = 0; b < 8; ++b) c = static_cast<uint16_t>((c & 0x8000) ? (c << 1) ^ 0x1021 : c << 1);
    }
    return c;
}

inline void put32(uint8_t* p, uint32_t v) { for (int i = 0; i < 4; ++i) p[i] = static_cast<uint8_t>(v >> (8 * i)); }
inline uint32_t get32(const uint8_t* p) { uint32_t v = 0; for (int i = 0; i < 4; ++i) v |= static_cast<uint32_t>(p[i]) << (8 * i); return v; }

inline void encode(uint8_t out[FRAME_LEN], uint32_t seq, uint32_t sender_ms) {
    out[0] = MAGIC0; out[1] = MAGIC1; out[2] = VERSION; out[3] = TYPE_KEEPALIVE;
    put32(out + 4, seq);
    put32(out + 8, sender_ms);
    const uint16_t c = crc16(out + 2, 10);
    out[12] = static_cast<uint8_t>(c); out[13] = static_cast<uint8_t>(c >> 8);
}

// true if f holds a well-formed keepalive.
inline bool decode(const uint8_t f[FRAME_LEN], uint32_t* seq, uint32_t* sender_ms) {
    if (f[0] != MAGIC0 || f[1] != MAGIC1 || f[2] != VERSION || f[3] != TYPE_KEEPALIVE) return false;
    if (crc16(f + 2, 10) != static_cast<uint16_t>(f[12] | (f[13] << 8))) return false;
    *seq = get32(f + 4);
    *sender_ms = get32(f + 8);
    return true;
}

}  // namespace edgert_ka
