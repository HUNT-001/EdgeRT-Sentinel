# Numbers for the prose updates (fmea.md, writeup.md, architecture.md, demo_script.md), 2026-12-07
Every figure below is in `docs/results/evidence.json` section H with a source file. Label: ESP32-S3 deadman on the Raspberry Pi 4 (4 GB) mini UART /dev/ser1 (GPIO14/15, TX/RX/GND only, no DTR/RTS wire), Pi driven over Wi-Fi SSH. Source: `docs/results/esp32/esp32_20261207-045133_summary.txt` (40 of 40 armed, 10 runs per case).

| Case | Result |
|---|---|
| healthy | 0 of 10 false trips; largest keepalive gap 32.3 / 36.4 / 41.9 ms (min/median/max) against the 100 ms timeout (the VM runs had up to 87.9 ms) |
| freeze_actuatord | 10 of 10 tripped, injection to trip 169 / 179 / 190 ms (mixes target and board clocks) |
| kill_drive | 10 of 10 tripped, injection to trip 81 / 89 / 98 ms; board reset after the kill 0 of 10 |
| stack_stop (SIGSTOP of the whole stack for 8 s; NOT a frozen OS, the kernel keeps running) | 10 of 10 tripped after 100.001 / 100.002 / 100.009 ms of board-clock silence; latched until the next press 10 of 10 |

- No trip before any injection in 30 armed fault runs.
- stack_stop run 4 (the first one): a BOOT press ~8.8 s after the trip, in the post-resume blue blink, which re-armed the board (the instruction was to ignore it). The latch was judged only up to that press. Whether it was deliberate is not known.
- Reset on close: the Pi wiring has no DTR/RTS, 0 of 7 board resets on closing the Pi port (`pi_reset_test_20261207_summary.txt`); the VM-run reset (10 of 10 kill_drive) came from the USB-UART path and does not occur here.
- Link test (no press): 1000 keepalives counted by the board, 0 bad, 25 of 25 report lines well-formed (`link_test_20261207_summary.txt`). Framing counters are not available.
- Not measured: the ESP32 output pin was not connected to any actuator or relay; no CPU load during these runs; the VM false trip (1 of 10) did not recur but the cause is still unknown.
- Pi console on /dev/ser1 is stopped with `scripts/pi_ser1_console.sh disable` (not persistent; undo `enable` or reboot).
