// EdgeRT external deadman for an ESP32-S3 board (Arduino framework). Logic: ../include/deadman_core.h.
// Serial port (UART0, the board's "UART" connector), 115200 8N1:
//   in : binary keepalive frames (edgert_ka.h)
//   out: ASCII report lines starting "ESP ", timestamps from esp_timer (microseconds since boot of THIS chip)
// ENABLE_PIN is high only while ARMED. It starts low; fit an external pull-down if it drives anything, so that a chip in
// reset also reads as disabled. Re-arm: press BOOT (GPIO0) while keepalives arrive.
// LED: green = armed; blinking blue = keepalives arriving, press BOOT to arm; red = latched, no keepalives.
#include <Arduino.h>
#include <esp_system.h>
#include <esp_task_wdt.h>
#include <esp_timer.h>

#include "deadman_core.h"

#ifndef ENABLE_PIN
#define ENABLE_PIN 4
#endif
#ifndef BUTTON_PIN
#define BUTTON_PIN 0
#endif

static deadman::Deadman dm;
static uint64_t last_status_us = 0, button_change_us = 0;
static bool button_state = true;   // pull-up: true = released

static uint64_t now_us() { return static_cast<uint64_t>(esp_timer_get_time()); }

static void led(uint64_t now) {
#ifdef RGB_BUILTIN
    static int shown = -1;
    const int want = dm.armed() ? 1 : dm.stream_alive(now) ? (((now / 250000) & 1) ? 2 : 0) : 3;
    if (want == shown) return;
    shown = want;
    if (want == 1) neopixelWrite(RGB_BUILTIN, 0, 24, 0);
    else if (want == 2) neopixelWrite(RGB_BUILTIN, 0, 0, 40);
    else if (want == 3) neopixelWrite(RGB_BUILTIN, 24, 0, 0);
    else neopixelWrite(RGB_BUILTIN, 0, 0, 0);
#else
    (void)now;
#endif
}

static void report(deadman::Event e, uint64_t now) {
    const deadman::Stats& s = dm.stats();
    if (e == deadman::TRIP)
        Serial.printf("ESP trip t_us=%llu gap_us=%llu last_seq=%lu last_sender_ms=%lu trips=%lu\n", s.trip_us, s.trip_gap_us,
                      (unsigned long)s.trip_seq, (unsigned long)s.trip_sender_ms, (unsigned long)s.trips);
    else if (e == deadman::ARMED)
        Serial.printf("ESP armed t_us=%llu seq=%lu\n", now, (unsigned long)dm.last_seq());
    else if (e == deadman::GAP)
        Serial.printf("ESP gap t_us=%llu gap_us=%llu seq=%lu\n", now, s.last_gap_us, (unsigned long)dm.last_seq());
}

static void apply(deadman::Event e, uint64_t now) {
    digitalWrite(ENABLE_PIN, dm.armed() ? HIGH : LOW);   // the output first, the report afterwards
    if (e != deadman::NONE) report(e, now);
}

void setup() {
    pinMode(ENABLE_PIN, OUTPUT);
    digitalWrite(ENABLE_PIN, LOW);
    pinMode(BUTTON_PIN, INPUT_PULLUP);
    Serial.setRxBufferSize(1024);
    Serial.begin(115200);
    esp_task_wdt_add(NULL);   // a hung loop resets the chip, which drops ENABLE_PIN
    Serial.printf("\nESP boot t_us=%llu reset_reason=%d timeout_us=100000 state=LATCHED\n", now_us(), (int)esp_reset_reason());
}

void loop() {
    esp_task_wdt_reset();
    uint64_t now = now_us();
    apply(dm.poll(now), now);
    for (int n = 0; n < 64 && Serial.available() > 0; ++n) {
        const int c = Serial.read();
        now = now_us();
        apply(dm.on_byte(static_cast<uint8_t>(c), now), now);
    }
    const bool b = digitalRead(BUTTON_PIN) == HIGH;
    if (b != button_state && now - button_change_us > 30000) {   // 30 ms debounce
        button_state = b;
        button_change_us = now;
        if (!b) {
            dm.button_press(now);
            Serial.printf("ESP button t_us=%llu\n", now);
        }
    }
    if (now - last_status_us >= 500000) {
        last_status_us = now;
        const deadman::Stats& s = dm.stats();
        Serial.printf("ESP status t_us=%llu state=%s ok=%lu bad=%lu stale=%lu trips=%lu gaps=%lu max_gap_us=%llu "
                      "trip_us=%llu trip_gap_us=%llu trip_seq=%lu trip_sender_ms=%lu\n",
                      now, dm.armed() ? "ARMED" : "LATCHED", (unsigned long)s.frames_ok, (unsigned long)s.bad_frames,
                      (unsigned long)s.stale_seq, (unsigned long)s.trips, (unsigned long)s.gaps, s.max_gap_us, s.trip_us,
                      s.trip_gap_us, (unsigned long)s.trip_seq, (unsigned long)s.trip_sender_ms);
    }
    led(now);
}
